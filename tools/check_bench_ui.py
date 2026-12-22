#!/usr/bin/env python3
"""Check the ordinary disconnected interface outside the shipped application."""
import argparse
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'pc'))
from PySide6.QtWidgets import QApplication
from mybox_bench.app import Window, setup_font, STYLE
from mybox_bench.catalog import PENDING_MODELS, RUN_PROFILES


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); args.output.mkdir(parents=True,exist_ok=True)
    application=QApplication([]); setup_font(application); application.setStyleSheet(STYLE)
    window=Window(SimpleNamespace(output=str(args.output/'reports')))
    window.timer.stop(); window.show(); application.processEvents()
    assert not window.start_button.isEnabled() and not window.action_panel.isVisible()
    assert not any(r.state in ('passed','manual_passed') for r in window.session.results.values())
    assert window.progress.value()==0
    assert window.profile_box.findData('v1') == -1
    for model in PENDING_MODELS:
        assert not window.profile_box.model().item(window.profile_box.findText(model)).isEnabled()
    for profile in RUN_PROFILES:
        window.profile_box.setCurrentIndex(window.profile_box.findData(profile)); window.refresh_results(); window.refresh_readings()
        application.processEvents()
        assert profile==window.session.profile and 'Проверка завершена' not in window.run_label.text()
        window.grab().save(str(args.output/(profile+'.png')))
    window.resize(1000,680); application.processEvents(); window.grab().save(str(args.output/'compact.png'))
    window.close()
    (args.output/'validation.json').write_text(json.dumps(dict(ordinary_ui=True,profiles=len(RUN_PROFILES),
        disconnected_controls_checked=True,physical_results_claimed=False),indent=2)+'\n',encoding='utf-8')
    print('Ordinary disconnected interface checked for all profiles')


if __name__=='__main__': main()
