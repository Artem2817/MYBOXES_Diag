#!/usr/bin/env python3
"""Export verified bench assets and the website index, without publishing."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import zipfile
from bench_sources import pc_source_hash
from build_dut import ROOT, PROFILES, source_hash, VERSION as DUT_VERSION
from intelhex import verified_full_hex

VERSION='0.3.19'
TESTER_VERSION='0.3.13'
REPOSITORY='Artem2817/MYBOXES_Diag'
BASE=f'https://github.com/{REPOSITORY}/releases/download/v{VERSION}/'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/f'dist/release-{VERSION}')
    parser.add_argument('--source-commit')
    parser.add_argument('--tests-log',type=Path)
    parser.add_argument('--previous-kit',type=Path)
    args=parser.parse_args()
    config=json.loads((ROOT/'release.json').read_text(encoding='utf-8'))
    if config['dut_profiles']==['v2']:
        from export_mini12_release import export
        import subprocess
        commit=args.source_commit or subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()
        if not args.tests_log or not args.previous_kit:
            parser.error('Mini 1.2 export requires --tests-log and --previous-kit')
        result=export(ROOT,args.output,commit,args.tests_log,args.previous_kit)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return
    output=args.output.resolve()
    if output.exists() and any(output.iterdir()): raise ValueError('Use an empty export directory')
    output.mkdir(parents=True,exist_ok=True)
    kit=output/f'MyboxBench-{VERSION}-all-profiles'
    kit.mkdir()
    app=json.loads((ROOT/'dist/bench-windows-package.json').read_text())
    if app['version']!=VERSION or app['source_sha256']!=pc_source_hash(ROOT) or not app.get('native_windows_startup_checked'):
        raise ValueError('Validated current PC application required')
    def copy(source,destination):
        destination.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(source,destination)
    def write(destination,body):
        destination.write_text(json.dumps(body,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    def image(manifest,profile,kind):
        stem=manifest.get('stem',f'MyboxTester-{manifest["version"]}-V2')
        name=stem+'-with-bootloader.hex'
        return dict(profile=profile,role=kind,version=manifest['version'],file=BASE+name,
                    sha256=sha(ROOT/'dist/firmware'/name),size=(ROOT/'dist/firmware'/name).stat().st_size,
                    build_id=manifest['build_id'],board_id=manifest['board_id'],hardware_tested=False,
                    bootloader_address='0x08000000',application_address='0x08020000',
                    end_exclusive='0x081c0000',bootloader_included=True)
    manifests={}
    for key,profile in [('tester','v2_tester'),('dut-v1','v1'),('dut-v2','v2'),('dut-v2_vib','v2_vib')]:
        directory=ROOT/'dist/firmware'
        manifest=json.loads((directory/(key+'-manifest.json')).read_text())
        validation=json.loads((directory/(key+'-validation.json')).read_text())
        if validation['build_id']!=manifest['build_id'] or not validation['descriptor_crc_verified']:
            raise ValueError('Validated image required: '+key)
        if key.startswith('dut') and manifest['source_sha256']!=source_hash(profile): raise ValueError('DUT sources changed')
        if key=='tester':
            if manifest['version']!=TESTER_VERSION: raise ValueError('Compatible tester version required')
            digest=hashlib.sha256()
            for p in sorted([*(ROOT/'firmware/bench_tester').iterdir(),*(ROOT/'firmware/bench_shared').iterdir()],key=lambda p:p.relative_to(ROOT).as_posix()):
                if p.is_file(): digest.update(p.name.encode()+b'\0'+p.read_bytes())
            digest.update((ROOT/'hardware/bench_v2/hwdef.dat').read_bytes())
            if digest.hexdigest()[:16]!=manifest['build_id']: raise ValueError('Tester sources changed')
        stem=manifest.get('stem',f'MyboxTester-{manifest["version"]}-V2')
        full=verified_full_hex(directory,stem)
        shipped=[]
        for entry in manifest['files']:
            source=directory/entry['name']
            if sha(source)!=entry['sha256']: raise ValueError('Image hash mismatch')
            if source == full:
                shipped.append(entry)
        if len(shipped) != 1: raise ValueError('Exactly one full HEX per role and profile is required')
        copy(full,kit/full.name); copy(full,output/full.name)
        write(kit/(key+'-manifest.json'),{**manifest,'files':shipped,'bootloader_address':'0x08000000'})
        copy(directory/(key+'-validation.json'),kit/(key+'-validation.json'))
        manifests[profile]=manifest
    executable=ROOT/'dist/windows-standalone'/app['file']
    if sha(executable)!=app['sha256']: raise ValueError('EXE hash mismatch')
    copy(executable,kit/executable.name); copy(executable,output/executable.name)
    copy(ROOT/'dist/bench-windows-package.json',kit/'windows-package.json')
    for p in (ROOT/'dist/windows-standalone/third-party-licenses').rglob('*'):
        if p.is_file(): copy(p,kit/'third-party-licenses'/p.relative_to(ROOT/'dist/windows-standalone/third-party-licenses'))
    dut_kit=ROOT/f'dist/MyboxDut-{DUT_VERSION}-all-profiles'
    checks=(dut_kit/'SHA256SUMS.txt').read_text().splitlines()
    for line in checks:
        digest,name=line.split('  ',1)
        source=dut_kit/name
        if sha(source)!=digest: raise ValueError('DUT package changed')
        if name.startswith('third-party-licenses/'):
            copy(source,kit/name)
    copy(ROOT/f'docs/BENCH-RELEASE-{VERSION}.ru.md',kit/'START.ru.md')
    copy(ROOT/f'docs/BENCH-RELEASE-{VERSION}.ru.md',output/'START.ru.md')
    for name in ('BENCH-CONNECTIONS.ru.md','BENCH-PROTOCOL.ru.md','BENCH-DUT-0.3.4.ru.md','BENCH-FIRST-RUN.ru.md',f'BENCH-RELEASE-{VERSION}.ru.md'):
        copy(ROOT/'docs'/name,kit/name)
    copy(ROOT/f'examples/bench-{VERSION}-tests.xml',kit/'software-tests.xml')
    records={p.relative_to(kit).as_posix():sha(p) for p in kit.rglob('*') if p.is_file()}
    (kit/'SHA256SUMS.txt').write_text(''.join(value+'  '+name+'\n' for name,value in sorted(records.items())),encoding='utf-8')
    archive=output/(kit.name+'.zip')
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
        for p in sorted(kit.rglob('*')):
            if p.is_file(): bundle.write(p,kit.name+'/'+p.relative_to(kit).as_posix())
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() or len(bundle.namelist())!=len(records)+1: raise ValueError('Invalid archive entries')
        for name,value in records.items():
            if hashlib.sha256(bundle.read(kit.name+'/'+name)).hexdigest()!=value: raise ValueError('Archive hash mismatch')
    index=dict(schema=3,version=VERSION,application_version=app['version'],protocol=3,channel='bench',
               architecture='v2_tester_and_board_specific_dut',physical_validation=False,bootloader_included=True,
               profiles=[image(manifests[p],PROFILES[p][3],'dut') for p in PROFILES],
               tester=image(manifests['v2_tester'],'MyboxH743_mini_v2','tester'),
               windows_exe=BASE+executable.name,windows_sha256=app['sha256'],
               bundle=dict(file=BASE+archive.name,sha256=sha(archive),size=archive.stat().st_size),
               repository=REPOSITORY,release_url=f'https://github.com/{REPOSITORY}/releases/tag/v{VERSION}',
               sources_url=f'https://github.com/{REPOSITORY}/tree/v{VERSION}')
    write(output/'diagnostic-index.json',index)
    files=[dict(name=p.name,size=p.stat().st_size,sha256=sha(p)) for p in sorted(output.iterdir()) if p.is_file()]
    write(output/'manifest.json',dict(schema=3,version=VERSION,protocol=3,hardware_tested=False,files=files))
    (output/'SHA256SUMS.txt').write_text(''.join(sha(p)+'  '+p.name+'\n' for p in sorted(output.iterdir()) if p.is_file() and p.name!='SHA256SUMS.txt'),encoding='utf-8')
    print(json.dumps(dict(version=VERSION,output=str(output),archive=archive.name,sha256=sha(archive),files=len(files)+2,kit_files=len(records)),indent=2))


if __name__=='__main__': main()
