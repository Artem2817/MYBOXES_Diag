import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'pc'))
from mybox_bench import app as gui
from mybox_bench.protocol import Frame
from mybox_bench.readiness import DUT_VERSION, TESTER_VERSION


@pytest.fixture
def window(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    gui.setup_font(application)
    application.setStyleSheet(gui.STYLE)
    monkeypatch.setattr(gui, 'ports', lambda: [])
    win = gui.Window(SimpleNamespace(output=str(tmp_path)))
    win.timer.stop()
    monkeypatch.setattr(win, 'ask_setup', lambda: {'sd': True, 'pwm': True, 'rcin': True})
    win.session.scope = 'software_fixture_no_hardware'
    yield win
    win.close()
    application.processEvents()


def identify(win):
    win.on_frame(Frame(2, 0, 0, {'id': 1, 'role': 'tester', 'protocol': 3, 'profile': 'v2_tester', 'uid': 'FIXTURE', 'version':TESTER_VERSION, 'attempt_sync': True}))
    win.on_frame(Frame(3, 1, 0, {'event': 'dut_info', 'info': {'role': 'dut', 'uid': 'DUT-FIXTURE', 'profile': 'v2', 'protocol':3, 'version':DUT_VERSION, 'can_evidence':True, 'attempt_sync': True}}))


def edit_connected_dialog(window,monkeypatch,expected,changes=None,accept=True):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QCheckBox,QDialogButtonBox
    monkeypatch.setattr(window,'ask_setup',gui.Window.ask_setup.__get__(window))
    errors=[]
    def interact():
        dialog=QApplication.activeModalWidget()
        try:
            assert dialog is not None
            assert dialog.findChild(QCheckBox,'setup_all_i2c') is None
            assert dialog.findChild(QCheckBox,'setup_i2c4_scl_confirmed') is None
            boxes={key:dialog.findChild(QCheckBox,'setup_'+key) for key in expected}
            assert all(boxes[key].isChecked()==value for key,value in expected.items())
            assert dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).text()=='Сохранить'
            for key,value in (changes or {}).items():boxes[key].setChecked(value)
            if accept:dialog.accept()
            else:dialog.reject()
        except BaseException as error:
            errors.append(error)
            if dialog:dialog.reject()
    QTimer.singleShot(0,interact)
    window.setup_button.click()
    if errors:raise errors[0]


def test_connected_dialog_reopens_current_values_cancel_and_save_do_not_start_or_clear(window,monkeypatch):
    identify(window)
    setup={'sd':False,'pwm':True,'rcin':False}
    window.session.setup=dict(setup)
    window.session.set_result('sd.rw','skipped',detail='microSD отсутствует',evidence={'not_connected':True})
    window.tabs.setCurrentIndex(0)
    row=list(window.session.by_id).index('sd.rw');window.table.selectRow(row)
    window.refresh_results()
    before=window.session.report();sent=[]
    window.cycle.send=lambda *a,**k:sent.append((a,k)) or 1
    edit_connected_dialog(window,monkeypatch,setup,{'sd':True},accept=False)
    assert window.session.report()==before
    assert window.selected_id()=='sd.rw' and window.tabs.currentIndex()==0
    edit_connected_dialog(window,monkeypatch,setup,{'sd':True})
    updated={**setup,'sd':True}
    assert window.session.setup==updated and not sent and not window.cycle.busy
    assert window.session.report()['results']==before['results']
    assert window.selected_id()=='sd.rw' and window.tabs.currentIndex()==0
    assert window.board_view.drawing._states['sd']=='neutral'
    changes=[e for e in window.session.events if e['event']=='setup_changed']
    assert len(changes)==1 and changes[0]['before']==setup and changes[0]['after']==updated
    edit_connected_dialog(window,monkeypatch,updated)
    assert len([e for e in window.session.events if e['event']=='setup_changed'])==1
    window.repeat()
    assert window.cycle.current=='sd.rw' and window.session.results['sd.rw'].state=='running'
    assert len(sent)==1 and sent[0][1]['test']=='sd.rw'
    assert any(e['event']=='result' and e.get('test')=='sd.rw' and e.get('state')=='skipped' for e in window.session.events)
    assert 'setup_changed' in window.session.html_report()


def test_busy_connection_edits_are_pending_through_entire_queue_and_apply_to_next_single_run(window,monkeypatch):
    identify(window)
    old={'sd':False,'pwm':False,'rcin':False}
    new={'sd':True,'pwm':True,'rcin':True}
    window.session.setup=dict(old);sent=[]
    window.cycle.send=lambda op,**fields:sent.append((op,fields)) or len(sent)
    window.cycle.start(['can.1','sd.rw','pwm.1','rcin.ppm','imu.0.stream'])
    assert window.cycle.current=='can.1' and window.setup_button.isEnabled()
    edit_connected_dialog(window,monkeypatch,old,new)
    assert window.session.setup==old and window.pending_setup==new
    assert window.cycle.current=='can.1' and len(sent)==1
    edit_connected_dialog(window,monkeypatch,new,{'sd':False},accept=False)
    assert window.pending_setup==new and window.session.setup==old
    window.cycle.handle(Frame(3,0,0,{'event':'result','test':'can.1','request_id':1,'state':'passed'}))
    assert window.cycle.current=='imu.0.stream' and not window.cycle.waiting_manual
    for key in ('sd.rw','pwm.1','rcin.ppm'):
        assert window.session.results[key].evidence=={'not_connected':True}
    window.cycle.handle(Frame(3,0,0,{'event':'result','test':'imu.0.stream','request_id':2,'state':'passed'}))
    assert not window.cycle.busy and window.session.setup==old
    window.begin_selected('sd.rw')
    assert window.pending_setup is None and window.session.setup==new
    assert window.cycle.current=='sd.rw' and sent[-1][1]['test']=='sd.rw'
    assert window.session.results['pwm.1'].state=='skipped'


