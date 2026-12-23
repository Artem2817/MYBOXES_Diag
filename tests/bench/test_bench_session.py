from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'pc'))
from mybox_bench.catalog import tests_for as get_tests
from mybox_bench.protocol import Frame
from mybox_bench.session import Cycle, Session


def identified():
    s = Session(clock=lambda: 10)
    s.tester = {'role': 'tester', 'uid': 'TESTER'}
    s.set_dut({'role': 'dut', 'uid': 'DUT1', 'profile': 'v2'})
    return s


def test_link_loss_result_stops_the_queue_before_the_next_step():
    session = identified()
    calls = []

    def send(op, **fields):
        calls.append((op, fields))
        return len(calls)

    cycle = Cycle(session, send)
    cycle.start(['can.2', 'pwm.1'])
    cycle.handle(Frame(3, 0, 0, {
        'event': 'result', 'test': 'can.2', 'request_id': 1, 'state': 'blocked',
        'origin': 'tester', 'code': 1005, 'stage': 'prepare',
        'detail': 'Потеря служебной связи с проверяемой платой',
    }))
    assert session.results['can.2'].code == 1005
    assert session.results['pwm.1'].state == 'not_tested'
    assert len(calls) == 1 and not cycle.busy


def test_no_pass_without_dut_or_operator_forgery():
    s = Session()
    with pytest.raises(ValueError):
        s.set_result('imu.0.stream', 'passed')
    s = identified()
    with pytest.raises(ValueError):
        s.set_result('uart.j13.tx', 'manual_passed', origin='operator')


def test_changed_uid_clears_live_results_and_telemetry():
    s = identified()
    s.set_result('uart.j13.rx', 'passed')
    s.sensor({'sensor': 'adc.voltage', 'adc_voltage_v': 1.2})
    old = s.session_id
    s.set_dut({'role': 'dut', 'uid': 'DUT2', 'profile': 'v2'})
    assert s.session_id != old
    assert not s.telemetry
    assert s.results['uart.j13.rx'].state == 'not_tested'


def test_ack_and_stale_event_never_advance_test():
    s = identified()
    sent = []
    def send(op, **kw):
        sent.append((op, kw))
        return len(sent)
    cycle = Cycle(s, send)
    cycle.start(['uart.j13.tx', 'uart.j13.rx'])
    cycle.handle(Frame(2, 0, 0, {'id': 1, 'ok': True}))
    assert cycle.current == 'uart.j13.tx'
    cycle.handle(Frame(3, 0, 0, {'event': 'result', 'test': cycle.current, 'request_id': 99, 'state': 'passed'}))
    assert cycle.current == 'uart.j13.tx'
    cycle.handle(Frame(3, 0, 0, {'event': 'result', 'test': cycle.current, 'request_id': 1, 'state': 'passed'}))
    assert cycle.current == 'uart.j13.rx'


def test_manual_requires_device_action_and_never_becomes_automatic_pass():
    s = identified()
    cycle = Cycle(s, lambda *a, **k: 17)
    cycle.start(['osd.video'])
    cycle.manual('pass')
    assert s.results['osd.video'].state == 'needs_action'
    cycle.continue_step()
    assert s.results['osd.video'].state == 'running'
    cycle.handle(Frame(3, 0, 0, {'event': 'result', 'test': 'osd.video', 'request_id': 17, 'state': 'needs_action'}))
    cycle.manual('pass')
    assert s.results['osd.video'].state == 'needs_action'
    cycle.handle(Frame(2, 0, 0, {'id': 17, 'ok': True}))
    assert s.results['osd.video'].state == 'manual_passed'


def test_adc_has_no_automatic_verdict_and_v1_extra_pwm_is_manual():
    for profile in ['v1', 'v2', 'v2_vib']:
        assert not any(t.id.startswith('adc.') for t in get_tests(profile))
    extra = [t for t in get_tests('v1') if t.id == 'pwm.14.manual']
    assert len(extra) == 1 and extra[0].method == 'manual'
    assert not any(t.id == 'pwm.14.manual' for t in get_tests('v2'))


