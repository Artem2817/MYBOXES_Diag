import time
import secrets
import serial
from serial.tools import list_ports

from .protocol import Parser, encode


def ports():
    return [(p.device, p.description) for p in list_ports.comports()]


class Transport:
    def __init__(self):
        self.port = None
        self.parser = Parser()
        self.sequence = 0
        self.request = secrets.randbelow(0xfffffffe) + 1
        self.session_nonce = secrets.randbelow(0xffffffff) + 1
        self.last_rx = 0

    def open(self, device):
        self.close()
        self.port = serial.Serial(device, 115200, timeout=0, write_timeout=.15)
        try:
            self.port.reset_input_buffer()
        except (OSError, serial.SerialException):
            self.close()
            raise
        self.parser = Parser()
        self.last_rx = time.monotonic()

    def close(self):
        port, self.port = self.port, None
        if port:
            try:
                port.close()
            except (OSError, serial.SerialException):
                pass

    def send(self, op, **fields):
        if not self.port:
            raise ConnectionError('Тестер не подключён')
        self.request = (self.request + 1) & 0xffffffff or 1
        body = {'id': self.request, 'op': op, **fields}
        if op in ('info', 'run'):
            body['nonce'] = self.session_nonce
        self.sequence = (self.sequence + 1) & 0xffffffff
        data = encode(body, sequence=self.sequence)
        if self.port.write(data) != len(data):
            raise ConnectionError('Команда передана не полностью')
        return self.request

    def poll(self):
        if not self.port:
            return []
        data = self.port.read(min(self.port.in_waiting, 16384))
        frames = self.parser.feed(data)
        if frames:
            self.last_rx = time.monotonic()
        return frames
