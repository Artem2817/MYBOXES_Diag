#!/usr/bin/env python3
"""Check the delivered ZIP against its component and package manifests."""
import hashlib
import json
from pathlib import Path
import zipfile
from bench_sources import pc_source_hash

ROOT=Path(__file__).resolve().parents[1]


def main():
    archive=ROOT/'dist/MyboxBench-0.3.1-tester-pc.zip'
    prefix=archive.stem+'/'
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError('ZIP checksum failure')
        records=bundle.read(prefix+'SHA256SUMS.txt').decode().splitlines()
        names = [record.split('  ',1)[1] for record in records]
        expected_entries = {prefix+name for name in names} | {prefix+'SHA256SUMS.txt'}
        if len(names) != len(set(names)) or len(bundle.namelist()) != len(expected_entries) or set(bundle.namelist()) != expected_entries:
            raise ValueError('Duplicate, unhashed or unexpected ZIP entries')
        for record in records:
            digest,name=record.split('  ',1)
            if hashlib.sha256(bundle.read(prefix+name)).hexdigest()!=digest:
                raise ValueError('Package hash mismatch: '+name)
        app=json.loads(bundle.read(prefix+'windows-package.json'))
        tester=json.loads(bundle.read(prefix+'tester-manifest.json'))
        if pc_source_hash(ROOT) != app['source_sha256']:
            raise ValueError('PC sources changed since EXE build')
        if not app['native_windows_smoke_tested'] or tester['dut_images_built'] is not False:
            raise ValueError('Incorrect build scope')
        if hashlib.sha256(bundle.read(prefix+app['file'])).hexdigest()!=app['sha256']:
            raise ValueError('EXE differs from validated executable')
        for file in tester['files']:
            if hashlib.sha256(bundle.read(prefix+file['name'])).hexdigest()!=file['sha256']:
                raise ValueError('HEX differs from validated image')
        for name in bundle.namelist():
            if name.endswith('.hex') and not name.rsplit('/',1)[-1].startswith('MyboxTester-0.3.1-V2'):
                raise ValueError('Unexpected non-tester firmware')
    # Record exact source identity for the already-built tester.
    source=hashlib.sha256()
    paths=sorted([*(ROOT/'firmware/bench_tester').iterdir(),*(ROOT/'firmware/bench_shared').iterdir()],
                 key=lambda p:p.relative_to(ROOT).as_posix())
    for file in paths:
        if file.is_file():
            source.update(file.name.encode()+b'\0'+file.read_bytes())
    source.update((ROOT/'hardware/bench_v2/hwdef.dat').read_bytes())
    if source.hexdigest()[:16]!=tester['build_id']:
        raise ValueError('Tester sources changed since ARM build')
    result={'file':archive.name,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
            'zip_checked':True,'hashed_files':len(records),'exe_smoke_tested':True,
            'tester_build_id':tester['build_id'],'tester_source_matches_build':True,
            'pc_source_matches_build':True,'pc_source_sha256':app['source_sha256'],
            'hardware_tested':False,'dut_images_built':False}
    (ROOT/'dist/bench-package-validation.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