def test_adc_report_distinguishes_fresh_null_stale_and_missing():
    s = identified()
    now = [0.0]
    s.clock = lambda: now[0]
    s.sensor(dict(sensor='adc.pressure', sample_count=10, sample_ms=1000, fresh=True, adc_voltage_v=1.2))
    now[0] = 3.0
    s.sensor(dict(sensor='adc.voltage', sample_count=41, sample_ms=4100, fresh=True, adc_voltage_v=1.25,
                  adc_raw_count=1500, telemetry_tx_missed=2, control_uart=5))
    s.sensor(dict(sensor='adc.current', sample_count=41, sample_ms=4100, fresh=True, adc_voltage_v=None))
    report = s.report()
    channels = report['adc_telemetry']
    assert {key: value['state'] for key, value in channels.items()} == {
        'voltage': 'fresh', 'current': 'unavailable', 'pressure': 'stale', 'rssi': 'missing'}
    assert channels['voltage']['control_uart'] == 5 and channels['voltage']['telemetry_tx_missed'] == 2
    assert channels['pressure']['relative_lag_ms'] == 3100
    assert channels['current']['adc_voltage_v'] is None
    assert Session.from_report(report).adc_telemetry() == channels
    report.pop('adc_telemetry')  # Reports from 0.3.8 kept the original samples only.
    rendered = Session.from_report(report)
    assert rendered.adc_telemetry() == channels
    assert 'Телеметрия АЦП' in rendered.html_report()


def test_optional_checks_are_skipped_only_in_a_full_run_and_preserved_in_archive():
    optional = {'heater.current', 'swd.external', 'tester.usb', 'usb.dut', 'buzzer.audio', 'safety.button', 'safety.led'}
    live = identified()
    sent = []
    cycle = Cycle(live, lambda op, **args: sent.append((op, args)) or len(sent))
    assert {test.id for test in live.tests if test.optional} == optional
    cycle.start()
    assert optional.isdisjoint([cycle.current, *cycle.queue])
    assert {'heater.warmup', 'heater.off', 'led.visual', 'osd.video'} <= set(cycle.queue)
    assert all(live.results[key].state == 'skipped' and live.results[key].evidence['optional_not_run'] for key in optional)
    assert live.totals()['optional_not_run'] == 7 and live.totals()['skipped'] == 0

    history = Session.from_report({'profile': 'v2', 'version': '0.3.8', 'results': {
        'heater.current': {'state': 'blocked', 'code': 3105},
        'swd.external': {'state': 'manual_passed', 'code': 0},
        'tester.usb': {'state': 'passed', 'code': 0},
        'usb.dut': {'state': 'skipped', 'code': 9002},
        'heater.off': {'state': 'passed', 'code': 0},
    }})
    assert history.results['heater.current'].code == 3105
    assert history.results['swd.external'].state == 'manual_passed'
    assert history.results['tester.usb'].state == 'passed'
    assert history.results['usb.dut'].state == 'skipped'
    assert history.results['heater.off'].state == 'passed'
    html = history.html_report()
    assert all(title in html for title in ('Подогрев: изменение тока', 'SWD и режим загрузки',
                                          'Связь ПК с тестером', 'USB проверяемой платы'))
    sent.clear()
    Cycle(history, lambda op, **args: sent.append((op, args))).start(list(optional))
    assert not sent


def test_missing_dut_blocks_remaining_cases_without_sensor_fault_claims():
    s = Session()
    s.tester = {'role': 'tester'}
    cycle = Cycle(s, lambda *a, **k: 1)
    cycle.start(['imu.0.identity', 'baro.0.identity', 'sd.rw'])
    assert not cycle.busy
    assert all(s.results[k].state == 'blocked' for k in ['imu.0.identity', 'baro.0.identity', 'sd.rw'])


def test_report_escapes_hardware_text_and_preserves_scope(tmp_path):
    s = identified()
    s.scope = 'software_fixture_no_hardware'
    s.set_result('dut.identity', 'failed', 1006, '<script>danger</script>')
    report = s.save(tmp_path)
    html = (report/'report.html').read_text(encoding='utf-8')
    assert '<script>' not in html and '&lt;script&gt;' in html
    assert 'software_fixture_no_hardware' in html


