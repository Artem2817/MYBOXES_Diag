from pathlib import Path
import subprocess
import sys
import pytest


@pytest.fixture(scope='module')
def variant_backends(tmp_path_factory):
    root=Path(__file__).resolve().parents[2]
    tmp=tmp_path_factory.mktemp('variant-drivers')
    fw=root/'firmware/bench_dut'
    objects=[]
    for name in ('tdk','tdk70'):
        vendor=fw/'vendor'/name
        for source in (vendor/'imu').glob('*.c'):
            obj=tmp/(name+'-'+source.stem+'.o')
            prefix=['-include',str(fw/'tdk70_prefix.h')] if name=='tdk70' else []
            subprocess.run(['gcc','-std=c99','-ffunction-sections','-fdata-sections','-I',str(vendor),*prefix,'-c',str(source),'-o',str(obj)],check=True)
            objects.append(str(obj))
    includes=['-I',str(root/'tests/bench/native'),'-I',str(fw),'-I',str(root/'firmware/bench_shared')]
    imu70=tmp/'imu70.o'
    subprocess.run(['g++','-std=c++17','-ffunction-sections','-fdata-sections',*includes,'-I',str(fw/'vendor/tdk70'),'-c',str(fw/'imu70.cpp'),'-o',str(imu70)],check=True)
    binaries={}
    for profile in (0,2):
        binary=tmp/(str(profile)+('.exe' if sys.platform=='win32' else ''))
        subprocess.run(['g++','-std=c++17','-ffunction-sections','-fdata-sections','-Wl,--gc-sections',f'-DMYBOX_DUT_PROFILE={profile}',
                        *includes,'-I',str(fw/'vendor/tdk'),str(root/'tests/bench/native/backend_profiles.cpp'),str(fw/'variants.cpp'),str(imu70),*objects,'-o',str(binary)],check=True)
        binaries[profile]=binary
    return binaries


@pytest.mark.parametrize('scenario',[
    'imu88_raw','imu88_reset','imu88_selftest','imu88_selftest_no_drdy','imu88_selftest_bad_trim',
    'ms5611_raw','ms5611_crc','imu70_raw','imu70_drift','imu70_ff','imu70_selftest','imu70_selftest_failed',
    'imu70_selftest_stuck_flush','spa_pair','vib_feedback','v1_outputs_i2c'])
def test_production_variant_driver(variant_backends,scenario):
    subprocess.run([str(variant_backends[0 if scenario=='v1_outputs_i2c' else 2]),scenario],check=True,timeout=8)
