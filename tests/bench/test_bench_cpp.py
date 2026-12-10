from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'pc'))
from mybox_bench.protocol import HEADER, MAGIC, Parser, encode


def test_native_wire_and_strict_commands(tmp_path):
    root = Path(__file__).resolve().parents[2]
    source = tmp_path/'wire.cpp'
    binary = tmp_path/('wire.exe' if sys.platform == 'win32' else 'wire')
    source.write_text(r'''
#include "wire.h"
#include "fields.h"
#include <stdio.h>
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
int main() {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    bench::Command c;
    if (!c.parse("{\"id\":7,\"op\":\"run\",\"test\":\"pwm.1\",\"profile\":\"v2\"}")) { return 1; }
    const char *bad[] = {"{\"id\":1,\"op\":\"run\",\"id\":2}",
                        "{\"id\":0,\"op\":\"stop\"}", "{\"id\":1,\"op\":\"stop\",\"extra\":4}",
                        "{\"id\":4294967296,\"op\":\"stop\"}", "{\"id\":1,\"op\":\"stop\",}",
                        "{\"id\":01,\"op\":\"stop\"}"};
    for (auto text : bad) { bench::Command v; if (v.parse(text)) { return 2; } }
    bench::Fields f;
    if (f.parse("{\"id\":1,\"id\":2}")) { return 3; }
    if (!f.parse("{\"id\":4,\"a\":[{\"x\":2}],\"ok\":true}") || f.number("id")!=4 || !f.truth("ok")) { return 4; }
    uint32_t number=99;
    if (f.uint32("missing",number) || !f.parse("{\"crc\":0}") || !f.uint32("crc",number) || number!=0) return 7;
    if (!f.parse("{\"crc\":00}") || f.uint32("crc",number)) return 8;
    for(unsigned c=1;c<=13;c++) for(uint32_t n=0;n<100000;n+=17) {
        const int delta=abs(int(bench::pwm_width(n,c))-int(bench::pwm_width(bench::pwm_second_nonce(n),c)));
        if(delta!=352 && delta!=648) return 9;
    }
    bench::Parser p;
    int ch; unsigned received = 0;
    while ((ch = getchar()) != EOF) {
        if (p.feed(ch, 1)) {
            bench::Command cmd;
            if (!cmd.parse(p.payload()) || cmd.id != 19) { return 5; }
            do { received++; } while (p.consume());
        }
    }
    if (received != 3) { return 6; }
    uint8_t data[bench::MAX_PAYLOAD+20];
    const size_t n = bench::encode(data, 2, 0xffffffffU, 1234, "{\"id\":19,\"ok\":true}");
    fwrite(data, 1, n, stdout);
}
''', encoding='utf-8')
    subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(root/'firmware/bench_shared'), str(source), '-o', str(binary)], check=True)
    packet = encode({'id': 19, 'op': 'info'}, sequence=4)
    corrupted = bytearray(packet)
    corrupted[-1] ^= 1
    # A corrupt outer length can leave two valid frames buffered after resynchronization.
    inner = packet + packet
    damaged_outer = HEADER.pack(MAGIC, 3, 1, len(inner), 0, 0) + inner + b'\0'*4
    output = subprocess.check_output([str(binary)], input=b'noise'+corrupted+packet+damaged_outer)
    parsed = Parser().feed(output)
    assert len(parsed) == 1 and parsed[0].body == {'id': 19, 'ok': True}
    assert parsed[0].sequence == 0xffffffff and parsed[0].uptime_ms == 1234
