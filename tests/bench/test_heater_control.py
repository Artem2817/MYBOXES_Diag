from pathlib import Path
import sys
from types import SimpleNamespace
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'pc'))
from mybox_bench.heater import HeaterControl
from mybox_bench.session import Session
from mybox_bench.protocol import Frame
from mybox_bench.readiness import TESTER_VERSION,DUT_VERSION


def control():
    now=[1.0];s=Session(clock=lambda:now[0])
    s.tester=dict(role='tester',profile='v2_tester',version=TESTER_VERSION,protocol=3,attempt_sync=True,heater_target=True)
    s.dut=dict(role='dut',uid='DUT',profile='v2',version=DUT_VERSION,protocol=3,attempt_sync=True,can_evidence=True,heater_target=True)
    s.sensor(dict(sensor='imu0',temperature_c=25.,sample_count=1,fresh=True))
    sent=[];stopped=[];busy=[False]
    h=HeaterControl(lambda:s,lambda op,**f:sent.append((op,f)) or len(sent),lambda:stopped.append(True),lambda:busy[0])
    return SimpleNamespace(h=h,s=s,now=now,sent=sent,stopped=stopped,busy=busy)


def ready(c):
    c.h.handle(Frame(3,0,0,dict(event='heater_ready',request_id=1,dut_uid='DUT',nonce=5,target_centi=4000)))


@pytest.mark.parametrize('bad',[float('nan'),float('inf'),-1,39.99,60.01,'42',None,True])
def test_invalid_target_never_sends(bad):
    c=control();assert not c.h.apply(bad) and not c.sent


def test_start_ack_ready_update_above_42_and_delayed_ready_after_off():
    c=control();assert not c.sent
    assert c.h.apply(40) and c.h.busy and not c.h.active
    assert not c.h.apply(41) and len(c.sent)==1
    ready(c);assert c.h.active
    c.s.sensor(dict(sensor='imu0',temperature_c=61.,sample_count=2,fresh=True))
    assert c.h.apply(60) and c.sent[-1][1]['target_centi']==6000
    c.h.handle(Frame(2,0,0,dict(id=2,ok=True)))
    assert c.h.active and c.h.pending is None
    c.h.off();assert c.stopped and not c.h.busy
    ready(c);c.h.handle(Frame(2,0,0,dict(id=2,ok=True)))
    assert not c.h.busy
    assert not c.h.apply(60)  # 61 C is acceptable only for an already active controller.


@pytest.mark.parametrize('reason',['stale','wrong_role','old_fw','no_capability','wrong_profile','other_test'])
def test_start_is_blocked_without_fresh_compatible_exclusive_dut(reason):
    c=control()
    if reason=='stale':c.now[0]+=.251
    if reason=='wrong_role':c.s.dut['role']='tester'
    if reason=='old_fw':c.s.tester['version']='0.3.12'
    if reason=='no_capability':c.s.dut.pop('heater_target')
    if reason=='wrong_profile':c.s.profile='v2_vib'
    if reason=='other_test':c.busy[0]=True
    assert not c.h.apply(42) and not c.sent


def test_timeout_stale_link_and_disconnect_never_restart():
    c=control();c.h.apply(40);c.now[0]+=3.01;c.h.tick()
    assert c.stopped and not c.h.busy
    ready(c);assert not c.h.active
    c=control();c.h.apply(40);ready(c);c.now[0]+=.251;c.h.tick()
    assert c.stopped and not c.h.busy
    c.h.disconnected();ready(c)
    assert not c.h.busy and len(c.sent)==1


def test_wrong_uid_cannot_confirm_start():
    c=control();c.h.apply(40)
    c.h.handle(Frame(3,0,0,dict(event='heater_ready',request_id=1,dut_uid='OTHER')))
    assert not c.h.active


@pytest.mark.parametrize('temperature,allowed',[(0,True),(60,True),(60.01,False),(-.01,False),(float('nan'),False)])
def test_manual_start_temperature_edges(temperature,allowed):
    c=control();c.s.sensor(dict(sensor='imu0',temperature_c=temperature,sample_count=2,fresh=True))
    assert c.h.apply(60)==allowed


def test_active_manual_cutoff_at_65_and_no_target_above_60():
    c=control();c.h.apply(60);ready(c)
    c.s.sensor(dict(sensor='imu0',temperature_c=64.99,sample_count=2,fresh=True));c.h.tick()
    assert c.h.active
    c.s.sensor(dict(sensor='imu0',temperature_c=65.,sample_count=3,fresh=True));c.h.tick()
    assert c.stopped and not c.h.active
