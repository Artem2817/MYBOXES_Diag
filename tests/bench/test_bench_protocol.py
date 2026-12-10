import json
from pathlib import Path
import random
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'pc'))
from mybox_bench.protocol import HEADER, MAGIC, Parser, encode


def raw_json(data):
    payload = data.encode()
    body = HEADER.pack(MAGIC, 3, 3, len(payload), 1, 0) + payload
    return body + struct.pack('<I', zlib.crc32(body))


def test_noise_crc_fragmentation_and_sequence_wrap():
    a = encode({'id': 1, 'op': 'ping'}, sequence=0xffffffff)
    bad = bytearray(a)
    bad[-1] ^= 0x80
    stream = b'boot\r\n' + bad + a + encode({'id': 2}, sequence=1)
    parser = Parser()
    frames = []
    for byte in stream:
        frames += parser.feed(bytes([byte]), now=0)
    assert [x.body['id'] for x in frames] == [1, 2]
    assert parser.errors == 1 and parser.missing == 1


def test_parser_memory_is_bounded_and_truncated_frame_expires():
    parser = Parser()
    parser.feed(b'x' * 500000)
    assert len(parser.buffer) <= 3
    parser.feed(encode({'id': 1})[:18], now=0)
    assert parser.feed(encode({'id': 2}), now=.251)[0].body['id'] == 2


def test_duplicate_nonfinite_and_nonobject_payloads_rejected():
    parser = Parser()
    for text in ['{"id":1,"id":2}', '{"x":NaN}', '{"x":1e999}', '[1,2]']:
        assert not parser.feed(raw_json(text))
    assert parser.errors == 4


def test_many_random_chunk_boundaries():
    payload = b''.join(encode({'id': n}, sequence=n) for n in range(50))
    parser = Parser()
    randomizer = random.Random(7)
    frames = []
    while payload:
        n = randomizer.randrange(1, 93)
        frames += parser.feed(payload[:n])
        payload = payload[n:]
    assert [f.body['id'] for f in frames] == list(range(50))
