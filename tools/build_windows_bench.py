#!/usr/bin/env python3
"""Package the new bench app, launch its native EXE smoke check, record hashes."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import time
from bench_sources import pc_source_hash

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.3.3'


def main():
    if sys.platform != 'win32':
        raise SystemExit('Build the Windows EXE with Windows Python x64')
    work = ROOT/'.windows-build/bench'
    output = ROOT/'dist/windows-standalone'
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['QT_QPA_PLATFORM'] = 'offscreen'
    subprocess.run([sys.executable, str(ROOT/'pc/run.py'), '--smoke-test', '--output', str(ROOT/'examples/bench-smoke')], env=env, check=True, timeout=40)
    name = f'MyboxDiag-{VERSION}-windows-x64'
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
                    '--name', name, '--distpath', str(output), '--workpath', str(work/'work'), '--specpath', str(work),
                    '--paths', str(ROOT/'pc'), '--add-data', str(ROOT/'config/bench')+';config/bench',
                    str(ROOT/'pc/run.py')], cwd=ROOT, check=True)
    executable = output/(name+'.exe')
    smoke = ROOT/'examples/bench-exe-smoke'
    existing_reports = set(smoke.glob('*/report.json'))
    started = time.time()
    subprocess.run([str(executable), '--smoke-test', '--output', str(smoke)], env=env, check=True, timeout=60)
    reports = list(set(smoke.glob('*/report.json'))-existing_reports)
    if not (smoke/'bench-window.png').exists() or (smoke/'bench-window.png').stat().st_mtime < started-2 or not reports:
        raise SystemExit('Native EXE smoke output missing')
    latest = max(reports, key=lambda p:p.stat().st_mtime)
    report = json.loads(latest.read_text(encoding='utf-8'))
    if report['scope'] != 'software_fixture_no_hardware' or any(r['state']=='passed' for r in report['results'].values()):
        raise SystemExit('Smoke fixture must not claim hardware results')
    notices = output/'third-party-licenses'
    for distribution in Path(sysconfig.get_paths()['purelib']).glob('*.dist-info'):
        for source in distribution.rglob('*'):
            if source.is_file() and any(s in source.name.lower() for s in ('license','copying','metadata')):
                target = notices/distribution.name/source.relative_to(distribution)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source,target)
    manifest = {'version':VERSION,'protocol':3,'file':executable.name,
                'source_sha256':pc_source_hash(ROOT),
                'sha256':hashlib.sha256(executable.read_bytes()).hexdigest(),
                'standalone':True,'native_windows_smoke_tested':True,'hardware_tested':False,
                'scope':'tester_and_pc_first_dut_firmware_last',
                'legacy_protocol_compatible':False,'smoke_report':str(latest.relative_to(ROOT))}
    (ROOT/'dist/bench-windows-package.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__':
    main()
