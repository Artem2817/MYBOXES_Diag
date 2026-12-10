#!/usr/bin/env python3
"""Package the compatible PC, tester and V2 DUT. Never flash or publish."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile
from bench_sources import pc_source_hash
from build_dut import source_hash

ROOT=Path(__file__).resolve().parents[1]
VERSION='0.3.3'


def main():
    app=json.loads((ROOT/'dist/bench-windows-package.json').read_text())
    if app['version']!=VERSION or app['source_sha256']!=pc_source_hash(ROOT) or not app['native_windows_smoke_tested']:
        raise ValueError('Current validated PC executable is required')
    output=ROOT/'dist'/f'MyboxBench-{VERSION}-V2-complete'
    output.mkdir(parents=True,exist_ok=True)
    included=[]
    def copy(source,name):
        target=output/name; target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source,target); included.append(target)
    def write(name,body):
        target=output/name; target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(body,encoding='utf-8',newline='\n'); included.append(target)
    executable=ROOT/'dist/windows-standalone'/app['file']
    if hashlib.sha256(executable.read_bytes()).hexdigest()!=app['sha256']: raise ValueError('EXE checksum mismatch')
    copy(executable,app['file']); copy(ROOT/'dist/bench-windows-package.json','windows-package.json')
    build_ids={}
    for role,kind in [('tester','Tester'),('dut','Dut')]:
        manifest=json.loads((ROOT/f'dist/firmware/{role}-manifest.json').read_text())
        validation=json.loads((ROOT/f'dist/firmware/{role}-validation.json').read_text())
        if manifest['version']!=VERSION or validation['build_id']!=manifest['build_id'] or not validation['descriptor_crc_verified']:
            raise ValueError('Matching validated '+role+' required')
        if role=='dut' and manifest['source_sha256']!=source_hash(): raise ValueError('DUT sources changed')
        if role=='tester':
            digest=hashlib.sha256()
            sources=sorted([*(ROOT/'firmware/bench_tester').iterdir(),*(ROOT/'firmware/bench_shared').iterdir()],key=lambda p:p.relative_to(ROOT).as_posix())
            for source in sources:
                if source.is_file(): digest.update(source.name.encode()+b'\0'+source.read_bytes())
            digest.update((ROOT/'hardware/bench_v2/hwdef.dat').read_bytes())
            if digest.hexdigest()[:16]!=manifest['build_id']: raise ValueError('Tester sources changed')
        names={f'Mybox{kind}-{VERSION}-V2.hex',f'Mybox{kind}-{VERSION}-V2-with-bootloader.hex'}
        selected=[f for f in manifest['files'] if f['name'] in names]
        if len(selected)!=2: raise ValueError('Both HEX variants are required')
        for entry in selected:
            source=ROOT/'dist/firmware'/entry['name']
            if hashlib.sha256(source.read_bytes()).hexdigest()!=entry['sha256']: raise ValueError('HEX checksum mismatch')
            copy(source,entry['name'])
        write(role+'-manifest.json',json.dumps({**manifest,'files':selected},indent=2)+'\n')
        copy(ROOT/f'dist/firmware/{role}-validation.json',role+'-validation.json')
        build_ids[role]=manifest['build_id']
    for source,name in [(ROOT/'docs/BENCH-DUT-0.3.3.ru.md','START.ru.md'),
                        (ROOT/'docs/BENCH-AUDIT-0.3.3.ru.md','BENCH-AUDIT-0.3.3.ru.md'),
                        (ROOT/'docs/BENCH-CONNECTIONS.ru.md','BENCH-CONNECTIONS.ru.md'),
                        (ROOT/'docs/BENCH-PROTOCOL.ru.md','BENCH-PROTOCOL.ru.md'),
                        (ROOT/'config/bench/error-catalog.ru.json','error-catalog.ru.json'),
                        (ROOT/'examples/bench-tests.xml','software-tests.xml'),(ROOT/'LICENSE','LICENSE')]: copy(source,name)
    licenses=ROOT/'dist/windows-standalone/third-party-licenses'
    for source in licenses.rglob('*'):
        if source.is_file(): copy(source,'third-party-licenses/'+source.relative_to(licenses).as_posix())
    vendor=ROOT/'firmware/bench_dut/vendor/tdk'
    copy(vendor/'LICENSE','third-party-licenses/TDK/LICENSE.txt')
    notices=set()
    for source in (vendor/'imu').glob('*'):
        if source.suffix in ('.c','.h'):
            text=source.read_text(encoding='utf-8')
            if text.startswith('/*'): notices.add(text.split('*/',1)[0]+'*/\n')
    write('third-party-licenses/TDK/SOURCE-NOTICES.txt','\n'.join(sorted(notices)))
    copy(vendor/'SOURCE.json','third-party-licenses/TDK/SOURCE.json')
    records=[hashlib.sha256(file.read_bytes()).hexdigest()+'  '+file.relative_to(output).as_posix() for file in sorted(included)]
    write('SHA256SUMS.txt','\n'.join(records)+'\n')
    archive=output.parent/(output.name+'.zip')
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
        for file in sorted(included): bundle.write(file,output.name+'/'+file.relative_to(output).as_posix())
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() is not None: raise ValueError('ZIP checksum failed')
        prefix=output.name+'/'
        names=[line.split('  ',1)[1] for line in records]
        if len(bundle.namelist())!=len(set(names))+1 or set(bundle.namelist())!={prefix+n for n in names}|{prefix+'SHA256SUMS.txt'}:
            raise ValueError('Duplicate or unhashed package entries')
        for record in records:
            digest,name=record.split('  ',1)
            if hashlib.sha256(bundle.read(prefix+name)).hexdigest()!=digest: raise ValueError('ZIP file hash mismatch')
    result={'version':VERSION,'file':archive.name,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
            'bytes':archive.stat().st_size,'hashed_files':len(records),'build_ids':build_ids,'roles':['tester','dut'],
            'dut_profile':'v2','pc_source_matches_build':True,'dut_source_matches_build':True,'tester_source_matches_build':True,
            'zip_checked':True,'hardware_tested':False}
    (ROOT/'dist/stand-validation.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
