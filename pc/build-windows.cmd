@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-build-bench.txt
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe ..\tools\build_windows_bench.py
if errorlevel 1 exit /b 1
