@echo off
setlocal
set "BASE=%LOCALAPPDATA%\ValorantCNLive"
set "PYW=%BASE%\venv\Scripts\pythonw.exe"
if not exist "%PYW%" goto :noenv
start "" "%PYW%" "%~dp0ValorantCNLive.py" %*
exit /b 0
:noenv
echo [ValorantCNLive] Runtime environment not installed. Please run install.bat first.
pause
exit /b 1