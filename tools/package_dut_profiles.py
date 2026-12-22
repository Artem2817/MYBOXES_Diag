#!/usr/bin/env python3
"""Package validated DUT profiles for the existing V2 tester; never flash/publish."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile
from bench_sources import pc_source_hash
from build_dut import ROOT, VERSION, PROFILES, source_hash
from intelhex import verified_full_hex


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    firmware=ROOT/'dist/firmware'
    app=json.loads((ROOT/'dist/bench-windows-package.json').read_text())
    tester=json.loads((firmware/'tester-manifest.json').read_text())
    if app['version']!='0.3.3' or tester['version']!='0.3.3' or app['source_sha256']!=pc_source_hash(ROOT):
        raise ValueError('Compatible existing PC/tester required')
    if sha(ROOT/'dist/windows-standalone'/app['file'])!=app['sha256']:
        raise ValueError('Existing executable checksum mismatch')
    digest=hashlib.sha256()
    for p in sorted([*(ROOT/'firmware/bench_tester').iterdir(),*(ROOT/'firmware/bench_shared').iterdir()],key=lambda p:p.relative_to(ROOT).as_posix()):
        if p.is_file(): digest.update(p.name.encode()+b'\0'+p.read_bytes())
    digest.update((ROOT/'hardware/bench_v2/hwdef.dat').read_bytes())
    if digest.hexdigest()[:16]!=tester['build_id']: raise ValueError('Existing tester sources changed')
    for entry in tester['files']:
        if sha(firmware/entry['name'])!=entry['sha256']: raise ValueError('Existing tester checksum mismatch')
    output=ROOT/'dist'/f'MyboxDut-{VERSION}-all-profiles'
    output.mkdir(parents=True,exist_ok=True)
    included=[]
    def copy(source,name):
        target=output/name; target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source,target); included.append(target)
    def write(name,body):
        target=output/name; target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(body,encoding='utf-8',newline='\n'); included.append(target)
    profiles={}
    for profile in PROFILES:
        key='dut-'+profile
        manifest=json.loads((firmware/(key+'-manifest.json')).read_text())
        validation=json.loads((firmware/(key+'-validation.json')).read_text())
        if manifest['version']!=VERSION or manifest['profile']!=profile or manifest['source_sha256']!=source_hash(profile):
            raise ValueError('Unbuilt/current sources mismatch: '+profile)
        if validation['build_id']!=manifest['build_id'] or validation['profile']!=profile or not validation['descriptor_crc_verified'] or validation['files_checked']!=5:
            raise ValueError('Validated profile required: '+profile)
        full=verified_full_hex(firmware,manifest['stem'])
        shipped=[]
        for entry in manifest['files']:
            source=firmware/entry['name']
            if sha(source)!=entry['sha256']: raise ValueError('DUT checksum mismatch: '+entry['name'])
            if source == full:
                shipped.append(entry)
        if len(shipped) != 1: raise ValueError('Exactly one full HEX per profile is required')
        copy(full,full.name)
        write(key+'-manifest.json',json.dumps({**manifest,'files':shipped,'bootloader_address':'0x08000000'},indent=2)+'\n')
        copy(firmware/(key+'-validation.json'),key+'-validation.json')
        profiles[profile]={'build_id':manifest['build_id'],'board_id':manifest['board_id']}
    for source,name in [
        (ROOT/'docs/BENCH-DUT-0.3.4.ru.md','START.ru.md'),
        (ROOT/'docs/BENCH-DUT-0.3.4.ru.md','BENCH-DUT-0.3.4.ru.md'),
        (ROOT/'docs/BENCH-DUT-0.3.3.ru.md','BENCH-DUT-0.3.3.ru.md'),
        (ROOT/'docs/BENCH-CONNECTIONS.ru.md','BENCH-CONNECTIONS.ru.md'),
        (ROOT/'docs/BENCH-PROTOCOL.ru.md','BENCH-PROTOCOL.ru.md'),
        (ROOT/'examples/bench-0.3.4-tests.xml','software-tests.xml'),
        (ROOT/'config/bench/error-catalog.ru.json','error-catalog.ru.json'),
        (ROOT/'LICENSE','LICENSE')]: copy(source,name)
    for name in ('tdk','tdk70','icm88-reference'):
        vendor=ROOT/'firmware/bench_dut/vendor'/name
        for file in vendor.glob('*'):
            if file.is_file() and (file.name.startswith('LICENSE') or file.name=='SOURCE.json'):
                copy(file,'third-party-licenses/'+name+'/'+file.name)
        notices=set()
        for file in (vendor/'imu').glob('*'):
            if file.suffix in ('.h','.c'):
                text=file.read_text(encoding='utf-8')
                if text.startswith('/*'): notices.add(text.split('*/',1)[0]+'*/\n')
        if notices: write('third-party-licenses/'+name+'/SOURCE-NOTICES.txt','\n'.join(sorted(notices)))
    write('compatibility.json',json.dumps({'dut_version':VERSION,'profiles':profiles,'protocol':3,
        'tester_version':tester['version'],'tester_build_id':tester['build_id'],'pc_version':app['version'],
        'pc_sha256':app['sha256'],'existing_tester_and_pc_unchanged':True,'hardware_tested':False},indent=2)+'\n')
    records={file.relative_to(output).as_posix():sha(file) for file in included}
    if len(records)!=len(included): raise ValueError('Duplicate packaged filenames')
    write('SHA256SUMS.txt',''.join(value+'  '+name+'\n' for name,value in sorted(records.items())))
    archive=output.parent/(output.name+'.zip')
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
        for file in sorted(included): bundle.write(file,output.name+'/'+file.relative_to(output).as_posix())
    with zipfile.ZipFile(archive) as bundle:
        prefix=output.name+'/'
        if bundle.testzip() or len(bundle.namelist())!=len(records)+1:
            raise ValueError('ZIP integrity/entry count failed')
        if set(bundle.namelist())!={prefix+name for name in records}|{prefix+'SHA256SUMS.txt'}:
            raise ValueError('Unhashed ZIP entry')
        for name,value in records.items():
            if hashlib.sha256(bundle.read(prefix+name)).hexdigest()!=value: raise ValueError('ZIP hash mismatch: '+name)
    result={'version':VERSION,'file':archive.name,'sha256':sha(archive),'bytes':archive.stat().st_size,
            'hashed_files':len(records),'profiles':profiles,'compatible_tester_version':'0.3.3','compatible_pc_version':'0.3.3',
            'sources_match':True,'existing_tester_and_pc_unchanged':True,'zip_checked':True,'hardware_tested':False}
    (ROOT/'dist/dut-profiles-validation.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
