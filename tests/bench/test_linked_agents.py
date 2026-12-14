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
    def __init__(self, tester, dut, profile='v2'):
        self.profile=profile
        self.children=[subprocess.Popen([str(p),'serve'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,bufsize=1) for p in (tester,dut)]
        self.now=1000
        self.request=100
        self.frames=[]
        self.parser=Parser()
        self.pads=[[False,False],[False,False]]
        self.disconnected=set()  # Host-only cable faults, never part of the application.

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
                    queue.append((1-side,self.command(1-side,f'rx {wired} {hex_data}')))
            levels=output['rts']
            if levels!=self.pads[side]:
                self.pads[side]=levels
                queue.append((1-side,self.command(1-side,f'pads {levels[0]} {levels[1]}')))
        raise AssertionError('Agent exchange did not settle')

    def pc(self,op,**fields):
        self.request+=1
        packet=encode({'id':self.request,'op':op,**fields},sequence=self.request,uptime_ms=self.now)
        self.route(0,self.command(0,'rx 0 '+packet.hex()))
        return self.request

    def tick(self):
        self.now+=20
        if self.now%200==0: self.pc('ping')
        for side in (0,1): self.route(side,self.command(side,f'tick {self.now}'))

    def run(self,test):
        request=self.pc('run',test=test,profile=self.profile)
        for _ in range(500):
            found=[f.body for f in self.frames if f.body.get('event')=='result' and f.body.get('request_id')==request]
            if found: return found[-1]
            self.tick()
        raise AssertionError('No result for '+test)

    def close(self):
        for child in self.children:
            child.stdin.write('exit\n'); child.stdin.flush()
            child.wait(timeout=5)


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
        ids=['tester.usb','dut.identity','uart.j13.tx','uart.j13.rx','uart.j14.tx','uart.j14.rx','osd.video']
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
