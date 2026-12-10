#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
from build_dut import ROOT, source_hash
from verify_tester import verify

parser=argparse.ArgumentParser()
parser.add_argument('--checkout',type=Path)
parser.add_argument('--profile',choices=('v1','v2','v2_vib'),default='v2')
args=parser.parse_args()
directory=ROOT/'dist/firmware'
manifest=json.loads((directory/f'dut-{args.profile}-manifest.json').read_text())
if manifest['source_sha256']!=source_hash(args.profile): raise SystemExit('DUT sources changed since build')
print(json.dumps(verify(directory,args.checkout,role='dut',profile=args.profile),indent=2))
