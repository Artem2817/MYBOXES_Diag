from pathlib import Path
import subprocess
import sys
import pytest


@pytest.fixture(scope='module')
def tester_hardware_binary(tmp_path_factory):
    root=Path(__file__).resolve().parents[2]
    tmp=tmp_path_factory.mktemp('tester-hardware')
    binary=tmp/('hardware.exe' if sys.platform=='win32' else 'hardware')
    subprocess.run(['g++','-std=c++17','-I',str(root/'tests/bench/native'),'-I',str(root/'firmware/bench_tester'),
                    '-I',str(root/'firmware/bench_shared'),str(root/'tests/bench/native/tester_hardware.cpp'),'-o',str(binary)],check=True)
    return binary


@pytest.mark.parametrize('scenario',['i2c_nack','i2c_read','pwm','ppm'])
def test_production_tester_irq_code(tester_hardware_binary,scenario):
    subprocess.run([str(tester_hardware_binary),scenario],check=True)
