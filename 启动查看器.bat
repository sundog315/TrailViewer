@echo off
rem Trailing-frame viewer: start the GUI without a console window.
cd /d "%~dp0"
if not exist "C:\ProgramData\anaconda3\pythonw.exe" (
    echo pythonw.exe not found under C:\ProgramData\anaconda3 - edit this .bat
    pause
    exit /b 1
)
start "" "C:\ProgramData\anaconda3\pythonw.exe" -X utf8 "%~dp0viewer.py"
