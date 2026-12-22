"""Fingerprint the exact PC sources and embedded configuration used for packaging."""
import hashlib
from pathlib import Path


def pc_source_hash(root: Path):
    paths = [root/'pc/run.py', *(root/'pc/mybox_bench').rglob('*.py'),
             *(root/'pc/mybox_bench/board_assets').glob('*.png'),
             *(root/'config/bench').rglob('*.json')]
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode() + b'\0' + path.read_bytes())
    return digest.hexdigest()