def test_full_start_uses_current_saved_connection_values(window,monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QCheckBox
    identify(window)
    saved={'sd':True,'pwm':False,'rcin':False}
    window.pending_setup=dict(saved)
    monkeypatch.setattr(window,'ask_setup',gui.Window.ask_setup.__get__(window))
    sent=[];errors=[]
    window.cycle.send=lambda op,**fields:sent.append((op,fields)) or len(sent)
    def accept():
        dialog=QApplication.activeModalWidget()
        try:
            assert all(dialog.findChild(QCheckBox,'setup_'+key).isChecked()==value for key,value in saved.items())
            dialog.accept()
        except BaseException as error:
            errors.append(error);dialog.reject()
    QTimer.singleShot(0,accept);window.start()
    if errors:raise errors[0]
    assert window.session.setup==saved and window.pending_setup is None
    assert window.cycle.full_run and window.cycle.current=='dut.identity'
    assert 'sd.rw' in window.cycle.queue
    assert any(e['event']=='operator_setup' and e['sd'] for e in window.session.events)


def test_no_equipment_never_starts_or_shows_green(window):
    assert not window.start_button.isEnabled()
    assert all(r.state in ('not_tested', 'unavailable') for r in window.session.results.values())
    assert all(label.text() == '— В' for label in window.adc_labels.values())


def test_live_polling_filter_mode_selection_and_profile_continue_skip(window):
    from PySide6.QtTest import QTest
    identify(window)
    window.session.set_result('can.1','passed');window.refresh_results()
    window.mode_box.setCurrentIndex(window.mode_box.findData('selected'))
    window.table.selectRow(list(window.session.by_id).index('can.1'))
    window.timer.start(20)
    assert window.start_button.isEnabled()
    window.result_filter.setCurrentIndex(window.result_filter.findData('problems'))
    assert not window.start_button.isEnabled()
    window.mode_box.setCurrentIndex(window.mode_box.findData('full'))
    window.mode_box.setCurrentIndex(window.mode_box.findData('selected'))
    window.result_filter.setCurrentIndex(window.result_filter.findData('all'))
    assert window.start_button.isEnabled()  # No timer tick needed to fix a stale button.
    QTest.qWait(260)
    assert window.start_button.isEnabled()
    window.optional_button.click();assert not window.start_button.isEnabled()
    window.optional_button.click()
    window.mode_box.setCurrentIndex(window.mode_box.findData('full'))
    assert window.start_button.isEnabled()
    window.profile_box.setCurrentIndex(window.profile_box.findData('v2_vib'))
    window.profile_box.setCurrentIndex(window.profile_box.findData('v2'));identify(window)
    sent=[];window.cycle.send=lambda op,**args:sent.append((op,args)) or len(sent)
    window.cycle.start(['osd.video']);assert window.cycle.waiting_manual
    window.continue_button.click()
    assert sent[-1][1]['test']=='osd.video' and not window.cycle.waiting_manual
    assert not window.start_button.isEnabled()
    window.stop_all();assert not window.start_button.isEnabled()
    window.on_frame(Frame(2,0,0,{'id':window.cycle.stop_id,'ok':True}))
    assert window.start_button.isEnabled()
    window.cycle.start(['osd.video']);window.skip_button.click()
    assert not window.cycle.busy and window.session.results['osd.video'].state=='skipped'
    window.session.dut['version']='0.3.12';window.update_readiness()
    assert not window.start_button.isEnabled() and '0.3.13' in window.readiness_label.text()


def test_full_i2c_connector_flow_pauses_before_and_after_each_test_without_wait_timeout(window):
    from PySide6.QtTest import QTest
    identify(window)
    sent=[];window.cycle.send=lambda op,**args:sent.append((op,args)) or len(sent)
    window.start()
    while window.cycle.current not in ('i2c.j4','i2c.j5'):
        key=window.cycle.current;assert key is not None
        window.cycle.handle(Frame(3,0,0,{'event':'result','test':key,'request_id':window.cycle.pending_id,'state':'passed'}))
    assert window.cycle.current=='i2c.j4'
    window.timer.start(20)
    for key,other in [('i2c.j4','i2c.j5'),('i2c.j5','i2c.j4')]:
        assert window.cycle.current==key and window.cycle.cable['other']==other
        assert 'Все остальные кабели' in window.action_text.text()
        count=len(sent);token=window.cycle.cable['token']
        window.session.clock=lambda:1000000.
        QTest.qWait(250)
        assert len(sent)==count and window.cycle.waiting_manual
        window.continue_button.click();window.continue_button.click()
        assert len(sent)==count+1 and sent[-1][1]['test']==key
        window.cycle.handle(Frame(3,0,0,{'event':'result','test':key,'request_id':window.cycle.pending_id,'state':'passed'}))
        assert window.cycle.restore_pending and window.session.results[key].state=='passed'
        assert window.restore_button.isVisible() or not window.isVisible()
        assert window.board_view._status_kind(window.session.results[key],key)=='passed'
        count=len(sent);QTest.qWait(250);window.continue_button.click()
        assert len(sent)==count and window.cycle.current==key
        window.restore_button.click();window.cycle.restore_cable(token)
        assert window.session.results[key].evidence['cable_restored_by_operator']
    assert window.cycle.current=='imu.0.identity' and not window.cycle.waiting_manual
    assert all(args.get('test')!='i2c.j11' for _,args in sent)
    assert 'GPS2' in window.session.html_report() and 'R20' in window.session.html_report()


@pytest.mark.parametrize('outcome', ['failed','blocked'])
def test_i2c_error_stop_disconnect_and_restore_preserve_result_and_allow_next_run(window,outcome):
    identify(window);sent=[]
    window.cycle.send=lambda op,**args:sent.append((op,args)) or len(sent)
    window.cycle.start(['i2c.j4','i2c.j5'])
    window.continue_button.click();token=window.cycle.cable['token']
    window.cycle.handle(Frame(3,0,0,{'event':'result','test':'i2c.j4','request_id':window.cycle.pending_id,'state':outcome,'code':2201}))
    assert window.cycle.restore_pending and window.session.results['i2c.j4'].state==outcome
    assert window.board_view._status_kind(window.session.results['i2c.j4'],'i2c.j4')==('failed' if outcome=='failed' else 'attention')
    window.stop_all()
    assert not window.cycle.busy and window.cycle.restore_pending
    assert window.session.results['i2c.j4'].state==outcome and 'Верните' in window.action_text.text()
    window.disconnect('Тестовое отключение')
    assert window.cycle.restore_pending and window.restore_button.isEnabled()
    window.restore_button.click()
    assert not window.cycle.cable and not window.cycle.busy
    identify(window)
    assert not window.start_button.isEnabled()  # STOP is still unconfirmed.
    window.on_frame(Frame(2,0,0,{'id':window.cycle.stop_id,'ok':True}))
    window.mode_box.setCurrentIndex(window.mode_box.findData('full'))
    assert window.start_button.isEnabled()
    window.cycle.start(['i2c.j4'])
    assert window.cycle.cable['token']!=token and window.cycle.waiting_manual
    window.cycle.restore_cable(token)
    assert window.cycle.cable['phase']=='disconnect'


def test_heater_buttons_require_fresh_capability_and_explicit_start_stop(window,monkeypatch):
    identify(window)
    window.session.tester['heater_target']=True
    window.session.dut['heater_target']=True
    window.session.sensor(dict(sensor='imu0',temperature_c=25.,sample_count=1,fresh=True))
    sent=[]
    monkeypatch.setattr(window,'send',lambda op,**f:sent.append((op,f)) or len(sent))
    window.cycle.send=window.send
    window.refresh_readings()
    assert not sent and window.heat_apply.isEnabled()
    window.heat_target.lineEdit().setText('NaN')
    window.apply_heater()
    assert not sent
    window.heat_target.setValue(42)
    window.heat_apply.click()
    assert sent==[('run',dict(test='heater.control',profile='v2',target_centi=4200))]
    assert not window.start_button.isEnabled() and not window.heat_apply.isEnabled()
    window.on_frame(Frame(3,3,0,dict(event='heater_ready',request_id=1,dut_uid='DUT-FIXTURE',nonce=5,target_centi=4200)))
    assert window.heater.active
    window.heat_off.click()
    assert sent[-1][0]=='stop' and not window.heater.busy
    window.on_frame(Frame(3,4,0,dict(event='heater_ready',request_id=1,dut_uid='DUT-FIXTURE',nonce=5,target_centi=4200)))
    assert not window.heater.busy


def test_heater_cannot_take_automatic_test_and_closing_connected_window_sends_stop(window,monkeypatch):
    identify(window)
    window.session.tester['heater_target']=window.session.dut['heater_target']=True
    window.session.sensor(dict(sensor='imu0',temperature_c=25.,sample_count=1,fresh=True))
    sent=[]
    monkeypatch.setattr(window,'send',lambda op,**f:sent.append((op,f)) or len(sent))
    window.cycle.send=window.send
    window.cycle.start(['heater.warmup'])
    window.refresh_readings()
    assert not window.heat_apply.isEnabled() and not window.heater.apply(40)
    # A close also sends STOP when only the independent manual controller owns heat.
    window.cycle.current=None
    window.heater.active=True
    window.transport.port=SimpleNamespace(close=lambda:None)
    window.close()
    assert sent[-1][0]=='stop' and not window.heater.busy


def test_heater_off_writes_real_stop_frame_immediately_during_pending_and_after_ready(window):
    from mybox_bench.protocol import Parser
    identify(window)
    window.session.tester['heater_target']=window.session.dut['heater_target']=True
    window.session.sensor(dict(sensor='imu0',temperature_c=25.,sample_count=1,fresh=True))
    wire=[]
    class Port:
        def write(self,data):wire.append(bytes(data));return len(data)
        def close(self):pass
    window.transport.port=Port()
    window.refresh_readings()
    for ready in (False,True):
        window.cycle.stop_problem='';window.cycle.stop_id=None
        window.apply_heater()
        start=Parser().feed(wire[-1])[0].body
        assert start['op']=='run' and start['test']=='heater.control' and start['target_centi']==4000
        assert window.heater.busy and window.heat_off.isEnabled()
        if ready:
            window.on_frame(Frame(3,3,0,dict(event='heater_ready',request_id=start['id'],dut_uid='DUT-FIXTURE',nonce=5,target_centi=4000)))
        window.heat_off.click()  # No sensor refresh or timer between start/ready and Off.
        stop=Parser().feed(wire[-1])[0].body
        assert stop['op']=='stop' and stop['id']==window.cycle.stop_id
        assert not window.heater.busy and window.cycle.stop_problem


def test_manual_duty_100_is_valid_only_with_explicit_target_mode(window):
    identify(window)
    assert window.heat_target.minimum()==40 and window.heat_target.maximum()==60
    target=dict(sensor='heater',sample_count=1,sample_ms=1000,command_ms=1000,fresh=True,
                temperature_c=60.,target_c=60.,heater_active=True,control_mode='target',duty_limit_percent=100,output_percent=100.)
    window.session.sensor(target);window.refresh_readings()
    assert window.duty_plot.points[('duty','Команда ключа')][-1][1]==100
    assert window.record_chart('heater',{**target,'output_percent':100.01},True) is False
    assert window.record_chart('heater',{**target,'control_mode':'automatic','output_percent':100.},True) is False


@pytest.mark.parametrize('optional,key', [(False,'can.2'),(True,'heater.current')])
def test_row_mouse_and_keyboard_only_select_while_explicit_button_opens_correct_board(window,optional,key):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    identify(window)
    sent=[]
    window.cycle.send=lambda *a,**k:sent.append((a,k)) or 1
    if optional: window.optional_button.click()
    window.tabs.setCurrentIndex(0)
    window.show(); QApplication.processEvents()
    row=list(window.session.by_id).index(key)
    window.table.scrollToItem(window.table.item(row,0)); QApplication.processEvents()
    point=window.table.visualItemRect(window.table.item(row,0)).center()
    QTest.mouseClick(window.table.viewport(),Qt.MouseButton.LeftButton,pos=point)
    assert window.tabs.currentIndex()==0 and window.selected_id()==key
    QTest.keyClick(window.table,Qt.Key.Key_Down)
    assert window.tabs.currentIndex()==0 and window.selected_id()!=key
    window.table.selectRow(row)
    assert window.board_button.isEnabled() and window.tabs.currentIndex()==0
    window.board_button.click()  # clicked(False) must not select row zero.
    assert window.tabs.currentWidget() is window.board_view
    assert window.board_view._focus==key and not window.board_view._show_unmapped
    assert window.board_view._location in ('can2','can2_transceiver') if not optional else window.board_view._location.startswith('heater.')
    assert not sent and not window.cycle.busy


def test_board_button_disabled_for_unmapped_sensor(window):
    window.profile_box.setCurrentIndex(window.profile_box.findData('v2_vib'))
    window.tabs.setCurrentIndex(0)
    window.table.selectRow(list(window.session.by_id).index('imu.1.identity'))
    assert not window.board_button.isEnabled()
    assert 'не подтверждено' in window.board_button.toolTip()
    window.open_check_on_board(False)
    assert window.tabs.currentIndex()==0


def test_optional_label_tracks_programmatic_changes_without_navigating_away_from_board(window):
    window.tabs.setCurrentWidget(window.board_view)
    window.select_board_test('safety.button')
    assert window.tabs.currentWidget() is window.board_view
    assert window.optional_button.isChecked() and window.optional_button.text()=='К основным проверкам'
    assert window.selected_id()=='safety.button'
    window.select_board_test('can.2')
    assert window.tabs.currentWidget() is window.board_view
    assert not window.optional_button.isChecked() and window.optional_button.text()=='Необязательные проверки'
    window.optional_button.click()
    assert window.optional_button.text()=='К основным проверкам'
    assert all(window.table.isRowHidden(i)==(not test.optional or not test.applicable) for i,test in enumerate(window.session.tests))
    window.profile_box.setCurrentIndex(window.profile_box.findData('v2_vib'))
    assert window.optional_button.text()=='К основным проверкам'
    window.optional_button.click()
    assert window.optional_button.text()=='Необязательные проверки'
    assert all(window.table.isRowHidden(i)==(test.optional or not test.applicable) for i,test in enumerate(window.session.tests))


def test_rotated_can_hit_region_contains_pins_but_excludes_bounding_box_corner(window):
    from PySide6.QtCore import QPointF
    window.select_board_test('can.2'); window.open_check_on_board(False)
    window.show(); QApplication.processEvents()
    view=window.board_view
    view._select_location('can2_transceiver'); QApplication.processEvents()
    drawing=view.drawing
    path,site=next((path,site) for path,site in drawing._hits if site.key=='can2_transceiver')
    assert drawing._at(path.boundingRect().center()).key=='can2_transceiver'
    # A rotated SOIC is not selectable in the empty corner of its rectangular bounds.
    corner=path.boundingRect().topLeft()+QPointF(1,1)
    assert not path.contains(corner)
    hit=drawing._at(corner)
    assert hit is None or hit.key!='can2_transceiver'


def test_adc_is_live_voltage_only_and_other_device_data_is_ignored(window):
    identify(window)
    window.on_frame(Frame(4, 2, 0, {'source': 'dut', 'dut_uid': 'OTHER', 'sensor': 'adc.voltage', 'adc_voltage_v': 2.5}))
    window.refresh_readings()
    assert window.adc_labels['voltage'].text() == '— В'
    window.on_frame(Frame(4, 3, 0, {'source': 'dut', 'dut_uid': 'DUT-FIXTURE', 'sensor': 'adc.voltage', 'adc_voltage_v': 1.2345, 'sample_count':1, 'fresh':True}))
    window.refresh_readings()
    assert window.adc_labels['voltage'].text() == '25.92 В'
    assert '1.2345 В' in window.adc_raw_labels['voltage'].text()
    assert not any(k.startswith('adc.') for k in window.session.results)


def test_lost_dut_status_invalidates_live_values(window):
    identify(window)
    window.on_frame(Frame(4, 2, 0, {'source': 'dut', 'dut_uid': 'DUT-FIXTURE', 'sensor': 'adc.rssi', 'adc_voltage_v': .9}))
    window.on_frame(Frame(3, 3, 0, {'event': 'link', 'dut_connected': False}))
    window.refresh_readings()
    assert window.session.dut is None and window.adc_labels['rssi'].text() == '— В'


def test_manual_step_waits_even_if_agent_claims_pass(window):
    identify(window)
    window.cycle.send = lambda *args, **kwargs: 13
    window.cycle.start(['osd.video'])
    assert not window.continue_button.isHidden()
    assert window.pass_button.isHidden()
    window.cycle.continue_step()
    window.on_frame(Frame(3, 2, 0, {'event': 'result', 'test': 'osd.video', 'request_id': 13, 'state': 'passed', 'code': 0}))
    assert window.session.results['osd.video'].state == 'needs_action'
    assert window.cycle.waiting_manual
    window.cycle.manual('pass')
    window.on_frame(Frame(2, 3, 0, {'id': 13, 'ok': True}))
    assert window.session.results['osd.video'].state == 'manual_passed'


def test_frozen_sensor_counter_does_not_look_fresh(window):
    identify(window)
    now = [1.0]
    window.session.clock = lambda: now[0]
    window.session.sensor({'sensor': 'imu0', 'sample_count': 5, 'fresh': True})
    now[0] = 4.0
    window.session.sensor({'sensor': 'imu0', 'sample_count': 5, 'fresh': True})
    assert not window.session.readings('imu0')[1]


def test_archived_and_future_models_cannot_be_selected_for_a_new_run(window):
    assert window.profile_box.findData('v1') == -1
    for label in ('Mini 1.3', 'Mini 1.3 Vib'):
        index = window.profile_box.findText(label)
        assert index >= 0 and not window.profile_box.model().item(index).isEnabled()
    assert window.profile_box.currentText() == 'Mini 1.2'


def test_profile_mismatch_clears_old_measurements(window):
    identify(window)
    window.session.sensor({'sensor': 'adc.voltage', 'adc_voltage_v': 1.2})
    window.on_frame(Frame(3, 4, 0, {'event': 'dut_info', 'info': {'role': 'dut', 'uid': 'OTHER', 'profile': 'v1'}}))
    window.refresh_readings()
    assert window.session.dut is None and window.adc_labels['voltage'].text() == '— В'


def test_malformed_frames_do_not_crash_or_complete_current_check(window):
    identify(window)
    window.cycle.send = lambda *a, **k: 21
    window.cycle.start(['uart.j13.rx'])
    window.on_frame(Frame(3, 0, 0, {'event': 'dut_info', 'info': None}))
    for state in (None, [], {}, 42):
        window.on_frame(Frame(3, 0, 0, {'event': 'result', 'test': 'uart.j13.rx', 'request_id': 21, 'state': state}))
    assert window.cycle.current == 'uart.j13.rx'
    window.on_frame(Frame(3, 0, 0, {'event': 'result', 'test': 'uart.j13.rx', 'request_id': 21, 'state': 'passed', 'code': 2002}))
    assert window.session.results['uart.j13.rx'].state == 'running'


def test_close_cancels_and_saves_pending_run(window):
    identify(window)
    window.run_in_progress = True
    window.cycle.send = lambda *a, **k: 22
    window.cycle.start(['uart.j13.rx'])
    window.close()
    import json
    report = json.loads((window.last_report/'report.json').read_text(encoding='utf-8'))
    assert report['dut']['uid'] == 'DUT-FIXTURE'
    assert report['results']['uart.j13.rx']['state'] == 'cancelled'


def test_manual_instructions_remain_visible_on_sensor_tab(window):
    identify(window); window.cycle.send=lambda *a,**k:1
    window.cycle.start(['osd.video']); window.tabs.setCurrentIndex(1)
    assert window.action_panel.parentWidget() is window.centralWidget()
    assert not window.action_panel.isHidden() and not window.continue_button.isHidden()


def test_selected_profile_has_its_actual_pwm_and_i2c_wiring(window):
    window.profile_box.setCurrentIndex(window.profile_box.findData('v2'))
    text=window.instructions.toPlainText()
    assert 'I²C для Mini 1.2 ↔ Mini 1.2' in text and 'R20' in text
    window.profile_box.setCurrentIndex(window.profile_box.findData('v2_vib'))
    text = window.instructions.toPlainText()
    assert 'PWM1: полётник J10/14 → тестер J10/14' in text
    assert 'Telem2 / Ser2 · SERIAL1' in text and 'Telem3 / Ser3 · AUX' in text
    assert 'SWD' not in text and 'измерении тока нагрева' not in text


def test_problem_filter_keeps_active_operator_step_visible(window):
    identify(window); window.cycle.send=lambda *a,**k:1
    window.session.set_result('sd.rw','failed',3304,'read mismatch')
    window.result_filter.setCurrentIndex(1)
    keys=list(window.session.by_id)
    assert not window.table.isRowHidden(keys.index('sd.rw'))
    assert window.table.isRowHidden(keys.index('pwm.1'))
    window.cycle.start(['i2c.j5'])
    assert not window.table.isRowHidden(keys.index('i2c.j5'))


def test_tester_reboot_cancels_run_and_clears_measurements(window):
    identify(window); window.tester_uptime=10000; window.run_in_progress=True
    window.cycle.send=lambda *a,**k:1; window.cycle.start(['uart.j13.rx'])
    window.session.sensor({'sensor':'imu0','sample_count':5,'fresh':True})
    window.on_frame(Frame(3,1,20,{'event':'link','dut_connected':True}))
    assert window.session.tester is None and not window.session.telemetry and not window.cycle.busy
    assert window.last_report and 'перезапустился' in window.connection_label.text()


def test_no_demo_or_smoke_switches_exist_in_production_entry():
    import inspect
    source=inspect.getsource(gui)
    assert '--demo' not in source and '--smoke-test' not in source and 'software_smoke' not in source


def test_profile_mismatch_is_actionable_on_main_screen(window):
    identify(window)
    window.on_frame(Frame(3,1,0,{'event':'dut_info','info':{'role':'dut','uid':'DUT-FIXTURE','profile':'v1'}}))
    assert 'Выберите ревизию' in window.connection_label.text()


def test_com_port_cannot_be_changed_or_rescanned_while_connected(window):
    identify(window)
    assert not window.port_box.isEnabled() and not window.refresh_button.isEnabled()
    window.disconnect()
    assert window.port_box.isEnabled() and window.refresh_button.isEnabled()


def test_tester_alone_does_not_enable_full_board_run(window):
    identify(window)
    window.session.dut = None
    window.refresh_results()
    assert not window.start_button.isEnabled() and 'Не готово' in window.readiness_label.text()
    calls=[]
    window.cycle.send=lambda *a,**k:calls.append((a,k)) or 1
    window.start()
    assert not calls


@pytest.mark.parametrize('target,field,value', [
    ('tester','version','0.3.3'), ('tester','version',None),
    ('dut','version','0.3.3'), ('dut','protocol',2), ('dut','can_evidence',False),
])
def test_incompatible_firmware_blocks_full_and_selected_test(window,target,field,value):
    identify(window)
    getattr(window.session,target)[field]=value
    window.refresh_results()
    assert not window.start_button.isEnabled()
    window.table.selectRow(list(window.session.by_id).index('uart.j7.rx'))
    window.mode_box.setCurrentIndex(1)
    assert not window.start_button.isEnabled() and not window.repeat_button.isEnabled()
    assert window.readiness_label.text().startswith('Не готово:')


def test_full_run_reidentifies_dut_and_selected_run_sends_only_one_test(window):
    identify(window)
    sent=[]
    window.cycle.send=lambda op,**fields:sent.append((op,fields)) or len(sent)
    window.start()
    assert window.session.dut['uid']=='DUT-FIXTURE'
    assert window.cycle.current=='dut.identity' and window.cycle.queue[0]=='uart.j13.tx'
    window.cycle.stop()
    window.start()
    assert sent[-1][0] == 'stop'
    window.cycle.handle(Frame(2, 2, 0, {'id': window.cycle.stop_id, 'ok': True}))
    sent.clear()
    window.mode_box.setCurrentIndex(1)
    window.table.selectRow(list(window.session.by_id).index('uart.j7.rx'))
    window.start()
    assert sent==[('run',{'test':'uart.j7.rx','profile':'v2'})]


def test_optional_section_starts_one_check_and_never_tints_shared_board_nodes(window):
    identify(window)
    rows = {test.id: row for row, test in enumerate(window.session.tests)}
    optional = {test.id for test in window.session.tests if test.optional}
    assert len(optional) == 7 and all(window.table.isRowHidden(rows[key]) for key in optional)
    window.session.set_result('uart.j4.rx', 'passed')
    window.session.set_result('safety.button', 'blocked', 3503, 'Переход не зарегистрирован')
    window.refresh_results()
    window.board_view.update_state(window.session, selected_test='uart.j4.rx')
    assert window.board_view.drawing._states['gps1'] == 'passed'
    assert '3503' not in window.board_view.summary.text()
    assert all('Кнопка safety' not in window.board_view.results.item(i).text()
               for i in range(window.board_view.results.count()))

    sent = []
    window.cycle.send = lambda op, **fields: sent.append((op, fields)) or len(sent)
    window.optional_button.click()
    assert all(not window.table.isRowHidden(rows[key]) for key in optional)
    window.table.selectRow(rows['safety.button'])
    assert window.board_view.drawing._states['gps1'] == 'passed'
    window.start()
    assert window.cycle.waiting_manual and not sent
    window.cycle.continue_step()
    assert sent == [('run', {'test': 'safety.button', 'profile': 'v2'})]
    assert not window.cycle.queue


def test_tester_usb_can_be_checked_without_dut(window):
    identify(window); window.session.dut=None
    window.optional_button.click()
    window.table.selectRow(0)
    assert window.start_button.isEnabled()
    assert 'Связь ПК' in window.readiness_label.text()


def test_error_card_and_saved_report_identify_connector_and_recovery(window):
    import json
    identify(window)
    window.session.set_result('uart.j7.rx','failed',2001,'Нет 64 байт',origin='tester',
                              direction='dut_to_tester',stage='uart_receive',actual=0,expected=64)
    window.table.selectRow(list(window.session.by_id).index('uart.j7.rx'))
    window.refresh_results()
    text=window.detail.toPlainText()
    assert all(value in text for value in ('Telem1 / Ser1','2001','Что проверить','контакт 2','полётник → тестер','Получено: 0'))
    window.save_report()
    report=json.loads((window.last_report/'report.json').read_text(encoding='utf-8'))
    assert report['diagnostics']['uart.j7.rx']['node'].startswith('Telem1 / Ser1')
    assert report['results']['uart.j7.rx']['direction'] == 'dut_to_tester'
    assert 'контакт 2' in (window.last_report/'report.html').read_text(encoding='utf-8')


@pytest.mark.parametrize('key,code,stage', [('can.2',2105,'can_echo'),('uart.j7.rx',2001,'uart_receive'),('can.2',1006,'prepare')])
def test_repair_steps_survive_gui_save_html_and_reopening_without_changing_observation(window,key,code,stage):
    import json
    from mybox_bench.diagnosis import explain
    from mybox_bench.session import Session
    window.session.set_result(key,'failed',code,'Исходное наблюдение <не менять>',stage=stage)
    window.table.selectRow(list(window.session.by_id).index(key))
    window.refresh_results()
    expected=explain(window.session.by_id[key],window.session.results[key],'v2')['checks']
    assert all(step in window.detail.toPlainText() for step in expected)
    window.save_report()
    data=json.loads((window.last_report/'report.json').read_text(encoding='utf-8'))
    assert data['diagnostics'][key]['checks']==expected
    assert data['results'][key]['detail']=='Исходное наблюдение <не менять>'
    html=(window.last_report/'report.html').read_text(encoding='utf-8')
    from html import escape
    assert all(escape(step) in html for step in expected)
    assert '&lt;не менять&gt;' in html
    reopened=Session.from_report(data)
    assert reopened.report()['results']==data['results']
    assert reopened.report()['diagnostics'][key]['checks']==expected


def test_long_error_card_keeps_scroll_across_polls_and_result_updates(window):
    identify(window)
    can_result = dict(stage='can_echo', evidence={
        'can_errors_before': 0,
        'can_errors_after': 1,
        'can_replies': 0,
        'can_dut_observed': True,
        'can_dut_rx': 0,
        'can_dut_tx': 0,
        'can_tester_trace': {'sends': 1, 'first_send': 1, 'first_tx_available': 1, 'silent_pin': 0,
                             'event': {'lec': 3, 'tec': 16, 'rec': 0, 'cel': 2}},
        'can_dut_trace': {'sends': 0, 'silent_pin': 0, 'event': None},
    })
    for test_id in ('can.1', 'can.2'):
        window.session.set_result(test_id, 'failed', 2105, 'Ошибка CAN', **can_result)
    window.tabs.setCurrentIndex(0)
    window.show()
    application = QApplication.instance()
    application.processEvents()
    window.table.selectRow(list(window.session.by_id).index('can.2'))
    application.processEvents()
    scroll = window.detail.verticalScrollBar()
    assert scroll.maximum() > 5
    scroll.setValue(scroll.maximum() // 2)
    application.processEvents()
    position = scroll.value()
    assert 0 < position < scroll.maximum()
    original = window.detail.toPlainText()
    changes = []
    window.detail.textChanged.connect(lambda: changes.append(window.detail.toPlainText()))

    for _ in range(3):
        window.last_ui = 0
        window.poll()
        application.processEvents()
        assert scroll.value() == position
    assert window.detail.toPlainText() == original and not changes

    window.session.set_result('can.2', 'failed', 2105, 'Повтор CAN2', actual='Новый результат', **can_result)
    window.refresh_results()
    application.processEvents()
    assert 'Новый результат' in window.detail.toPlainText()
    assert scroll.value() == position

    window.session.set_result('can.2', 'running', detail='Повтор начат')
    window.refresh_results()
    application.processEvents()
    assert 'Новый результат' not in window.detail.toPlainText()
    assert scroll.value() == min(position, scroll.maximum())

    window.table.selectRow(list(window.session.by_id).index('can.1'))
    application.processEvents()
    assert scroll.maximum() > 5 and scroll.value() == scroll.minimum()



def test_usb_read_failure_saves_interruption_and_can_reconnect(window,monkeypatch):
    identify(window)
    class Port:
        def close(self): pass
        def write(self,data): return len(data)
    window.transport.port=Port()
    window.run_in_progress=True
    window.cycle.send=lambda *a,**k:12
    window.cycle.start(['uart.j7.rx'])
    monkeypatch.setattr(window.transport,'poll',lambda:(_ for _ in ()).throw(OSError('USB removed')))
    window.poll()
    assert not window.cycle.busy and window.transport.port is None
    assert window.last_report and not window.start_button.isEnabled()
    assert window.session.results['uart.j7.rx'].state=='cancelled'
    assert window.session.results['uart.j7.rx'].code==1010
    identify(window)
    window.cycle.handle(Frame(2, 2, 0, {'id': window.cycle.stop_id, 'ok': True}))
    assert window.start_button.isEnabled()


def test_dut_reset_keeps_the_device_error_code_in_interrupted_report(window):
    import json
    identify(window); window.run_in_progress=True
    window.cycle.send=lambda *a,**k:9
    window.cycle.start(['uart.j7.rx'])
    window.on_frame(Frame(3,2,0,{'event':'dut_link','connected':False,'code':1004}))
    report=json.loads((window.last_report/'report.json').read_text(encoding='utf-8'))
    assert report['results']['uart.j7.rx']['code']==1004
    assert report['results']['uart.j7.rx']['stage']=='control_link'
    assert not window.session.dut and not window.start_button.isEnabled()


@pytest.mark.parametrize('profile', ['v2','v2_vib'])
@pytest.mark.parametrize('uart_state,expected_color', [('not_tested','neutral'),('passed','passed'),('failed','failed')])
def test_gps2_excluded_i2c_never_runs_counts_or_colors_uart_and_preserves_history(window,profile,uart_state,expected_color):
    from mybox_bench.session import Session
    window.session.configure(profile)
    identify(window)
    window.session.dut=dict(role='dut',uid='DUT-FIXTURE',profile=profile,protocol=3,version=DUT_VERSION,attempt_sync=True,can_evidence=True)
    window.session.set_result('i2c.j11','failed',2201,'Архив: нет ACK по I2C4')
    for key in ('uart.j11.tx','uart.j11.rx'):
        window.session.set_result(key,uart_state,2001 if uart_state=='failed' else 0)
    raw=window.session.report()
    window.refresh_results()
    row=list(window.session.by_id).index('i2c.j11')
    assert window.table.isRowHidden(row) and 'R20' in window.launch_problem('i2c.j11')
    assert window.session.totals()['failed']==(2 if uart_state=='failed' else 0)
    assert window.session.totals()['passed']==(2 if uart_state=='passed' else 0)
    sent=[];window.cycle.send=lambda *a,**k:sent.append((a,k)) or 1
    window.cycle.start(['i2c.j11'])
    assert not sent and not window.cycle.busy
    window.cycle.start()
    assert 'i2c.j11' not in window.cycle.queue and window.cycle.current!='i2c.j11'
    window.cycle.current=None;window.cycle.queue=[]
    window.board_view.update_state(window.session,selected_test='uart.j11.rx')
    assert not window.board_view.has_test_location('i2c.j11')
    if profile=='v2':
        assert window.board_view.drawing._states['gps2']==expected_color
    reopened=Session.from_report(raw)
    assert reopened.report()['results']==raw['results']
    assert reopened.results['i2c.j11'].code==2201
    html=reopened.html_report()
    assert 'история, без учёта в итоге' in html and 'Архив: нет ACK по I2C4' in html


def test_reset_results_saves_old_report_preserves_connection_setup_and_sends_no_commands(window):
    import json
    identify(window)
    window.session.setup={'sd':False,'pwm':True,'rcin':False}
    window.session.set_result('can.2','failed',2105,'Старое наблюдение')
    window.board_view.update_state(window.session, selected_test='can.2')
    window.session.sensor(dict(sensor='imu0',sample_count=1,fresh=True,temperature_c=25))
    window.plot.add('temperature','IMU0',25)
    window.duty_plot.add('duty','Команда ключа',10)
    previous=window.session.session_id;identities=(window.session.tester,window.session.dut)
    setup=dict(window.session.setup);port=SimpleNamespace(write=lambda b:len(b),close=lambda:None)
    window.optional_button.click()
    window.result_filter.setCurrentIndex(window.result_filter.findData('problems'))
    window.mode_box.setCurrentIndex(window.mode_box.findData('selected'))
    window.transport.port=port
    sent=[];window.send=lambda *a,**k:sent.append((a,k)) or 1
    window.refresh_results();window.reset_button.click()
    old=window.last_report/'report.json';old_bytes=old.read_bytes()
    assert json.loads(old_bytes)['results']['can.2']['code']==2105
    assert window.session.session_id!=previous and window.session.setup==setup
    assert not window.optional_button.isChecked() and window.result_filter.currentData()=='all'
    assert window.mode_box.currentData()=='full' and window.start_button.isEnabled()
    assert (window.session.tester,window.session.dut)==identities and window.transport.port is port
    assert not sent and not window.session.telemetry and not window.plot.points and not window.duty_plot.points
    assert not window.last_sensor_counts and window.session.totals()['done']==0
    assert window.detail.toPlainText().startswith('Выберите проверку')
    assert all(r.state in ('not_tested','unavailable') for r in window.session.results.values())
    assert window.board_view.drawing._states['can2']=='neutral'
    assert old.read_bytes()==old_bytes
    window.transport.port=None


def test_reset_does_not_clear_results_if_saving_previous_report_fails(window,monkeypatch):
    identify(window)
    window.session.set_result('can.2','failed',2105,'Сохранить обязательно')
    before=window.session.report()
    def fail(_):raise OSError('Тест: запись недоступна')
    monkeypatch.setattr(window.session,'save',fail)
    window.reset_results()
    assert window.session.report()==before and window.last_report is None


@pytest.mark.parametrize('gate', ['test','heater','stop_id','stop_problem','restore'])
def test_reset_cannot_bypass_active_operation_stop_or_cable_gate(window,gate):
    identify(window)
    if gate=='test':window.cycle.current='can.2'
    elif gate=='heater':window.heater.active=True
    elif gate=='stop_id':window.cycle.stop_id=99
    elif gate=='stop_problem':window.cycle.stop_problem='STOP не подтверждён'
    else:window.cycle.cable=dict(test='i2c.j4',other='i2c.j5',phase='restore',token='test',confirmed=True)
    old=window.session.session_id
    window.update_readiness()
    assert not window.reset_button.isEnabled() and 'Сначала' in window.reset_button.toolTip()
    window.reset_results()
    assert window.session.session_id==old and window.last_report is None
    window.cycle.current=None;window.heater.active=False;window.cycle.stop_id=None;window.cycle.stop_problem='';window.cycle.cable=None
    window.update_readiness();assert window.reset_button.isEnabled()


def test_grouped_actions_navigation_reports_and_stop_remain_accessible_at_minimum_size(window):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    identify(window);window.resize(1000,680);window.show();QApplication.processEvents()
    assert window.port_box.parentWidget() is window.connection_group
    assert window.mode_box.parentWidget() is window.run_controls
    assert window.start_button.parentWidget() is window.run_controls
    assert window.stop_button.parentWidget() is window.run_controls
    assert window.setup_button.parentWidget() is window.preparation_page
    assert not hasattr(window.board_view,'board_box') and window.board_view._board()=='dut'
    window.board_view.update_state(window.session, selected_test='can.2')
    assert window.board_view.has_test_location('can.2')
    assert not window.board_view.has_test_location('tester.usb')
    assert not hasattr(window.board_view,'face_box')
    for face in ('top','bottom'):
        view=window.board_view
        assert not view.face_panels[face].isHidden()
        key=view._views()[face][0].key
        view.drawings[face].site_clicked.emit(key)
        assert view._faces()==face and view._location==key
        assert window.board_view._board()=='dut'
    width=view.drawings['top'].minimumWidth();view.zoom_in.click()
    assert view.drawings['top'].minimumWidth()>width
    view.zoom_reset.click();assert view.drawings['top'].minimumWidth()==width
    assert window.reset_button.parentWidget() is window.table.parentWidget().parentWidget()
    window.tabs.setCurrentWidget(window.preparation_page)
    assert window.setup_button.isVisible() and window.instructions.isVisible()
    window.tabs.setCurrentIndex(0)
    assert window.reports_button.isVisible() and not window.setup_button.isVisible()
    window.mode_box.setFocus();QTest.keyClick(window.mode_box,Qt.Key.Key_Tab)
    assert window.start_button.hasFocus()
    window.save_report_action.trigger()
    assert window.last_report and window.open_report_button.isEnabled()
    sent=[];window.cycle.send=lambda *a,**k:sent.append((a,k)) or len(sent)
    window.cycle.start(['i2c.j4'])
    for i in range(window.tabs.count()):
        window.tabs.setCurrentIndex(i);QApplication.processEvents()
        assert window.stop_button.isVisible() and window.stop_button.isEnabled()
        assert window.action_panel.isVisible() and window.continue_button.isVisible()
        assert window.rect().contains(window.stop_button.mapTo(window,window.stop_button.rect().center()))
    window.stop_button.click()
    assert sent[-1][0][0]=='stop' and window.cycle.restore_pending
