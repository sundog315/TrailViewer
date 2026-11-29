@echo off
rem Rebuild the standalone program into dist\ (needs the Anaconda Python once, to create the build environment).
cd /d "%~dp0"
"C:\ProgramData\anaconda3\python.exe" -X utf8 build_exe.py
echo.
pause
