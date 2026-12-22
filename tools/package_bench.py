#!/usr/bin/env python3
"""Collect only the tester/PC stage; never include legacy or DUT firmware."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile
from intelhex import verified_full_hex

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.3.1'


def main():
    output = ROOT/'dist'/('MyboxBench-'+VERSION+'-tester-pc')
    output.mkdir(parents=True,exist_ok=True)
    app = json.loads((ROOT/'dist/bench-windows-package.json').read_text())
    tester = json.loads((ROOT/'dist/firmware/tester-manifest.json').read_text())
    validation = json.loads((ROOT/'dist/firmware/tester-validation.json').read_text())
    if app['version'] != VERSION or tester['version'] != VERSION or tester['dut_images_built'] is not False or not validation['descriptor_crc_verified']:
        raise SystemExit('Matching verified tester and PC packages required')
    full = verified_full_hex(ROOT/'dist/firmware',f'MyboxTester-{VERSION}-V2')
    shipped = [entry for entry in tester['files'] if entry['name'] == full.name]
    if len(shipped) != 1 or hashlib.sha256(full.read_bytes()).hexdigest() != shipped[0]['sha256']:
        raise ValueError('Verified full tester HEX required')
    files = [(ROOT/'dist/windows-standalone'/app['file'],app['file']),
             (full,full.name),
             (ROOT/'dist/bench-windows-package.json','windows-package.json'),
             (ROOT/'dist/firmware/tester-manifest.json','tester-manifest.json'),
             (ROOT/'dist/firmware/tester-validation.json','tester-validation.json'),
             (ROOT/'docs/BENCH-0.3.ru.md','GUIDE.ru.md'),
             (ROOT/'docs/BENCH-CONNECTIONS.ru.md','CONNECTIONS.ru.md'),
             (ROOT/'docs/BENCH-AUDIT-0.3.1.ru.md','BENCH-AUDIT-0.3.1.ru.md'),
             (ROOT/'config/bench/error-catalog.ru.json','error-catalog.ru.json'),
             (ROOT/'LICENSE','LICENSE')]
    for source,name in files:
        shutil.copy2(source,output/name)
    packaged_tester = {**tester, 'package_content':'full_hex', 'bootloader_address':'0x08000000', 'files':shipped}
    (output/'tester-manifest.json').write_text(json.dumps(packaged_tester,indent=2)+'\n')
    shutil.copytree(ROOT/'dist/windows-standalone/third-party-licenses',output/'third-party-licenses',dirs_exist_ok=True)
    (output/'START.ru.txt').write_text(
        'MYBOX DIAG 0.3.1 — первый этап: V2-тестер и программа ПК.\n\n'
        '1. Для V2-тестера используйте MyboxTester-0.3.1-V2-with-bootloader.hex. Это не прошивка проверяемой платы.\n'
        '2. Запустите MyboxDiag-0.3.1-windows-x64.exe, выберите COM-порт тестера и подключитесь.\n'
        '3. HEX проверяемых V1/V2/V2 Vib ещё не создавались; пока они не загружены, приложение показывает отсутствие связи с DUT.\n'
        '4. ADC: внешний источник; на ПК только напряжения. PWM14 V1 проверяется вручную.\n'
        '5. DShot и SBUS в этой сборке не реализованы. Физические измерения на плате пока не подтверждены.\n\n'
        'GUIDE.ru.md описывает текущий охват и ограничения. Автоматической прошивки платы нет.\n',encoding='utf-8')
    included = [output/name for _,name in files] + [output/'START.ru.txt']
    included += [p for p in (output/'third-party-licenses').rglob('*') if p.is_file()]
    hashes=[]
    for file in sorted(included):
        if file.is_file():
            hashes.append(hashlib.sha256(file.read_bytes()).hexdigest()+'  '+file.relative_to(output).as_posix())
    (output/'SHA256SUMS.txt').write_text('\n'.join(hashes)+'\n',encoding='utf-8')
    archive=output.parent/(output.name+'.zip')
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
        for file in sorted(included+[output/'SHA256SUMS.txt']):
            bundle.write(file,output.name+'/'+file.relative_to(output).as_posix())
    print(json.dumps({'file':archive.name,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'bytes':archive.stat().st_size,'dut_images_built':False},indent=2))


if __name__=='__main__':
    main()
