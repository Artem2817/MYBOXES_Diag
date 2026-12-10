from pathlib import Path
import subprocess
import sys
import pytest


@pytest.fixture(scope='module')
def backend_binary(tmp_path_factory):
    root=Path(__file__).resolve().parents[2]
    tmp=tmp_path_factory.mktemp('backend')
    vendor=root/'firmware/bench_dut/vendor/tdk'
    objects=[]
    for source in (vendor/'imu').glob('*.c'):
        obj=tmp/(source.stem+'.o')
        subprocess.run(['gcc','-std=c99','-ffunction-sections','-fdata-sections','-I',str(vendor),'-c',str(source),'-o',str(obj)],check=True)
        objects.append(str(obj))
    binary=tmp/('backend.exe' if sys.platform=='win32' else 'backend')
    subprocess.run(['g++','-std=c++17','-ffunction-sections','-fdata-sections','-Wl,--gc-sections',
                    '-I',str(root/'tests/bench/native'),'-I',str(root/'firmware/bench_dut'),
                    '-I',str(root/'firmware/bench_shared'),'-I',str(vendor),str(root/'tests/bench/native/backend.cpp'),
                    *objects,'-o',str(binary)],check=True)
    return binary


@pytest.mark.parametrize('scenario',['sensors','imu_stuck_high','imu_io_counter','imu_semaphore','config_drift','osd_refresh_failure','sd_ok','sd_corrupt','sd_existing','sd_write_failure','sd_sync_failure','sd_read_close_failure','i2c','guard_no_spi','can_confirmed','can_unconfirmed','can_error'])
def test_actual_backend(backend_binary,scenario):
    subprocess.run([str(backend_binary),scenario],check=True)