def test_sensor_freshness_uses_reception_time_and_profile_is_checked():
    now = [1.0]
    s = identified()
    s.clock = lambda: now[0]
    s.sensor({'sensor': 'imu0', 'sample_count': 10, 'fresh': True})
    assert s.readings('imu0')[1]
    now[0] = 4.0
    assert not s.readings('imu0')[1]
    with pytest.raises(ValueError):
        s.set_dut({'role': 'dut', 'uid': 'OTHER', 'profile': 'v1'})


@pytest.mark.parametrize('state,code,origin', [('passed', 2002, 'tester'), ('passed', True, 'tester'),
                                           (None, 0, 'tester'), ('passed', 0, {})])
def test_malformed_or_contradictory_results_rejected(state, code, origin):
    s = identified()
    with pytest.raises(ValueError):
        s.set_result('uart.j13.rx', state, code, origin=origin)
    assert s.results['uart.j13.rx'].state == 'not_tested'


def test_new_run_requires_fresh_identity():
    s = identified()
    s.configure('v2')
    assert s.dut is None
    with pytest.raises(ValueError):
        s.set_result('uart.j13.rx', 'passed')


def test_alternating_stale_counters_cannot_renew_freshness():
    now = [1.0]
    s = identified()
    s.clock = lambda: now[0]
    s.sensor({'sensor': 'imu0', 'sample_count': 100, 'fresh': True})
    for counter in (99, 100, 99, 100):
        now[0] += 1
        s.sensor({'sensor': 'imu0', 'sample_count': counter, 'fresh': True})
    assert not s.readings('imu0')[1]
    s.sensor({'sensor': 'imu0', 'sample_count': 101, 'fresh': True})
    assert s.readings('imu0')[1]


def test_failed_send_ends_cycle_without_running_following_checks():
    s = identified()
    cycle = Cycle(s, lambda *a, **k: -1)
    cycle.start(['uart.j13.tx', 'uart.j13.rx'])
    assert not cycle.busy and s.results['uart.j13.tx'].state == 'blocked'
    assert s.results['uart.j13.rx'].state == 'not_tested'


def test_missing_counter_cannot_bypass_frozen_sensor_detection():
    now=[1.0]
    s=identified(); s.clock=lambda:now[0]
    s.sensor({'sensor':'imu0','sample_count':5,'fresh':True})
    now[0]=4.0
    s.sensor({'sensor':'imu0','fresh':True})
    assert not s.readings('imu0')[1]


@pytest.mark.parametrize('fresh',[0,1,'true','false',None])
def test_freshness_flag_requires_a_boolean(fresh):
    s=identified()
    s.sensor({'sensor':'imu0','sample_count':1,'fresh':fresh})
    assert not s.readings('imu0')[1]


@pytest.mark.parametrize('reply',[True,False,None])
def test_manual_confirmation_requires_matching_ack_and_has_timeout(reply):
    now=[1.0]; s=identified(); s.clock=lambda:now[0]
    sent=[]
    def send(op,**kw): sent.append((op,kw)); return len(sent)
    cycle=Cycle(s,send); cycle.start(['osd.video']); cycle.continue_step()
    cycle.handle(Frame(3,1,0,{'event':'result','test':'osd.video','request_id':1,'state':'needs_action','code':9002}))
    cycle.manual('pass')
    assert cycle.busy and s.results['osd.video'].state=='needs_action'
    cycle.handle(Frame(2,2,0,{'id':99,'ok':True}))
    assert s.results['osd.video'].state=='needs_action'
    if reply is None:
        now[0]+=4; cycle.tick()
    else: cycle.handle(Frame(2,3,0,{'id':2,'ok':reply}))
    assert not cycle.busy
    assert s.results['osd.video'].state==('manual_passed' if reply else 'blocked')


def test_manual_failed_send_never_claims_pass():
    s=identified(); ids=iter([1,-1,3])
    cycle=Cycle(s,lambda *a,**k:next(ids)); cycle.start(['osd.video']); cycle.continue_step()
    cycle.handle(Frame(3,0,0,{'event':'result','test':'osd.video','request_id':1,'state':'needs_action'}))
    cycle.manual('pass')
    assert s.results['osd.video'].state=='blocked' and not cycle.busy


