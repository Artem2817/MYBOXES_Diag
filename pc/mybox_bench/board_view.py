"""Operator view of confirmed board locations and individual bench results."""
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QScrollArea, QFrame, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from .board_art import REGIONS, SIZE
from .board_data import board_mounts, board_note, board_views, test_note, test_scope, test_sites
from .catalog import TESTER_LABEL
from .diagnosis import handoff_block
from .labels import direction_label
from .session import result_label


COLORS = {
    'passed': ('#66e4ab', '#214c43', '+', 'Успех'),
    'failed': ('#ff9b9d', '#602f3c', '×', 'Ошибка'),
    'attention': ('#ffd486', '#594926', '!', 'Требует внимания'),
    'neutral': ('#adbfcd', '#263c4b', '·', 'Не проверено'),
}
FACES = {'top': 'Сверху', 'bottom': 'Снизу', 'vib': 'Модуль IMU'}
ART_INK = {'passed': '#15754a', 'failed': '#b0263a', 'attention': '#996000', 'neutral': '#465a68'}
STATUS_KIND = {
    'passed': 'passed', 'manual_passed': 'passed',
    'failed': 'failed', 'manual_failed': 'failed',
    'running': 'attention', 'blocked': 'attention', 'needs_action': 'attention',
    'cancelled': 'attention', 'skipped': 'attention',
}
def _kind(counts):
    if counts['failed']:
        return 'failed'
    if counts['attention']:
        return 'attention'
    return 'passed' if counts['passed'] else 'neutral'


