#!/usr/bin/env python3
"""Start the actual Windows EXE and close its ordinary window using WM_CLOSE."""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def main():
    if sys.platform!='win32': raise SystemExit('Windows required')
    parser=argparse.ArgumentParser(); parser.add_argument('--exe',type=Path,required=True); parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); executable=args.exe.resolve(); args.output.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy(); env.pop('QT_QPA_PLATFORM',None)
    startup=subprocess.STARTUPINFO(); startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW; startup.wShowWindow=0
    process=subprocess.Popen([str(executable),'--output',str(args.output/'reports')],env=env,startupinfo=startup,creationflags=subprocess.CREATE_NO_WINDOW)
    user=ctypes.windll.user32; kernel=ctypes.windll.kernel32
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]; kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    found=[]; callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    @callback_type
    def inspect(hwnd,_):
        title=ctypes.create_unicode_buffer(512); user.GetWindowTextW(hwnd,title,512)
        if not title.value.startswith('MYBOX DIAG '): return True
        pid=wintypes.DWORD(); user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        handle=kernel.OpenProcess(0x1000,False,pid.value)
        if not handle: return True
        try:
            image=ctypes.create_unicode_buffer(32768); length=wintypes.DWORD(len(image))
            if kernel.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(length)) and Path(image.value).resolve()==executable:
                found.append((hwnd,title.value))
        finally: kernel.CloseHandle(handle)
        return True
    try:
        deadline=time.monotonic()+35
        while time.monotonic()<deadline and not found:
            user.EnumWindows(inspect,0)
            if process.poll() is not None: raise RuntimeError('Application exited before creating its main window')
            time.sleep(.1)
        if not found: raise RuntimeError('Ordinary application window not found')
        hwnd,title=found[0]; user.ShowWindow(hwnd,0); user.PostMessageW(hwnd,0x0010,0,0)
        code=process.wait(timeout=15)
        if code: raise RuntimeError('Application exit code '+str(code))
        result=dict(file=executable.name,title=title,native_startup_checked=True,normal_close_checked=True,
                    hardware_connected=False,diagnostic_commands_sent=False)
        (args.output/'validation.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(result,indent=2))
    finally:
        if process.poll() is None: process.terminate(); process.wait(timeout=10)


if __name__=='__main__': main()
