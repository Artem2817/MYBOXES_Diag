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
VERSION = '0.3.19'


def main():
    if sys.platform != 'win32':
        raise SystemExit('Build the Windows EXE with Windows Python x64')
    work = ROOT/'.windows-build/bench'
    output = ROOT/'dist/windows-standalone'
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['QT_QPA_PLATFORM'] = 'offscreen'
    subprocess.run([sys.executable,str(ROOT/'tools/check_bench_ui.py'),'--output',str(ROOT/f'examples/ui-{VERSION}')],env=env,check=True,timeout=40)
    name = f'MyboxDiag-{VERSION}-Mini-1.2-Windows-x64'
    if (output/(name+'.exe')).exists(): raise SystemExit('Use a new version; existing EXE is preserved')
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
                    '--name', name, '--distpath', str(output), '--workpath', str(work/'work'), '--specpath', str(work),
                    '--paths', str(ROOT/'pc'), '--add-data', str(ROOT/'config/bench')+';config/bench',
                    '--add-data', str(ROOT/'pc/mybox_bench/board_assets')+';mybox_bench/board_assets',
                    str(ROOT/'pc/run.py')], cwd=ROOT, check=True)
    executable = output/(name+'.exe')
    native = ROOT/f'examples/exe-{VERSION}'
    subprocess.run([sys.executable,str(ROOT/'tools/check_windows_exe.py'),'--exe',str(executable),'--output',str(native)],check=True,timeout=60)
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
                'standalone':True,'native_windows_startup_checked':True,'hardware_tested':False,
                'scope':'physical_bench','legacy_protocol_compatible':False,
                'startup_check':str((native/'validation.json').relative_to(ROOT))}
    (ROOT/'dist/bench-windows-package.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__':
    main()
