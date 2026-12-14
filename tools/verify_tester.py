#!/usr/bin/env python3
"""Validate the tester package without connecting or flashing a board."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys

from intelhex import read

ROOT = Path(__file__).resolve().parents[1]


def verify(directory, checkout=None, role='tester', profile=None):
    key=role+('-'+profile if profile else '')
    manifest = json.loads((directory/(key+'-manifest.json')).read_text())
    if manifest['role'] != role or manifest['dut_images_built'] is not (role=='dut'):
        raise ValueError('Incorrect image role')
    if role=='dut' and 'stem' in manifest:
        expected={manifest['stem']+s for s in ('-bootloader.hex','-with-bootloader.hex','.bin','.elf','.hex')}
        if len(manifest['files'])!=5 or {f['name'] for f in manifest['files']}!=expected:
            raise ValueError('DUT manifest contains missing or unrelated profile files')
    for entry in manifest['files']:
        if hashlib.sha256((directory/entry['name']).read_bytes()).hexdigest() != entry['sha256']:
            raise ValueError('Package hash mismatch: '+entry['name'])
    stem = manifest.get('stem',('MyboxTester-' if role=='tester' else 'MyboxDut-')+manifest['version']+'-V2')
    expected_id={'v1':1478,'v2':1479,'v2_vib':1480,'v2_tester':1479}[manifest.get('profile','v2')]
    if profile and manifest['profile']!=profile: raise ValueError('Wrong DUT profile')
    binary = (directory/(stem+'.bin')).read_bytes()
    application = read(directory/(stem+'.hex'))
    full = read(directory/(stem+'-with-bootloader.hex'))
    boot = read(directory/(stem+'-bootloader.hex'))
    if min(application) != 0x08020000 or max(application) >= 0x081c0000:
        raise ValueError('Application exceeds its reserved flash region')
    if max(boot) >= 0x08020000 or min(boot) != 0x08000000:
        raise ValueError('Invalid bootloader region')
    if set(full) != set(application)|set(boot):
        raise ValueError('Merged HEX has missing or extra addresses')
    if any(full[a] != value for a, value in application.items()):
        raise ValueError('Application differs inside merged HEX')
    if any(full[a] != value for a, value in boot.items()):
        raise ValueError('Bootloader differs inside merged HEX')
    from_hex = bytes(application[a] for a in range(min(application), max(application)+1))
    if from_hex != binary:
        raise ValueError('HEX and BIN differ')
    signature = bytes.fromhex('40a2e4f164689106')
    if binary.count(signature) != 1:
        raise ValueError('Expected one application descriptor')
    offset = binary.index(signature)+8
    crc1, crc2, size, git_hash = struct.unpack_from('<IIII', binary, offset)
    board_id = struct.unpack_from('<H', binary, offset+18)[0]
    if size != len(binary) or board_id != expected_id or not crc1 or not crc2:
        raise ValueError('Invalid application descriptor')
    stack, reset = struct.unpack_from('<II', binary)
    if not (0x08020000 <= (reset & ~1) < 0x08020000+len(binary) and reset & 1):
        raise ValueError('Invalid application reset vector')
    if not any(low <= stack <= high for low, high in [(0x20000000,0x20020000),(0x24000000,0x24080000),(0x30000000,0x30048000),(0x38000000,0x38010000)]):
        raise ValueError('Invalid stack vector')
    crc_verified = False
    if checkout:
        sys.path.insert(0, str(checkout/'Tools/scripts'))
        from uploader import crc32
        if (crc32(binary[:offset]) & 0xffffffff) != crc1 or (crc32(binary[offset+16:]) & 0xffffffff) != crc2:
            raise ValueError('Bootloader descriptor CRC mismatch')
        crc_verified = True
    result = {'role':role,'profile':manifest.get('profile','v2'),'version':manifest['version'],'build_id':manifest['build_id'],
              'files_checked':len(manifest['files']),'application_bytes':len(binary),
              'application_hex_matches_bin':True,'merged_hex_matches_components':True,
              'parameter_sectors_untouched':True,'descriptor_crc_verified':crc_verified,
              'hardware_tested':False,'dut_images_built':role=='dut'}
    (directory/(key+'-validation.json')).write_text(json.dumps(result,indent=2)+'\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory',type=Path,default=ROOT/'dist/firmware')
    parser.add_argument('--checkout',type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.directory,args.checkout),indent=2))
