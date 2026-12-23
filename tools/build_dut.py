#!/usr/bin/env python3
"""Build a board-specific diagnostic DUT agent. Never flashes a board."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from intelhex import merge
from bench_can_platform import bench_can_platform
from bench_rtt_platform import bench_rtt_platform, verify_rtt_elf

ROOT=Path(__file__).resolve().parents[1]
PINNED='d730fc57ba2bdba6a80551867e638af3bf05425e'
BOARD='MBX_V2_Dut'
VERSION='0.3.13'
PROFILES={'v1':('MBX_V1_Dut','V1',1478,'MyboxH743_mini'),
          'v2':('MBX_V2_Dut','V2',1479,'MyboxH743_mini_v2'),
          'v2_vib':('MBX_V2Vib_Dut','V2-Vib',1480,'MyboxH743_mini_v2_vib')}


def source_hash(profile='v2'):
    digest=hashlib.sha256()
    paths=sorted([*(ROOT/'firmware/bench_dut').rglob('*'),*(ROOT/'firmware/bench_shared').glob('*')],key=lambda p:p.relative_to(ROOT).as_posix())
    for source in paths:
        if source.is_file(): digest.update(source.relative_to(ROOT).as_posix().encode()+b'\0'+source.read_bytes())
    digest.update((ROOT/f'hardware/bench_dut_{profile}/hwdef.dat').read_bytes())
    return digest.hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--checkout',type=Path,required=True)
    parser.add_argument('--jobs',type=int,default=6)
    parser.add_argument('--profile',choices=PROFILES,default='v2')
    args=parser.parse_args()
    checkout=args.checkout.resolve()
    board,label,board_id,boot_board=PROFILES[args.profile]
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=checkout,text=True).strip()
    if head!=PINNED: raise SystemExit('Platform commit differs from the pinned source')
    vendors={}
    for name in ('tdk','tdk70'):
        vendor=ROOT/'firmware/bench_dut/vendor'/name
        provenance=json.loads((vendor/'SOURCE.json').read_text())
        vendors[name]=provenance['commit']
        for item in provenance['files']:
            if hashlib.sha256((vendor/item['path']).read_bytes()).hexdigest()!=item['sha256']:
                raise SystemExit('Vendor source hash mismatch: '+name+'/'+item['path'])
    frozen_source_hash=source_hash(args.profile)
    dest=checkout/'libraries/AP_HAL/examples/MyboxBenchDut'
    dest.mkdir(parents=True,exist_ok=True)
    shutil.copytree(ROOT/'firmware/bench_dut',dest,dirs_exist_ok=True)
    for source in (ROOT/'firmware/bench_shared').iterdir():
        if source.is_file(): shutil.copy2(source,dest/source.name)
    if source_hash(args.profile)!=frozen_source_hash: raise SystemExit('DUT sources changed while copying')
    build_id=frozen_source_hash[:16]
    (dest/'build_id.h').write_text('#pragma once\n#define MYBOX_DUT_BUILD_ID "'+build_id+'"\n')
    hw=checkout/'libraries/AP_HAL_ChibiOS/hwdef'/board
    hw.mkdir(parents=True,exist_ok=True)
    shutil.copy2(ROOT/f'hardware/bench_dut_{args.profile}/hwdef.dat',hw/'hwdef.dat')
    env=os.environ.copy(); env['PYTHONHASHSEED']='0'; env['SOURCE_DATE_EPOCH']='1796763600'
    compat=checkout/'bench-python-compat'; compat.mkdir(exist_ok=True)
    (compat/'sitecustomize.py').write_text("import builtins\noriginal=builtins.open\ndef compatible(file,mode='r',*args,**kwargs):\n return original(file,mode.replace('U',''),*args,**kwargs)\nbuiltins.open=compatible\n")
    env['PYTHONPATH']=str(compat)+os.pathsep+env.get('PYTHONPATH','')
    output=ROOT/'dist/firmware'; output.mkdir(parents=True,exist_ok=True)
    with bench_can_platform(checkout, classic_hse=args.profile=='v2') as can_trace_hash, bench_rtt_platform(checkout, hw/'hwdef.dat') as rtt_layout_hash, (output/f'dut-{args.profile}-build.log').open('w') as log:
        for command in [[sys.executable,'waf','configure','--board',board,'--disable-scripting','--consistent-build'],
                        [sys.executable,'waf','--targets','examples/MyboxBenchDut','-j',str(args.jobs)]]:
            print(' '.join(command),flush=True)
            subprocess.run(command,cwd=checkout,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    elf=checkout/'build'/board/'examples/MyboxBenchDut'; stem=f'MyboxDut-{VERSION}-{label}'
    if source_hash(args.profile)!=frozen_source_hash: raise SystemExit('DUT sources changed during build; rebuild required')
    objcopy=shutil.which('arm-none-eabi-objcopy')
    if not objcopy: raise SystemExit('ARM objcopy is required')
    for suffix,fmt in [('hex','ihex'),('bin','binary')]:
        subprocess.run([objcopy,'--gap-fill','0xFF','-O',fmt,str(elf),str(output/(stem+'.'+suffix))],check=True)
    native=checkout/'build'/board/'bin/MyboxBenchDut.bin'
    if native.read_bytes()!=(output/(stem+'.bin')).read_bytes(): raise SystemExit('ELF and platform BIN differ')
    shutil.copy2(elf,output/(stem+'.elf'))
    boot=checkout/'Tools/bootloaders'/(boot_board+'_bl.bin')
    subprocess.run([objcopy,'-I','binary','-O','ihex','--change-addresses','0x08000000',str(boot),str(output/(stem+'-bootloader.hex'))],check=True)
    merge(output/(stem+'-bootloader.hex'),output/(stem+'.hex'),output/(stem+'-with-bootloader.hex'))
    manifest={'version':VERSION,'role':'dut','profile':args.profile,'stem':stem,'protocol':3,'platform_commit':head,'build_id':build_id,
              'source_sha256':frozen_source_hash,'board_id':board_id,'hardware_tested':False,'dut_images_built':True,
              'compatible_tester_protocol':3,'compatible_tester_version':'0.3.13','attempt_sync':True,
              'can_trace_driver_sha256':can_trace_hash, 'rtt_layout_sha256':rtt_layout_hash, 'rtt':verify_rtt_elf(elf),
              'application_address':'0x08020000','vendor_commits':vendors,
              'files':[{'name':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
                       for p in [output/(stem+s) for s in ('-bootloader.hex','-with-bootloader.hex','.bin','.elf','.hex')]]}
    (output/f'dut-{args.profile}-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__': main()