def test_manual_window_expires_locally_and_late_ack_cannot_restore_pass():
    now=[1.0]; s=identified(); s.clock=lambda:now[0]
    cycle=Cycle(s,lambda *a,**k:1); cycle.start(['osd.video']); cycle.continue_step()
    cycle.handle(Frame(3,0,0,{'event':'result','test':'osd.video','request_id':1,'state':'needs_action'}))
    now[0]+=31; cycle.tick(); cycle.manual('pass')
    cycle.handle(Frame(2,0,0,{'id':1,'ok':True}))
    assert s.results['osd.video'].state=='blocked' and s.results['osd.video'].code==9002


def test_skipped_step_counts_as_finished_but_not_passed():
    s=identified(); cycle=Cycle(s,lambda *a,**k:1)
    cycle.start(['i2c.j5']); cycle.skip()
    assert s.results['i2c.j5'].state=='skipped'
    assert s.totals()['done']==1 and s.totals()['passed']==0 and s.totals()['unavailable']==2


def test_archived_mini_11_roundtrips_with_correct_display_name():
    archived = Session.from_report({'profile': 'v1', 'version': '0.3.6', 'results': {
        'uart.j7.rx': {'state': 'blocked', 'code': 1006},
    }})
    assert archived.profile == 'v1' and archived.results['uart.j7.rx'].code == 1006
    assert 'MYBOX DIAG · Mini 1.1' in archived.html_report()


def test_legacy_i2c_setup_does_not_skip_connectors_or_gps2_attempt():
    s=identified();s.setup={'sd':False,'pwm':False,'rcin':True,'all_i2c':True,'i2c4_scl_confirmed':False}
    sent=[];cycle=Cycle(s,lambda op,**args:sent.append((op,args)) or len(sent))
    cycle.full_run=True
    cycle.queue=['pwm.1','rcin.ppm','sd.rw','stress.combined','i2c.j4','i2c.j5','i2c.j11','uart.j11.tx']
    cycle._next()
    assert cycle.current=='rcin.ppm' and s.results['pwm.1'].evidence=={'not_connected':True}
    cycle.handle(Frame(3,0,0,{'event':'result','test':'rcin.ppm','request_id':cycle.pending_id,'state':'passed'}))
    for key in ('i2c.j4','i2c.j5'):
        assert cycle.current==key and cycle.waiting_manual and cycle.cable['phase']=='disconnect'
        token=cycle.cable['token'];cycle.continue_step()
        cycle.handle(Frame(3,0,0,{'event':'result','test':key,'request_id':cycle.pending_id,'state':'passed'}))
        assert cycle.restore_pending and cycle.current==key
        assert s.results[key].state=='passed' and s.results[key].evidence['cable_disconnected_by_operator']
        assert 'shared_i2c2' not in s.results[key].evidence
        cycle.restore_cable(token)
        assert s.results[key].evidence['cable_restored_by_operator']
    assert cycle.current=='i2c.j11' and not cycle.waiting_manual
    cycle.handle(Frame(3,0,0,{'event':'result','test':'i2c.j11','request_id':cycle.pending_id,'state':'failed','code':2201}))
    assert cycle.current=='uart.j11.tx' and s.results['i2c.j11'].code==2201
    assert s.results['sd.rw'].state==s.results['stress.combined'].state=='skipped'


def test_selected_service_uart_first_checks_both_directions_of_the_reserve():
    s = identified()
    s.dut['control_uart'] = 1
    sent = []
    cycle = Cycle(s, lambda op, **args: sent.append(args['test']) or len(sent))
    cycle.start(['uart.j13.tx'])
    for request, name in enumerate(('uart.j14.tx', 'uart.j14.rx'), 1):
        cycle.handle(Frame(3, 0, 0, {'event': 'result', 'test': name, 'request_id': request, 'state': 'passed'}))
    assert sent == ['uart.j14.tx', 'uart.j14.rx', 'uart.j13.tx']


def test_unsupported_modes_are_not_sent_to_hardware():
    s=identified(); sent=[]; cycle=Cycle(s,lambda *a,**k:sent.append(k))
    cycle.start(['dshot.capture','rcin.sbus'])
    assert not cycle.busy and not sent