class _BoardDrawing(QWidget):
    site_clicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName('boardDrawing')
        self.setMinimumSize(300, 140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setAccessibleName('Схема размещения разъёмов и узлов')
        self._sites = ()
        self._mounts = ()
        self._states = {}
        self._chosen = None
        self._active = ()
        self._outline = True
        self._face = 'top'
        self._hits = []
        self._profile = ''
        self._views = {}

    def set_content(self, sites, mounts, states, chosen, active, outline, face, profile):
        self._sites, self._mounts = sites, mounts
        self._states, self._chosen, self._active = states, chosen, active
        self._outline, self._face = outline, face
        self._profile = profile
        self.update()

    def _board_rect(self, artwork=None):
        aspect = (artwork.width() / artwork.height() if artwork is not None
                  else 59.05 / 39.05 if self._face != 'vib' else 1.15)
        width = min(max(self.width() - 84, 1), max(self.height() - 34, 1) * aspect)
        height = width / aspect
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _point(self, rect, x, y):
        # Rotate the portrait PCB layout clockwise. The PWM edge is at the right.
        if self._face != 'vib':
            x, y = 1 - y, x
        return rect.left() + x * rect.width(), rect.top() + y * rect.height()

    def _artwork(self):
        if self._profile != 'v2' or self._face not in REGIONS:
            return None
        if self._face not in self._views:
            asset = Path(__file__).with_name('board_assets') / f'mini-v12-{self._face}.png'
            # The rear drawing already represents the rear view. Both faces get
            # the same clockwise rotation; adding a reflection would swap sides.
            art = QPixmap(str(asset))
            self._views[self._face] = None if art.isNull() else art.transformed(QTransform().rotate(90))
        return self._views[self._face]

    def _art_path(self, rect, region):
        def point(x, y):
            return QPointF(*self._point(rect, x / SIZE[0], y / SIZE[1]))

        path = QPainterPath()
        if isinstance(region[0], tuple):
            path.moveTo(point(*region[0]))
            for x, y in region[1:]:
                path.lineTo(point(x, y))
            path.closeSubpath()
        else:
            x1, y1, x2, y2 = region
            path.addRoundedRect(QRectF(point(x1, y1), point(x2, y2)).normalized(), 2, 2)
        return path

    def _draw_artwork(self, painter, rect, art):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(.83)
        painter.drawPixmap(rect, art, QRectF(art.rect()))
        painter.setOpacity(1)
        regions = REGIONS[self._face]
        selected = None
        for site in self._sites:
            if site.key not in regions:
                continue
            region = self._art_path(rect, regions[site.key])
            self._hits.append((region, site))
            state = self._states.get(site.key, 'neutral')
            focused = site.key == self._chosen or site.key in self._active
            if state == 'neutral' and not focused:
                continue
            ink = QColor(ART_INK[state])
            fill = QColor(ink)
            fill.setAlpha(0 if site.key == 'pwm' else 80 if focused else 41)
            pen = QPen(ink, 2.4 if focused else 1.1)
            if site.key == 'pwm':
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setBrush(fill)
            painter.setPen(pen)
            painter.drawPath(region)
            if site.key == self._chosen:
                selected = (site, state, region.boundingRect())
        if selected:
            site, state, bounds = selected
            label = f'{COLORS[state][2]} {site.label}'
            text = painter.fontMetrics()
            width = min(self.width() - 12, text.horizontalAdvance(label) + 14)
            left = min(self.width() - width - 6, max(6, bounds.center().x() - width / 2))
            top = bounds.top() - 24 if bounds.top() > 25 else bounds.bottom() + 4
            badge = QRectF(left, min(top, self.height() - 24), width, 21)
            painter.setBrush(QColor('#182a39'))
            painter.setPen(QPen(QColor('#e8f1f8'), 1))
            painter.drawRoundedRect(badge, 4, 4)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter,
                             text.elidedText(label, Qt.TextElideMode.ElideRight, int(width - 8)))

    @staticmethod
    def _site_label(site):
        if site.key.startswith('heater.'):
            return site.key.rsplit('.', 1)[-1]
        if site.key == 'heater_power':
            return 'Ключ'
        if site.key.startswith('telem') or site.key == 'aux':
            return site.label.partition(' / ')[0]
        return site.label

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#132230'))
        self._hits = []
        artwork = self._artwork()
        rect = self._board_rect(artwork)
        if not self._outline:
            painter.setPen(QColor('#b2c4d2'))
            painter.drawText(rect.adjusted(14, 14, -14, -14),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             'Положение элементов для этого вида не подтверждено')
            return
        if artwork is not None:
            self._draw_artwork(painter, rect, artwork)
            return

        painter.setPen(QPen(QColor('#587784'), 1.5))
        painter.setBrush(QColor('#193843'))
        painter.drawRoundedRect(rect, 15, 15)
        for x, y in self._mounts:
            cx, cy = self._point(rect, x, y)
            painter.setPen(QPen(QColor('#7292a1'), 1.5))
            painter.setBrush(QColor('#132230'))
            painter.drawEllipse(QRectF(cx - 5, cy - 5, 10, 10))

        font = QFont(self.font())
        font.setPointSizeF(max(8, min(10, rect.width() / 42)))
        pin_font = QFont(font)
        pin_font.setPointSizeF(max(6, min(font.pointSizeF(), rect.height() / 23)))
        # Draw selected and active sites last so overlapping symbols remain visible.
        order = sorted(self._sites, key=lambda site: (site.key == self._chosen, site.key in self._active))
        for site in order:
            content = self._states.get(site.key, 'neutral')
            ink, fill, glyph, _ = COLORS[content]
            cx, cy = self._point(rect, site.x, site.y)
            pwm_strip = site.key == 'pwm'
            pwm_pin = site.key.startswith('pwm.')
            channel = site.key.startswith(('pwm.', 'heater.'))
            painter.setFont(pin_font if pwm_pin else font)
            if self._face == 'vib':
                site_width, site_height = site.w * rect.width(), site.h * rect.height()
            else:
                site_width, site_height = site.h * rect.width(), site.w * rect.height()
            label = self._site_label(site)
            if rect.height() < 200 and site.key.endswith('_transceiver'):
                label = 'Узел'
            if pwm_strip:
                width, height = max(20, site_width), site_height
                label = f'{glyph} Гребёнка PWM'
            elif channel:
                width = max(20, site_width)
                height = (max(8, min(22, site_height, rect.height() / 17)) if pwm_pin
                          else max(14, min(22, site_height)))
                label = label if content == 'neutral' else f'{glyph}{label}'
            else:
                if site.key == 'rcin':
                    # Keep the end-column badge at the pin; its name fits outside.
                    label = f'{glyph} RCIN'
                else:
                    label = f'{glyph} {label}'
                width = max(24, min(112, max(site_width, painter.fontMetrics().horizontalAdvance(label) + 10)))
                height = max(19, min(40, site_height))
            left = cx - width / 2 if site.key != 'rcin' else cx - width + min(12, width / 2)
            shape = QRectF(left, cy - height / 2, width, height)
            self._hits.append((shape, site))
            highlight = site.key == self._chosen or site.key in self._active
            border = '#f2fbff' if site.key == self._chosen else '#6be7ff' if highlight else ink
            painter.setPen(QPen(QColor(border), 2.4 if highlight else 1.15))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(shape, 4, 4)
            painter.setPen(QColor(ink))
            if pwm_strip:
                painter.save()
                painter.translate(cx, cy)
                painter.rotate(90)
                painter.drawText(QRectF(-height / 2, -width / 2, height, width), Qt.AlignmentFlag.AlignCenter, label)
                painter.restore()
            else:
                if channel and painter.fontMetrics().horizontalAdvance(label) > width - 3:
                    label = self._site_label(site)
                label = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(width - 4))
                painter.drawText(shape.adjusted(2, 0, -2, 0), Qt.AlignmentFlag.AlignCenter, label)

    def _at(self, position):
        if self._artwork() is not None:
            hits = [(shape.boundingRect().width() * shape.boundingRect().height(), site)
                    for shape, site in self._hits if shape.contains(position)]
            return min(hits, key=lambda hit: hit[0])[1] if hits else None
        return next((site for shape, site in reversed(self._hits) if shape.contains(position)), None)

    def mouseMoveEvent(self, event):
        site = self._at(event.position())
        if site is None:
            self.unsetCursor()
            self.setToolTip('')
            return
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        _, _, _, status = COLORS[self._states.get(site.key, 'neutral')]
        self.setToolTip('\n'.join(filter(None, (site.label, status, site.note))))

    def mousePressEvent(self, event):
        site = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and site is not None:
            self.site_clicked.emit(site.key)
        super().mousePressEvent(event)


