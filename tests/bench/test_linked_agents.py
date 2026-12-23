"""Connect the actual tester and actual DUT loops over simulated serial cables."""
import json
import subprocess
from pathlib import Path
import sys
import pytest
from test_dut_state import dut_binary
from test_tester_state import tester_binary
from mybox_bench.protocol import Parser, encode
from mybox_bench.session import Session, Cycle


class Bench:
    def __init__(self, tester, dut, profile='v2', *, bounded_dut=False):
        self.profile=profile
        agents = ((tester, 'serve'), (dut, 'serve_bounded' if bounded_dut else 'serve'))
        self.children=[subprocess.Popen([str(p),mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1) for p,mode in agents]
        self.now=1000
        self.request=100
        self.frames=[]
        self.parser=Parser()
        self.pads=[[False,False],[False,False]]
        self.disconnected=set()  # Host-only cable faults, never part of the application.
        self.held=set()
        self.buffered=[]
        self.pc('info')

    def command(self,side,command):
        child=self.children[side]
        child.stdin.write(command+'\n'); child.stdin.flush()
        line=child.stdout.readline()
        assert line, 'Native agent terminated'
        return json.loads(line)

    def route(self,side,output):
        queue=[(side,output)]
        for _ in range(150):
            if not queue: return
            side,output=queue.pop(0)
            for port,hex_data in output['ports'].items():
                if not hex_data: continue
                if port=='0':
                    if side==0: self.frames+=self.parser.feed(bytes.fromhex(hex_data),now=self.now/1000)
                else:
                    if (side, port) in self.disconnected:
                        continue
                    # Physical J13/J7 connect to opposite HAL indices on V1.
                    wired={'1':'2','2':'1'}.get(port,port) if self.profile=='v1' else port
                    if (side, port) in self.held:
                        self.buffered.append((1-side, wired, hex_data))
                        continue
                    queue.append((1-side,self.command(1-side,f'rx {wired} {hex_data}')))
            levels=output['rts']
            if levels!=self.pads[side]:
                self.pads[side]=levels
                queue.append((1-side,self.command(1-side,f'pads {levels[0]} {levels[1]}')))
        raise AssertionError('Agent exchange did not settle')

    def pc(self,op,**fields):
        if op in ('info', 'run'):
            fields['nonce'] = 7
        self.request+=1
        packet=encode({'id':self.request,'op':op,**fields},sequence=self.request,uptime_ms=self.now)
        self.route(0,self.command(0,'rx 0 '+packet.hex()))
        return self.request

    def replay_run(self, request, test):
        packet = encode({'id': request, 'op': 'run', 'nonce': 7, 'test': test, 'profile': self.profile},
                        sequence=request, uptime_ms=self.now)
        self.route(0, self.command(0, 'rx 0 '+packet.hex()))

    def tick(self):
        self.now+=20
        if self.now%200==0: self.pc('ping')
        for side in (0,1): self.route(side,self.command(side,f'tick {self.now}'))

    def run(self,test):
        request=self.pc('run',test=test,profile=self.profile)
        return self.result(request)

    def result(self,request):
        for _ in range(500):
            found=[f.body for f in self.frames if f.body.get('event')=='result' and f.body.get('request_id')==request]
            if found: return found[-1]
            self.tick()
        raise AssertionError(f'No result for request {request}')

    def release(self):
        queued, self.buffered = self.buffered, []
        self.held.clear()
        for side, port, data in queued:
            self.route(side, self.command(side, f'rx {port} {data}'))

    def close(self):
        for child in self.children:
            child.stdin.write('exit\n'); child.stdin.flush()
            child.wait(timeout=5)


def test_real_agents_manual_target_updates_keep_deadline_stop_and_reject_bad_targets(tester_binary,dut_binary):
    bench=Bench(tester_binary,dut_binary)
    try:
        bench.pc('discover',profile='v2')
        for value in (0,3999,4501,0xffffffff):
            rid=bench.pc('run',test='heater.control',profile='v2',target_centi=value)
            assert any(f.kind==2 and f.body.get('id')==rid and f.body.get('ok') is False for f in bench.frames)
        rid=bench.pc('run',test='heater.control',profile='v2',target_centi=4000)
        assert any(f.body.get('event')=='heater_ready' and f.body.get('request_id')==rid for f in bench.frames)
        for _ in range(10):bench.tick()
        update=bench.pc('run',test='heater.control',profile='v2',target_centi=4500)
        assert any(f.kind==2 and f.body.get('id')==update and f.body.get('ok') is True for f in bench.frames)
        other=bench.pc('run',test='heater.warmup',profile='v2')
        assert any(f.kind==2 and f.body.get('id')==other and f.body.get('ok') is False for f in bench.frames)
        for _ in range(12):bench.tick()
        heat=[f.body for f in bench.frames if f.kind==4 and f.body.get('sensor')=='heater']
        assert heat and heat[-1]['target_c']==45 and heat[-1]['heater_active'] is True
        stop=bench.pc('stop')
        for _ in range(10):bench.tick()
        assert any(f.kind==2 and f.body.get('id')==stop and f.body.get('ok') is True for f in bench.frames)
        late=bench.pc('run',test='heater.control',profile='v2',target_centi=4200)
        assert any(f.body.get('event')=='heater_ready' and f.body.get('request_id')==late for f in bench.frames)
    finally:bench.close()


def test_uart_roundtrip_handoff_and_manual_observation(tester_binary,dut_binary):
    bench=Bench(tester_binary,dut_binary)
    try:
        bench.pc('info')
        bench.pc('discover',profile='v2')
        assert any(f.body.get('event')=='dut_info' for f in bench.frames)
        for test in ['uart.j13.tx','uart.j13.rx','uart.j13.flow', 'uart.j7.tx','uart.j7.rx','uart.j7.flow',
                     'uart.j4.tx','uart.j4.rx','uart.j11.tx','uart.j11.rx','uart.j14.tx','uart.j14.rx']:
            result=bench.run(test)
            assert result['state']=='passed', (test,result)
        result=bench.run('osd.video')
        assert result['state']=='needs_action'
        bench.tick()
        bench.pc('manual',test='osd.video',answer='pass')
    finally:
        bench.close()


@pytest.mark.parametrize('limited', [False, True])
def test_all_adc_channels_after_both_handoffs_and_stop(tester_binary, dut_binary, limited):
    channels = {f'adc.{name}' for name in ('voltage', 'current', 'pressure', 'rssi')}
    bench = Bench(tester_binary, dut_binary, bounded_dut=True)

    def sample_window(label):
        bench.frames.clear()
        for _ in range(34):
            bench.tick()
        samples = {}
        for frame in bench.frames:
            if frame.kind == 4 and frame.body.get('sensor') in channels:
                body = frame.body
                assert body['fresh'] is True
                samples.setdefault(body['sensor'], set()).add(body['sample_ms'])
        assert samples.keys() == channels and all(len(times) >= 2 for times in samples.values()), (label, samples)

    try:
        bench.pc('discover', profile='v2')
        sample_window('before handoff')
        if limited:
            for port in (1, 5):
                bench.route(1, bench.command(1, f'txlimit {port} 1024'))
        for reserve, target, previous, following in (('j13', 'j14', 5, 1), ('j14', 'j13', 1, 5)):
            for direction in ('tx', 'rx'):
                assert bench.run(f'uart.{reserve}.{direction}')['state'] == 'passed'
            assert bench.run(f'uart.{target}.rx')['state'] == 'passed'
            assert any(f.body.get('event') == 'control_handoff' and f.body.get('from') == previous
                       and f.body.get('to') == following for f in bench.frames)
            sample_window(f'{previous}→{following}')
        if limited:
            bench.route(1, bench.command(1, 'txlimit 5 140'))
        pending = bench.pc('run', test='uart.j7.rx', profile='v2')
        stop = bench.pc('stop')
        assert bench.result(pending)['state'] == 'cancelled'
        for _ in range(22):
            bench.tick()
        assert any(f.kind == 2 and f.body.get('id') == stop and f.body.get('ok') is True for f in bench.frames)
        if limited:
            bench.route(1, bench.command(1, 'txlimit 5 1024'))
        assert bench.run('uart.j7.rx')['state'] == 'passed'
        sample_window('after STOP and repeat')
        if limited:
            assert any(f.kind == 4 and f.body.get('sensor') == 'adc.rssi' and f.body.get('telemetry_tx_missed', 0) > 0
                       for f in bench.frames)
    finally:
        bench.close()


def test_uart_rx_retains_data_arriving_before_service_ack(tester_binary, dut_binary):
    bench = Bench(tester_binary, dut_binary)
    try:
        bench.pc('discover', profile='v2')
        bench.held.add((1, '5'))  # Delay the ACK on the service link, not the tested UART.
        request = bench.pc('run', test='uart.j7.rx', profile='v2')
        for _ in range(5):
            bench.tick()
        assert bench.buffered, 'Model did not hold the service reply'
        bench.release()
        result = bench.result(request)
        assert result['state'] == 'passed' and result['evidence']['uart_bytes'] == 64, result
    finally:
        bench.close()


def test_stop_during_unacknowledged_handoff_recovers_without_reboot(tester_binary, dut_binary):
    bench = Bench(tester_binary, dut_binary)
    try:
        bench.pc('discover', profile='v2')
        for test in ('uart.j13.tx', 'uart.j13.rx'):
            assert bench.run(test)['state'] == 'passed'
        bench.disconnected.add((1, '5'))
        interrupted = bench.pc('run', test='uart.j14.tx', profile='v2')
        bench.disconnected.clear()
        bench.pc('stop')
        assert bench.result(interrupted)['state'] == 'cancelled'
        result = bench.run('uart.j7.tx')
        assert result['state'] == 'passed', result
    finally:
        bench.close()


@pytest.mark.parametrize('operator_stop', [True, False])
def test_next_run_waits_for_dut_stop_ack_on_abort_and_completion(tester_binary, dut_binary, operator_stop):
    bench = Bench(tester_binary, dut_binary)
    try:
        bench.pc('discover', profile='v2')
        previous = bench.pc('run', test='uart.j7.rx', profile='v2')
        bench.held.add((1, '5'))
        if operator_stop:
            stop_request = bench.pc('stop')
            assert not any(f.kind == 2 and f.body.get('id') == stop_request for f in bench.frames)
        assert bench.result(previous)['state'] == ('cancelled' if operator_stop else 'passed')
        pending = bench.pc('run', test='uart.j11.tx', profile='v2')
        assert not any(f.kind == 2 and f.body.get('id') == pending for f in bench.frames)
        bench.release()
        assert bench.result(pending)['state'] == 'passed'
    finally:
        bench.close()


def test_missing_stop_ack_requires_a_new_confirmed_stop(tester_binary, dut_binary):
    bench = Bench(tester_binary, dut_binary)
    try:
        bench.pc('discover', profile='v2')
        previous = bench.pc('run', test='uart.j7.rx', profile='v2')
        bench.disconnected.add((1, '5'))
        bench.pc('stop')
        assert bench.result(previous)['state'] == 'cancelled'
        queued = bench.pc('run', test='uart.j11.tx', profile='v2')
        for _ in range(110):
            bench.tick()
        assert any(f.kind == 2 and f.body.get('id') == queued and f.body.get('ok') is False for f in bench.frames)
        bench.disconnected.clear()
        bench.pc('discover', profile='v2')
        premature = bench.pc('run', test='uart.j11.tx', profile='v2')
        assert any(f.kind == 2 and f.body.get('id') == premature and f.body.get('ok') is False for f in bench.frames)
        stopped = bench.pc('stop')
        assert any(f.kind == 2 and f.body.get('id') == stopped and f.body.get('ok') is True for f in bench.frames)
        assert bench.run('uart.j11.tx')['state'] == 'passed'
    finally:
        bench.close()


def test_same_uart_after_other_run_abort_and_stale_reply(tester_binary, dut_binary):
    bench = Bench(tester_binary, dut_binary)
    try:
        bench.pc('discover', profile='v2')
        test = 'uart.j7.rx'
        first = bench.run(test)
        assert first['state'] == 'passed'
        assert bench.run('uart.j11.tx')['state'] == 'passed'
        second = bench.run(test)
        assert second['state'] == 'passed'
        interrupted = bench.pc('run', test=test, profile='v2')
        bench.pc('stop')
        old = bench.result(interrupted)
        assert old['state'] == 'cancelled'
        previous_frames = len(bench.frames)
        bench.replay_run(interrupted, test)
        current = bench.pc('run', test=test, profile='v2')
        dut_uid = next(frame.body['info']['uid'] for frame in bench.frames if frame.body.get('event') == 'dut_info')
        stale = encode({'id': old['evidence']['nonce'], 'ok': False, 'uid': dut_uid, 'code': 1006},
                       kind=2, sequence=3, uptime_ms=bench.now)
        bench.route(0, bench.command(0, 'rx 5 ' + stale.hex()))
        latest = bench.result(current)
        repeat = bench.run(test)
        assert latest['state'] == repeat['state'] == 'passed'
        assert len({r['evidence']['nonce'] for r in (first, second, old, latest, repeat)}) == 5
        assert not any(f.body.get('request_id') == interrupted for f in bench.frames[previous_frames:])
    finally:
        bench.close()


@pytest.mark.parametrize('test,side,state,code', [('uart.j7.tx',0,'failed',2001), ('uart.j7.rx',1,'blocked',1006)])
def test_broken_uart_wire_fails_and_recovers_without_restarting_agents(tester_binary,dut_binary,test,side,state,code):
    bench=Bench(tester_binary,dut_binary)
    try:
        bench.pc('discover',profile='v2')
        bench.disconnected.add((side,'2'))  # J7 on V2, while J14 control stays intact.
        result=bench.run(test)
        assert result['state']==state and result['code']==code,result
        bench.disconnected.clear()
        assert bench.run(test)['state']=='passed'
    finally:
        bench.close()


def test_manual_timeout_reaches_pc_through_actual_tester(tester_binary,dut_binary):
    bench=Bench(tester_binary,dut_binary)
    try:
        bench.pc('discover',profile='v2')
        result=bench.run('osd.video')
        request=result['request_id']
        assert result['state']=='needs_action'
        for _ in range(1501): bench.tick()
        replies=[f.body for f in bench.frames if f.body.get('event')=='result' and f.body.get('request_id')==request]
        assert replies[-1]['state']=='blocked' and replies[-1]['code']==9002
    finally:
        bench.close()


def test_pc_cycle_accepts_manual_only_after_actual_tester_ack(tester_binary,dut_binary):
    bench=Bench(tester_binary,dut_binary)
    session=Session(clock=lambda:bench.now/1000)
    cycle=Cycle(session,bench.pc)
    cursor=0
    def drain():
        nonlocal cursor
        while cursor<len(bench.frames):
            frame=bench.frames[cursor]; cursor+=1
            if frame.body.get('role')=='tester': session.tester=frame.body
            if frame.body.get('event')=='dut_info': session.set_dut(frame.body['info'])
            cycle.handle(frame)
    try:
        bench.pc('info'); drain()
        ids=['dut.identity','uart.j13.tx','uart.j13.rx','uart.j14.tx','uart.j14.rx','osd.video']
        cycle.start(ids); drain()
        for _ in range(200):
            if cycle.waiting_manual: break
            bench.tick(); drain(); cycle.tick()
        assert cycle.current=='osd.video' and cycle.waiting_manual
        assert all(session.results[key].state=='passed' for key in ids[:-1])
        cycle.continue_step(); drain()
        assert cycle.awaiting_confirmation
        cycle.manual('pass')
        assert session.results['osd.video'].state=='needs_action'
        drain()
        assert not cycle.busy and session.results['osd.video'].state=='manual_passed'
    finally:
        bench.close()


@pytest.fixture(scope='module',params=[('v1',0),('v2_vib',2)])
def variant_binary(request,tmp_path_factory):
    profile,number=request.param
    root=Path(__file__).resolve().parents[2]
    tmp=tmp_path_factory.mktemp(profile)
    (tmp/'build_id.h').write_text('#define MYBOX_DUT_BUILD_ID "host-variant"\n')
    binary=tmp/('dut.exe' if sys.platform=='win32' else 'dut')
    subprocess.run(['g++','-std=c++17',f'-DMYBOX_DUT_PROFILE={number}',
                    '-I',str(root/'tests/bench/native'),'-I',str(tmp),
                    '-I',str(root/'firmware/bench_dut'),'-I',str(root/'firmware/bench_shared'),
                    str(root/'tests/bench/native/dut.cpp'),'-o',str(binary)],check=True)
    return profile,binary


def test_existing_tester_accepts_variants_and_all_uart_cables(tester_binary,variant_binary):
    profile,binary=variant_binary
    bench=Bench(tester_binary,binary,profile)
    try:
        bench.pc('discover',profile=profile)
        info=[f.body for f in bench.frames if f.body.get('event')=='dut_info'][-1]
        assert info['info']['profile']==profile
        for connector in ('j13','j7','j4','j11','j14'):
            for direction in ('tx','rx'):
                result=bench.run(f'uart.{connector}.{direction}')
                assert result['state']=='passed',result
        for connector in ('j13','j7'):
            result=bench.run(f'uart.{connector}.flow')
            assert result['state']=='passed',result
        for sensor in ('imu.0','baro.0')+ (('imu.1','baro.1') if profile=='v2_vib' else ()):
            result=bench.run(sensor+'.identity')
            assert result['state']=='passed',result
        if profile=='v1':
            assert bench.run('pwm.14.manual')['state']=='needs_action'
        for _ in range(15): bench.tick()
        sensors={f.body.get('sensor') for f in bench.frames if f.kind==4}
        assert {'imu0','baro0'}<=sensors
        if profile=='v2_vib': assert {'imu1','baro1','heater'}<=sensors
        else: assert 'heater' not in sensors and 'imu1' not in sensors
    finally:
        bench.close()
