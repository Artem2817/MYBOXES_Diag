"""Reserve cache-coherent RTT memory only in the isolated diagnostic build."""
from contextlib import contextmanager
import hashlib
import re
import subprocess

_PATH='libraries/AP_HAL_ChibiOS/hwdef/common/common.ld'
_MARK=b'    /* Special section for exceptions stack.*/'
_SECTION=b'''    /* Dedicated J-Link shared memory. Kept outside stacks and allocator. */
    .bench_rtt ORIGIN(ram0) (NOLOAD) :
    {
        __bench_rtt_start__ = .;
        KEEP(*(.bench_rtt.cb))
        KEEP(*(.bench_rtt.buffers))
        __bench_rtt_used_end__ = .;
        . = __bench_rtt_start__ + 8192;
        __bench_rtt_end__ = .;
    } > ram0
    ASSERT(__bench_rtt_used_end__ <= __bench_rtt_end__, "RTT exceeds reserved MPU region")

'''
_MPU=b'''
# Dedicated RTT region. Region 4 is unused on this pinned STM32H743 configuration.
# board.c configures this before C runtime, using NON_CACHEABLE/AP_RW attributes.
define STM32_NOCACHE_MPU_REGION_2 MPU_REGION_4
define STM32_NOCACHE_MPU_REGION_2_BASE 0x30000000U
define STM32_NOCACHE_MPU_REGION_2_SIZE MPU_RASR_SIZE_8K
'''


@contextmanager
def bench_rtt_platform(checkout, hwdef):
    path=checkout/_PATH
    original=path.read_bytes()
    pinned=subprocess.check_output(['git','show','HEAD:'+_PATH],cwd=checkout)
    hw_original=hwdef.read_bytes()
    if original!=pinned or original.count(_MARK)!=1:
        raise ValueError('RTT requires the clean pinned linker in the dedicated build tree')
    if b'STM32_NOCACHE_MPU_REGION_2' in hw_original:
        raise ValueError('RTT MPU region already assigned in the diagnostic hwdef')
    patched=original.replace(_MARK,_SECTION+_MARK)
    try:
        path.write_bytes(patched)
        hwdef.write_bytes(hw_original+_MPU)
        yield hashlib.sha256(patched+b'\0'+_MPU).hexdigest()
    finally:
        path.write_bytes(original)
        hwdef.write_bytes(hw_original)


def verify_rtt_elf(elf):
    symbols={}
    output=subprocess.check_output(['arm-none-eabi-nm','-an',str(elf)],text=True)
    for line in output.splitlines():
        fields=line.split()
        if len(fields)==3 and re.fullmatch('[0-9a-fA-F]+',fields[0]):
            symbols[fields[2]]=int(fields[0],16)
    expected={'__bench_rtt_start__':0x30000000,'__bench_rtt_end__':0x30002000,
              '_SEGGER_RTT':0x30000000}
    for name,address in expected.items():
        if symbols.get(name)!=address:
            raise ValueError(f'Unexpected RTT ELF symbol {name}: {symbols.get(name)}')
    for name in ('_acUpBuffer','_acDownBuffer','__bench_rtt_used_end__'):
        if not 0x30000000<=symbols.get(name,0)<0x30002000:
            raise ValueError(f'RTT buffer outside noncache reservation: {name}')
    for name in ('__main_stack_base__','__process_stack_base__','__data_base__',
                 '__bss_base__','__heap_base__'):
        if symbols.get(name,0)<0x30002000:
            raise ValueError(f'RTT overlaps {name}')
    sections=subprocess.check_output(['arm-none-eabi-readelf','-SW',str(elf)],text=True)
    if not re.search(r'\.bench_rtt\s+NOBITS\s+30000000\s+\S+\s+002000',sections):
        raise ValueError('Missing 8 KiB NOLOAD RTT section')
    hw=(elf.parent.parent/'hwdef.h').read_text()
    for line in ('#define STM32_NOCACHE_MPU_REGION_2 MPU_REGION_4',
                 '#define STM32_NOCACHE_MPU_REGION_2_BASE 0x30000000U',
                 '#define STM32_NOCACHE_MPU_REGION_2_SIZE MPU_RASR_SIZE_8K'):
        if line not in hw:
            raise ValueError('RTT MPU definition missing from actual generated hwdef')
    return {'channel':0,'control_block':hex(symbols['_SEGGER_RTT']),
            'memory_start':'0x30000000','memory_end_exclusive':'0x30002000',
            'up_buffer_bytes':4096,'down_buffer_bytes':16,'mpu_region':4,
            'cache_policy':'normal non-cacheable, read/write', 'section':'NOLOAD',
            'symbols':{k:hex(v) for k,v in symbols.items()
                       if k in expected or k in ('_acUpBuffer','_acDownBuffer','__bench_rtt_used_end__',
                                                 '__main_stack_base__','__heap_base__')}}