class BoardView(QWidget):
    """Keep location selection in sync with the current test or result row."""

    test_selected = Signal(str)
    run_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName('boardView')
        self._session = None
        self._profile = None
        self._active = ''
        self._selected = ''
        self._focus = ''
        self._location = ''
        self._show_unmapped = False
        self._signature = None
        self._launch_problem = lambda key: 'Стенд не готов'
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(7)
        bar = QHBoxLayout()
        self._face = 'top'
        self._zoom = 1.
        self.unmapped_button = QPushButton('Проверки без места')
        self.unmapped_button.clicked.connect(self._select_unmapped)
        bar.addWidget(QLabel('Проверяемая плата'))
        self.zoom_out = QPushButton('−')
        self.zoom_out.setToolTip('Уменьшить оба вида платы')
        self.zoom_out.clicked.connect(lambda: self._set_zoom(self._zoom-.5))
        self.zoom_reset = QPushButton('100%')
        self.zoom_reset.setToolTip('Вернуть обычный масштаб обеих сторон')
        self.zoom_reset.clicked.connect(lambda: self._set_zoom(1.))
        self.zoom_in = QPushButton('+')
        self.zoom_in.setToolTip('Увеличить оба вида; перемещайтесь полосами прокрутки')
        self.zoom_in.clicked.connect(lambda: self._set_zoom(self._zoom+.5))
        for button in (self.zoom_out,self.zoom_reset,self.zoom_in):bar.addWidget(button)
        bar.addStretch()
        bar.addWidget(self.unmapped_button)
        layout.addLayout(bar)
        self.active_label = QLabel()
        self.active_label.setWordWrap(True)
        layout.addWidget(self.active_label)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        board_panel = QWidget()
        board_layout = QVBoxLayout(board_panel)
        board_layout.setContentsMargins(0, 0, 0, 0)
        board_layout.setSpacing(5)
        self.board_caption = QLabel()
        self.board_caption.setWordWrap(True)
        self.board_caption.setStyleSheet('color:#a7bacb;font-size:12px')
        board_layout.addWidget(self.board_caption)
        self.board_scroll = QScrollArea()
        self.board_scroll.setWidgetResizable(True)
        canvas = QWidget()
        faces_layout = QHBoxLayout(canvas)
        faces_layout.setContentsMargins(0,0,0,0)
        self.drawings, self.face_panels = {}, {}
        for face,title in (('top','Верхняя сторона'),('bottom','Нижняя сторона'),('vib','Дочерняя плата IMU')):
            panel = QWidget();box = QVBoxLayout(panel);box.setContentsMargins(0,0,0,0)
            caption = QLabel(title);caption.setAlignment(Qt.AlignmentFlag.AlignCenter);box.addWidget(caption)
            drawing = _BoardDrawing()
            drawing.site_clicked.connect(lambda key,side=face:self._select_face_location(side,key))
            box.addWidget(drawing,1);faces_layout.addWidget(panel,1)
            self.drawings[face],self.face_panels[face] = drawing,panel
        self.drawing = self.drawings['top']
        self.board_scroll.setWidget(canvas)
        board_layout.addWidget(self.board_scroll, 1)
        self._set_zoom(1.)
        self._fill_faces()
        legend = QLabel('   '.join(f'<span style="color:{color}">{glyph} {text}</span>'
                                  for color, _, glyph, text in COLORS.values()))
        legend.setWordWrap(True)
        legend.setStyleSheet('font-size:12px')
        board_layout.addWidget(legend)
        split.addWidget(board_panel)

        card = QFrame(objectName='boardDetails')
        card.setMinimumWidth(280)
        card.setStyleSheet('QFrame#boardDetails{background:#192a39;border:1px solid #33495b;border-radius:8px}'
                           'QFrame#boardDetails QLabel{background:transparent}'
                           'QListWidget{background:#142331;border:1px solid #33495b;outline:0}'
                           'QListWidget::item{padding:5px;border-bottom:1px solid #33495b}'
                           'QListWidget::item:selected{background:#30516a}')
        result_layout = QVBoxLayout(card)
        result_layout.setContentsMargins(11, 9, 11, 9)
        result_layout.setSpacing(5)
        self.location_title = QLabel()
        self.location_title.setWordWrap(True)
        self.location_title.setStyleSheet('font-size:18px;font-weight:600;color:#f2f7fb')
        self.side_text = QLabel()
        self.side_text.setWordWrap(True)
        self.side_text.setStyleSheet('color:#b4c7d7;font-size:12px')
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet('font-size:12px')
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet('color:#ffd486;font-size:12px')
        result_layout.addWidget(self.location_title)
        result_layout.addWidget(self.side_text)
        result_layout.addWidget(self.summary)
        result_layout.addWidget(self.note)

        self.results = QListWidget()
        self.results.setAccessibleName('Отдельные проверки выбранного места')
        self.results.setWordWrap(False)
        self.results.setResizeMode(QListView.ResizeMode.Adjust)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setMinimumHeight(65)
        self.results.itemClicked.connect(self._result_clicked)
        self.results.itemActivated.connect(self._result_clicked)
        self.results.currentItemChanged.connect(self._update_run_button)
        result_layout.addWidget(self.results, 1)
        self.run_button = QPushButton('Запустить проверку')
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self._run_selected)
        result_layout.addWidget(self.run_button)
        split.addWidget(card)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([900, 300])
        layout.addWidget(split, 1)

    def _board(self):
        return 'dut'

    def _geometry_profile(self):
        return self._profile

    def _views(self):
        return board_views(self._geometry_profile())

    def _faces(self):
        return self._face

    def _fill_faces(self):
        views = self._views()
        for face,panel in self.face_panels.items():
            panel.setVisible(face in views)
            if face not in views:self.drawings[face].set_content((),(),{},'',(),False,face,self._profile)
        if self._face not in views:self._face = next(iter(views),'top')
        self.drawing = self.drawings.get(self._face,self.drawings['top'])

    def _set_zoom(self, value):
        self._zoom = max(1.,min(3.,value))
        for drawing in self.drawings.values():drawing.setMinimumSize(round(280*self._zoom),round(160*self._zoom))
        self.zoom_reset.setText(f'{round(self._zoom*100)}%')
        self.zoom_out.setEnabled(self._zoom>1.)
        self.zoom_in.setEnabled(self._zoom<3.)

    def _select_face_location(self, face, key):
        self._face = face
        self.drawing = self.drawings[face]
        self._select_location(key)

    def _select_location(self, key):
        self._focus = ''
        self._location = key
        self._show_unmapped = False
        self._draw()

    def _select_unmapped(self):
        self._focus = ''
        self._location = ''
        self._show_unmapped = True
        self._draw()

    def _result_clicked(self, item):
        test = item.data(Qt.ItemDataRole.UserRole)
        if test:
            self.test_selected.emit(test)

    def update_launch(self, problem, busy):
        self._launch_problem, self._busy = problem, busy
        self._update_run_button()

    def _update_run_button(self, *_):
        item = self.results.currentItem()
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        problem = ('Выполняется проверка' if self._busy else self._launch_problem(key)
                   if key else 'Выберите проверку этого узла')
        self.run_button.setEnabled(not problem)
        self.run_button.setToolTip(problem or 'Запустить выбранную проверку')

    def _run_selected(self):
        item = self.results.currentItem()
        if item and self.run_button.isEnabled():
            self.run_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _matches_board(self, test):
        return test_scope(test) in ('chain', self._board())

    def _locations(self, test):
        if self._session and test in self._session.by_id and not self._session.by_id[test].applicable:
            return ()
        if not self._matches_board(test):
            return ()
        keys = test_sites(test, self._geometry_profile())
        if test == 'stress.combined':
            result = self._session.results[test]
            if result.code == 3302 or result.evidence.get('not_connected'):
                keys = tuple(key for key in keys if key == 'sd')
        return tuple((face, key) for key in keys for face, nodes in self._views().items()
                     if any(node.key == key for node in nodes))

    def has_test_location(self, test):
        """Whether the current board view can locate this selected check."""
        return bool(self._locations(test))

    def show_test_location(self, test):
        self._follow(test)
        self._draw()
        return self.has_test_location(test)

    def _follow(self, test, *, choose_board=True):
        self._focus = test
        locations = self._locations(test)
        current = (self._faces(), self._location)
        if not locations:
            self._location = ''
            self._show_unmapped = True
            return
        face, self._location = current if current in locations else locations[0]
        self._face = face
        self.drawing = self.drawings[face]
        self._show_unmapped = False

    def update_state(self, session, active_test='', selected_test=''):
        """Refresh from a session without changing its test queue or reports."""
        profile_changed = self._profile != session.profile
        self._session = session
        if profile_changed:
            self._profile = session.profile
            self._location = ''
            self._focus = ''
            self._show_unmapped = False
            self._fill_faces()
        selected_changed = selected_test != self._selected
        active_changed = active_test != self._active
        self._selected, self._active = selected_test, active_test
        self.active_label.setText('Сейчас: ' + session.by_id[active_test].title if active_test else '')
        self.active_label.setVisible(bool(active_test))
        if profile_changed or selected_changed or active_changed:
            target = active_test if active_changed and active_test else selected_test or active_test
            if target:
                self._follow(target)
            elif self._focus and session.by_id[self._focus].optional:
                self._focus = ''
                self._location = ''
                self._show_unmapped = False
        self._draw()

    def _draw(self):
        if self._session is None:
            return
        profile = self._geometry_profile()
        face = self._faces()
        tests = self._session.tests
        signature = (
            self._profile, self._board(), face, self._location, self._focus,
            self._active, self._selected, self._show_unmapped, self.results.viewport().width(),
            tuple((test.id, r.state, r.code, r.detail, r.direction,
                   r.evidence.get('port'), r.evidence.get('control_uart'), r.evidence.get('not_connected'))
                  for test in tests if (r := self._session.results.get(test.id)) is not None),
        )
        if signature == self._signature:
            return
        self._signature = signature
        nodes = self._views().get(face, ())
        known = {node.key: [] for node in nodes}
        unmapped = []
        for test in tests:
            if not test.applicable or test.optional or not self._matches_board(test.id):
                continue
            locations = self._locations(test.id)
            if not locations:
                unmapped.append(test)
            for drawn_face, key in locations:
                if drawn_face == face:
                    known[key].append(test)
        counts = {key: self._counts(values) for key, values in known.items()}
        states = {key: _kind(total) for key, total in counts.items()}
        selected = self._focus or self._active
        active = tuple(key for drawn_face, key in self._locations(selected) if drawn_face == face) if selected else ()
        for side,side_nodes in self._views().items():
            side_counts = {node.key:self._counts([test for test in tests if test.applicable and not test.optional
                           and (side,node.key) in self._locations(test.id)]) for node in side_nodes}
            side_states = {key:_kind(total) for key,total in side_counts.items()}
            side_active = tuple(key for drawn_face,key in self._locations(selected) if drawn_face==side) if selected else ()
            self.drawings[side].set_content(side_nodes,board_mounts(profile,side),side_states,
                self._location if side==face else '',side_active,bool(side_nodes),side,profile)
        self.board_caption.setText(board_note(profile))
        self.unmapped_button.setEnabled(bool(unmapped))
        self.unmapped_button.setText(f'Проверки без места ({len(unmapped)})')

        node = next((node for node in nodes if node.key == self._location), None)
        if node is not None:
            title = node.label
            if node.key.startswith('pwm.'):
                title = 'Канал PWM' + node.label
            elif node.key.startswith('heater.'):
                title = 'Резисторы подогрева'
            self.location_title.setText(title)
            rows = known[node.key]
            note = node.note
        elif self._show_unmapped:
            self.location_title.setText('Место не подтверждено')
            rows = unmapped
            if self._focus and self._focus in self._session.by_id and not any(t.id == self._focus for t in rows):
                rows = [self._session.by_id[self._focus]]
            note = 'Результаты доступны. Для этого места нет подтверждённой привязки.'
        else:
            self.location_title.setText('Выберите узел')
            rows = []
            note = ''
        focused_test = self._session.by_id.get(self._focus)
        if focused_test and focused_test.optional and (
                self._show_unmapped or node and (face, node.key) in self._locations(focused_test.id)):
            rows = [focused_test]
            note += '\nНеобязательная проверка.'
        focus = self._focus if any(t.id == self._focus for t in rows) else next(
            (t.id for t in rows if t.id == self._active or t.id == self._selected), '')
        self._show_results(rows, focus, note)

    def _counts(self, tests):
        return Counter(self._status_kind(self._session.results[t.id],t.id) for t in tests)

    def _status_kind(self, result, test_id=''):
        if test_id in self._session.by_id and not self._session.by_id[test_id].applicable:
            return 'neutral'
        if result.evidence.get('not_measured'):
            return 'neutral'
        if (result.state == 'passed' and test_id in ('i2c.j4','i2c.j5') and self._profile == 'v2'
                and not result.evidence.get('cable_disconnected_by_operator')):
            return 'neutral'
        if result.state == 'skipped' and any(result.evidence.get(key) for key in
                                             ('not_connected', 'operator_skipped', 'shared_i2c2', 'i2c4_scl_unconfirmed', 'optional_not_run')):
            return 'neutral'
        return STATUS_KIND.get(result.state, 'neutral')

    def _show_results(self, tests, focus, note):
        context = test_note(focus, self._profile) if focus else ''
        if focus:
            transfer = handoff_block(self._session.by_id[focus], self._session.results[focus], self._profile)
            if transfer:
                context = f'{context}\n{transfer}' if context else transfer
        if context:
            note = context if not note else f'{note}\n{context}'
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.results.clear()
        counts = self._counts([test for test in tests if not test.optional])
        counts_text = '   '.join(f'<span style="color:{color}">{glyph} {text}: {counts[key]}</span>'
                                 for key, (color, _, glyph, text) in COLORS.items() if counts[key])
        self.summary.setText(counts_text or ('Нет отдельной проверки' if self._location and not tests else ''))
        metrics = self.results.fontMetrics()
        width = max(130, self.results.viewport().width() - self.results.verticalScrollBar().sizeHint().width() - 13)
        for test in tests:
            result = self._session.results[test.id]
            ink, _, glyph, _ = COLORS[self._status_kind(result,test.id)]
            direction = direction_label(result.direction)
            status = f'{result_label(result)} · код {result.code}' if result.code else result_label(result)
            subline = f'{status} · {direction}' if direction and direction not in test.title else status
            lines = []
            for text in (f'{glyph} {test.title}', subline):
                line = ''
                for word in text.split():
                    addition = f'{line} {word}' if line else word
                    if line and metrics.horizontalAdvance(addition) > width:
                        lines.append(line)
                        line = word
                    else:
                        line = addition
                lines.append(line)
            item = QListWidgetItem('\n'.join(lines))
            item.setSizeHint(QSize(width, metrics.lineSpacing() * len(lines) + 12))
            item.setData(Qt.ItemDataRole.UserRole, test.id)
            item.setForeground(QColor(ink))
            item.setToolTip(result.detail or test.title)
            self.results.addItem(item)
            if test.id == focus:
                self.results.setCurrentItem(item)
        shown = [t for t in tests if not focus or t.id == focus]
        scopes = {test_scope(t.id) for t in shown}
        if 'chain' in scopes:
            sides = 'Цепь полётник ↔ тестер.'
            if any(test_scope(t.id) == 'chain' and self._session.results[t.id].state
                   in ('failed', 'manual_failed', 'blocked', 'cancelled') for t in shown):
                sides += ' Сторона возможного сбоя не установлена.'
        elif scopes == {'tester'}:
            sides = 'Результат относится к тестеру на Mini 1.2.'
        elif scopes == {'dut'}:
            sides = 'Результат относится к проверяемой плате.'
        else:
            sides = 'Нажмите место на схеме, чтобы увидеть его проверки.'
        self.side_text.setText(sides)
