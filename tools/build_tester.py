#!/usr/bin/env python3
"""Build only the V2 tester. Never builds or flashes a DUT image."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from bench_can_platform import bench_can_platform
from bench_rtt_platform import bench_rtt_platform, verify_rtt_elf

ROOT = Path(__file__).resolve().parents[1]
PINNED = 'd730fc57ba2bdba6a80551867e638af3bf05425e'
BOARD = 'MBX_V2_Test'
VERSION = '0.3.13'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--checkout', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=checkout, text=True).strip()
    if head != PINNED:
        raise SystemExit(f'Expected platform {PINNED}, found {head}')
    dest = checkout / 'libraries/AP_HAL/examples/MyboxBenchTester'
    hw = checkout / 'libraries/AP_HAL_ChibiOS/hwdef' / BOARD
    dest.mkdir(parents=True, exist_ok=True)
    hw.mkdir(parents=True, exist_ok=True)
    sources = sorted([*(ROOT/'firmware/bench_tester').iterdir(), *(ROOT/'firmware/bench_shared').iterdir()],
                     key=lambda p:p.relative_to(ROOT).as_posix())
    source_digest = hashlib.sha256()
    for source in sources:
        if source.is_file():
            source_digest.update(source.name.encode() + b'\0' + source.read_bytes())
            shutil.copy2(source, dest/source.name)
    source_digest.update((ROOT/'hardware/bench_v2/hwdef.dat').read_bytes())
    build_id = source_digest.hexdigest()[:16]
    (dest/'build_id.h').write_text('#pragma once\n#define MYBOX_BENCH_BUILD_ID "'+build_id+'"\n')
    shutil.copy2(ROOT/'hardware/bench_v2/hwdef.dat', hw/'hwdef.dat')
    env = os.environ.copy()
    env['PYTHONHASHSEED'] = '0'
    env['SOURCE_DATE_EPOCH'] = '1796763600'
    compatibility = checkout/'bench-python-compat'
    compatibility.mkdir(exist_ok=True)
    (compatibility/'sitecustomize.py').write_text("import builtins\noriginal=builtins.open\ndef compatible(file,mode='r',*args,**kwargs):\n return original(file,mode.replace('U',''),*args,**kwargs)\nbuiltins.open=compatible\n")
    env['PYTHONPATH'] = str(compatibility) + os.pathsep + env.get('PYTHONPATH', '')
    output = ROOT/'dist/firmware'
    output.mkdir(parents=True, exist_ok=True)
    with bench_can_platform(checkout) as can_trace_hash, bench_rtt_platform(checkout, hw/'hwdef.dat') as rtt_layout_hash, (output/'tester-build.log').open('w') as log:
        for command in [[sys.executable, 'waf', 'configure', '--board', BOARD, '--disable-scripting', '--consistent-build'],
                        [sys.executable, 'waf', '--targets', 'examples/MyboxBenchTester', '-j', str(args.jobs)]]:
            print(' '.join(command), flush=True)
            subprocess.run(command, cwd=checkout, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    elf = checkout/'build'/BOARD/'examples/MyboxBenchTester'
    stem = f'MyboxTester-{VERSION}-V2'
    objcopy = shutil.which('arm-none-eabi-objcopy')
    if not objcopy:
        raise SystemExit('arm-none-eabi-objcopy is required')
    for extension, format_ in [('hex', 'ihex'), ('bin', 'binary')]:
        subprocess.run([objcopy, '--gap-fill', '0xFF', '-O', format_, str(elf), str(output/f'{stem}.{extension}')], check=True)
    native_bin = checkout/'build'/BOARD/'bin/MyboxBenchTester.bin'
    if native_bin.exists() and native_bin.read_bytes() != (output/f'{stem}.bin').read_bytes():
        raise SystemExit('ELF-derived and platform-generated application binaries differ')
    shutil.copy2(elf, output/f'{stem}.elf')
    boot_bin = checkout/'Tools/bootloaders/MyboxH743_mini_v2_bl.bin'
    boot_hex = output/f'{stem}-bootloader.hex'
    subprocess.run([objcopy, '-I', 'binary', '-O', 'ihex', '--change-addresses', '0x08000000', str(boot_bin), str(boot_hex)], check=True)
    sys.path.insert(0, str(ROOT/'tools'))
    from intelhex import merge
    merge(boot_hex, output/f'{stem}.hex', output/f'{stem}-with-bootloader.hex')
    files = sorted(output.glob(stem+'*'))
    manifest = {'version': VERSION, 'role': 'tester', 'profile': 'v2_tester', 'protocol': 3,
                'platform_commit': head, 'build_id': build_id, 'board_id': 1479, 'hardware_tested': False, 'attempt_sync': True,
                'dut_images_built': False, 'application_address': '0x08020000', 'can_trace_driver_sha256': can_trace_hash, 'rtt_layout_sha256':rtt_layout_hash, 'rtt':verify_rtt_elf(elf),
                'files': [{'name': p.name, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in files]}
    (output/'tester-manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
