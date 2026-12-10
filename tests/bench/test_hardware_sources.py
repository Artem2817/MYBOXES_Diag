"""Protect the published snapshots and the new bench's separately pinned sources."""
import hashlib
import json
import re
import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_published_hardware_snapshots_are_untouched():
    manifest = json.loads((ROOT/'hardware/SOURCE.json').read_text())
    for item in manifest['files']:
        assert hashlib.sha256((ROOT/item['path']).read_bytes()).hexdigest() == item['sha256']


def test_bench_hwdefs_match_pinned_design_sources():
    config = ROOT/'config/bench'
    manifest = json.loads((config/'wiring.json').read_text())
    for board in manifest['boards']:
        assert hashlib.sha256((config/board['source']).read_bytes()).hexdigest() == board['sha256']


@pytest.mark.parametrize('profile,source,board_id,number',[
    ('v1','MyboxH743_mini',1478,0),('v2','MyboxH743_mini_v2',1479,1),('v2_vib','MyboxH743_mini_v2_vib',1480,2)])
def test_dut_profiles_keep_physical_bus_and_timer_pins(profile,source,board_id,number):
    original=(ROOT/f'config/bench/sources/{source}.hwdef.dat').read_text()
    diagnostic=(ROOT/f'hardware/bench_dut_{profile}/hwdef.dat').read_text()
    def signals(text):
        return {tuple(line.split()[:3]) for line in text.splitlines()
                if re.match(r'^P[A-E]\d+ (?:SPI|I2C|SDMMC|TIM|USART|UART|OTG|JTMS|JTCK)',line)}
    expected=signals(original)
    if profile!='v1':
        expected.remove(('PB4','TIM3_CH1','TIM3'))  # buzzer is toggled by the independent guard
        assert 'PB4 TEST_BUZZER OUTPUT LOW GPIO(77)' in diagnostic
    assert signals(diagnostic)==expected
    assert f'APJ_BOARD_ID {board_id}\n' in diagnostic
    assert f'define MYBOX_DUT_PROFILE {number}\n' in diagnostic
    assert 'FLASH_RESERVE_START_KB 128\n' in diagnostic and 'FLASH_RESERVE_END_KB 256\n' in diagnostic
    assert 'define HAL_USE_EMPTY_STORAGE 1\n' in diagnostic
    assert not any(line.startswith(('IMU ','BARO ','STORAGE_FLASH_PAGE ')) for line in diagnostic.splitlines())
    assert 'PC4 PRESSURE_SENS ADC1 SCALE(1)' in diagnostic
    assert ' OTG2' not in next(line for line in diagnostic.splitlines() if line.startswith('SERIAL_ORDER '))


@pytest.mark.parametrize('name',['tdk','tdk70'])
def test_vendor_sdk_bytes_match_pinned_upstream(name):
    vendor=ROOT/'firmware/bench_dut/vendor'/name
    manifest=json.loads((vendor/'SOURCE.json').read_text())
    for item in manifest['files']:
        assert hashlib.sha256((vendor/item['path']).read_bytes()).hexdigest()==item['sha256']
