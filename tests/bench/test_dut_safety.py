from pathlib import Path
import subprocess
import sys


def test_actual_dut_guard_limits_and_clock_wrap(tmp_path):
    root=Path(__file__).resolve().parents[2]
    source=tmp_path/'guard.cpp'
    source.write_text(r'''
#include "safety.h"
int main() {
 if(dut::guard_reason(1000,900,2000,true,950,25)!=0) return 1;
 if(dut::guard_reason(1651,900,2000,true,1600,25)!=1005) return 2;
 if(dut::guard_reason(1000,900,2000,true,749,25)!=3105) return 3;
 if(dut::guard_reason(1000,900,2000,true,950,50)!=3103) return 4;
 if(dut::guard_reason(1000,900,2000,true,950,NAN)!=3105) return 5;
 if(dut::guard_reason(1000,900,2000,true,950,-1)!=3105) return 6;
 if(dut::guard_reason(2000,1950,2000,false,0,0)!=9002) return 7;
 if(dut::guard_reason(20,0xfffffff0U,200,true,0xfffffff5U,25)!=0) return 8;
 if(dut::guard_reason(751,0xffffffffU,2000,false,0,0)!=1005) return 9;
 if(dut::guard_reason(1000,900,2000,false,0,NAN)!=0) return 10;
 if(!dut::start_temperature_valid(60,true) || dut::start_temperature_valid(60.01f,true)) return 11;
 if(dut::start_temperature_valid(NAN,true) || dut::start_temperature_valid(-0.1f,true)) return 12;
 if(!dut::start_temperature_valid(42,false) || dut::start_temperature_valid(42.01f,false)) return 13;
 if(dut::guard_reason(1000,900,2000,true,950,64.99f,dut::cutoff(true))!=0) return 14;
 if(dut::guard_reason(1000,900,2000,true,950,65,dut::cutoff(true))!=3103) return 15;
 if(dut::guard_reason(1000,900,2000,true,950,50,dut::cutoff(false))!=3103) return 16;
 if(dut::duty_limit(true)!=1.0f || dut::duty_limit(false)!=0.65f) return 17;
}
''')
    binary=tmp_path/('guard.exe' if sys.platform=='win32' else 'guard')
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(root/'firmware/bench_dut'),str(source),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
