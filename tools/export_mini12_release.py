"""Verified Mini 1.2 MBX3 export used by export_bench_release.py."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile
from bench_sources import pc_source_hash
from intelhex import read as ihex, verified_full_hex


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path,body):
    path.write_text(json.dumps(body,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def export(root,output,commit,tests_log,previous):
    config=read(root/'release.json');version=config['bundle_version']
    assert config['application_version']==version and config['dut_profiles']==['v2'] and config['protocol']==3
    assert len(commit)==40 and all(c in '0123456789abcdef' for c in commit)
    output=output.resolve()
    assert not output.exists(), 'Preserve an existing release; use an empty new output path'
    app=read(root/'dist/bench-windows-package.json')
    assert app['version']==version and app['source_sha256']==pc_source_hash(root)
    startup=read(root/app['startup_check'])
    assert startup['native_startup_checked'] and startup['normal_close_checked'] and not startup['hardware_connected']
    executable=root/'dist/windows-standalone'/app['file'];assert sha(executable)==app['sha256']
    tests=tests_log.read_text(encoding='utf-8-sig')
    summary=tests.strip().splitlines()[-1]
    assert ' passed' in summary and 'failed' not in summary and 'error' not in summary
    images=[];platform=config['platform_commit']
    for role,key,label,profile,fwversion in (
            ('tester','tester','Tester','v2_tester',config['tester_firmware_version']),
            ('dut','dut-v2','DUT','v2',config['firmware_version'])):
        fw=root/'dist/firmware';manifest=read(fw/f'{key}-manifest.json');validation=read(fw/f'{key}-validation.json')
        assert (manifest['role'],manifest['version'],manifest['profile'],manifest['protocol'])==(role,fwversion,profile,3)
        assert manifest['platform_commit']==platform and manifest['build_id']==validation['build_id']
        assert all(validation[k] for k in ('descriptor_crc_verified','application_hex_matches_bin','merged_hex_matches_components','parameter_sectors_untouched'))
        for item in manifest['files']:assert sha(fw/item['name'])==item['sha256']
        stem=f'MyboxTester-{fwversion}-V2' if role=='tester' else f'MyboxDut-{fwversion}-V2'
        full=verified_full_hex(fw,stem);memory=ihex(full)
        previous_manifest=read(previous/'manifest.json')
        old_image=previous/next(x['file'] for x in previous_manifest['files'] if x['role']==role)
        assert sha(full)==sha(old_image), 'UI-only release must preserve the complete previous FULL HEX'
        boot={a:v for a,v in memory.items() if a<0x08020000}
        assert boot=={a:v for a,v in ihex(old_image).items() if a<0x08020000}
        assert min(memory)==0x08000000 and 0x08020000 in memory and len(boot)==20268 and max(memory)<0x081C0000
        images.append((full,dict(file=f'MyboxDiag-{label}-Mini-1.2-{fwversion}-FULL-with-bootloader.hex',
                       role=role,version=fwversion,profile=profile,build_id=manifest['build_id'],sha256=sha(full),
                       board_id=1479,protocol=3,bootloader_included=True,bootloader_address='0x08000000',
                       application_address='0x08020000',hardware_tested=False,boot_identical_to='0.3.16/0.3.12')))
    # Validate exactly the current compiled firmware sources, not a stale manifest.
    from build_dut import source_hash
    assert read(root/'dist/firmware/dut-v2-manifest.json')['source_sha256']==source_hash('v2')
    digest=hashlib.sha256()
    for p in sorted([*(root/'firmware/bench_tester').iterdir(),*(root/'firmware/bench_shared').iterdir()],key=lambda p:p.relative_to(root).as_posix()):
        if p.is_file():digest.update(p.name.encode()+b'\0'+p.read_bytes())
    digest.update((root/'hardware/bench_v2/hwdef.dat').read_bytes())
    assert digest.hexdigest()[:16]==images[0][1]['build_id']
    output.mkdir(parents=True)
    kit=output/f'MyboxDiag-{version}-Mini-1.2-FULL';kit.mkdir()
    shutil.copyfile(executable,kit/executable.name)
    files=[dict(file=executable.name,role='pc',version=version,sha256=sha(executable))]
    for image,entry in images:shutil.copyfile(image,kit/entry['file']);files.append(entry)
    for name in ('LICENSE','release.json'):shutil.copyfile(root/name,kit/name)
    for name in ('SEGGER_RTT_LICENSE.txt','SEGGER_RTT_SOURCE.json'):
        shutil.copyfile(root/'firmware/bench_shared'/name,kit/name)
    shutil.copytree(executable.parent/'third-party-licenses',kit/'third-party-licenses')
    shutil.copyfile(root/'docs/BENCH-FIRST-RUN.ru.md',kit/'README.ru.md')
    # Public installation artifacts contain no owner's reports/UIDs or local audit paths.
    shutil.copyfile(tests_log,kit/'software-tests.txt')
    write(kit/'windows-startup.json',startup)
    manifest=dict(schema=3,version=version,application_version=version,firmware_version=config['firmware_version'],
                  tester_firmware_version=config['tester_firmware_version'],protocol=3,git_commit=commit,
                  source_commit=commit,platform_commit=platform,target='Mini 1.2 ↔ Mini 1.2',
                  supported_dut_profiles=['v2'],hardware_tested=False,software_tests=summary,
                  can_configuration_changed=False,files=files)
    write(kit/'manifest.json',manifest)
    table='| Роль | Версия | Build ID | SHA256 |\n| --- | --- | --- | --- |\n'
    table+=''.join(f"| {f['role']} | {f['version']} | {f.get('build_id','—')} | `{f['sha256']}` |\n" for f in files)
    (kit/'VERSIONS.ru.md').write_text(table,encoding='utf-8')
    entries={p.relative_to(kit).as_posix():sha(p) for p in sorted(kit.rglob('*')) if p.is_file()}
    (kit/'SHA256SUMS.txt').write_text(''.join(f'{digest}  {name}\n' for name,digest in entries.items()),encoding='utf-8')
    entries['SHA256SUMS.txt']=sha(kit/'SHA256SUMS.txt')
    archive=output/(kit.name+'.zip')
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for name in entries:z.write(kit/name,name)
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None and len(z.namelist())==len(entries) and set(z.namelist())==entries.keys()
        assert all(hashlib.sha256(z.read(name)).hexdigest()==digest for name,digest in entries.items())
    for entry in files:shutil.copyfile(kit/entry['file'],output/entry['file'])
    base=f'https://github.com/{config["repository"]}/releases/download/v{version}/'
    def public(entry):return {**entry,'file':base+entry['file'],'profile':'MyboxH743_mini_v2','internal_profile':entry['profile'],'display_name':'Mini 1.2','size':(kit/entry['file']).stat().st_size}
    index=dict(schema=3,version=version,application_version=version,firmware_version=config['firmware_version'],
               tester_firmware_version=config['tester_firmware_version'],protocol=3,channel='bench',
               architecture=config['role'],physical_validation=False,bootloader_included=True,
               supported_dut_profiles=['v2'],profiles=[public(images[1][1])],tester=public(images[0][1]),
               windows_exe=base+executable.name,windows_sha256=app['sha256'],
               bundle=dict(file=base+archive.name,sha256=sha(archive),size=archive.stat().st_size),
               repository=config['repository'],release_url=f'https://github.com/{config["repository"]}/releases/tag/v{version}',
               sources_url=f'https://github.com/{config["repository"]}/tree/v{version}',source_commit=commit,
               platform_commit=platform,previous_release='v'+previous_manifest['version'])
    write(output/'diagnostic-index.json',index)
    write(output/'manifest.json',manifest)
    shutil.copyfile(kit/'README.ru.md',output/'README.ru.md')
    assets=[p for p in sorted(output.iterdir()) if p.is_file()]
    (output/'SHA256SUMS.txt').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in assets),encoding='utf-8')
    return dict(zip=str(archive),sha256=sha(archive),bytes=archive.stat().st_size,kit=str(kit),
                files_checked=len(entries),source_commit=commit,components=files,software_tests=summary,index=index)
