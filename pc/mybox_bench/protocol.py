"""MBX3 framing for the PC, tester, and future DUT agent."""
from dataclasses import dataclass
import json
import math
import struct
import time
import zlib

MAGIC = b'MBX3'
VERSION = 3
MAX_PAYLOAD = 2048
HEADER = struct.Struct('<4sBBHII')


@dataclass(frozen=True)
class Frame:
    kind: int
    sequence: int
    uptime_ms: int
    body: dict


def encode(body, kind=1, sequence=0, uptime_ms=0):
    if kind not in (1, 2, 3, 4) or not isinstance(body, dict):
        raise ValueError('Invalid frame')
    data = json.dumps(body, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(data) > MAX_PAYLOAD:
        raise ValueError('Payload too long')
    packet = HEADER.pack(MAGIC, VERSION, kind, len(data), sequence & 0xffffffff, uptime_ms & 0xffffffff) + data
    return packet + struct.pack('<I', zlib.crc32(packet))


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate key')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('Nonfinite number: ' + value)


def _finite(value, depth=0):
    if depth > 24:
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_finite(v, depth + 1) for v in value.values())
    if isinstance(value, list):
        return all(_finite(v, depth + 1) for v in value)
    return True


class Parser:
    def __init__(self):
        self.buffer = bytearray()
        self.last_input = None
        self.errors = 0
        self.missing = 0
        self.last_sequence = None

    def feed(self, data, now=None):
        now = time.monotonic() if now is None else now
        if self.buffer and self.last_input is not None and now - self.last_input > .250:
            self.buffer.clear()
            self.errors += 1
        frames = []
        # Consume bounded chunks: arbitrary caller input cannot inflate the buffer.
        for start in range(0, len(data), 512):
            self.last_input = now
            self.buffer.extend(data[start:start + 512])
            frames.extend(self._drain())
        return frames

    def _drain(self):
        frames = []
        while True:
            start = self.buffer.find(MAGIC)
            if start < 0:
                del self.buffer[:-3]
                break
            if start:
                del self.buffer[:start]
            if len(self.buffer) < HEADER.size:
                break
            _, version, kind, length, sequence, stamp = HEADER.unpack_from(self.buffer)
            if version != VERSION or kind not in (1, 2, 3, 4) or length > MAX_PAYLOAD:
                del self.buffer[0]
                self.errors += 1
                continue
            size = HEADER.size + length + 4
            if len(self.buffer) < size:
                break
            packet = bytes(self.buffer[:size])
            if zlib.crc32(packet[:-4]) != struct.unpack_from('<I', packet, size - 4)[0]:
                del self.buffer[0]
                self.errors += 1
                continue
            del self.buffer[:size]
            try:
                body = json.loads(packet[HEADER.size:-4].decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_constant)
                if not isinstance(body, dict) or not _finite(body):
                    raise ValueError('Object required')
            except (ValueError, UnicodeError, RecursionError):
                self.errors += 1
                continue
            if self.last_sequence is not None:
                delta = (sequence - self.last_sequence) & 0xffffffff
                if 1 < delta < 0x80000000:
                    self.missing += delta - 1
            self.last_sequence = sequence
            frames.append(Frame(kind, sequence, stamp, body))
        return frames
