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


@pytest.fixture
def window(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    gui.setup_font(application)
    application.setStyleSheet(gui.STYLE)
    monkeypatch.setattr(gui, 'ports', lambda: [])
    win = gui.Window(SimpleNamespace(output=str(tmp_path), smoke_test=False))
    win.timer.stop()
    win.session.scope = 'software_fixture_no_hardware'
    yield win
    win.close()
    application.processEvents()


def identify(win):
    win.on_frame(Frame(2, 0, 0, {'id': 1, 'role': 'tester', 'protocol': 3, 'profile': 'v2_tester', 'uid': 'FIXTURE'}))
    win.on_frame(Frame(3, 1, 0, {'event': 'dut_info', 'info': {'role': 'dut', 'uid': 'DUT-FIXTURE', 'profile': 'v2'}}))


def test_no_equipment_never_starts_or_shows_green(window):
    assert not window.start_button.isEnabled()
    assert all(r.state in ('not_tested', 'unavailable') for r in window.session.results.values())
    assert all(label.text() == '— В' for label in window.adc_labels.values())


def test_adc_is_live_voltage_only_and_other_device_data_is_ignored(window):
    identify(window)
    window.on_frame(Frame(4, 2, 0, {'source': 'dut', 'dut_uid': 'OTHER', 'sensor': 'adc.voltage', 'adc_voltage_v': 2.5}))
    window.refresh_readings()
    assert window.adc_labels['voltage'].text() == '— В'
    window.on_frame(Frame(4, 3, 0, {'source': 'dut', 'dut_uid': 'DUT-FIXTURE', 'sensor': 'adc.voltage', 'adc_voltage_v': 1.2345, 'sample_count':1, 'fresh':True}))
    window.refresh_readings()
    assert window.adc_labels['voltage'].text() == '1.2345 В'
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


def test_v1_has_no_heater_readout(window):
    window.profile_box.setCurrentIndex(0)
    window.refresh_readings()
    assert window.sensor_table.rowCount() == 2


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
    window.profile_box.setCurrentIndex(0)
    text=window.instructions.toPlainText()
    assert 'PWM1: J10/14 ↔ J10/15' in text and 'PWM14' in text and 'Все внешние I²C V1' in text
    window.profile_box.setCurrentIndex(2)
    assert 'PWM1: J10/14 ↔ J10/14' in window.instructions.toPlainText()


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
