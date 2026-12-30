@echo off
setlocal
set "BASE=%LOCALAPPDATA%\ValorantCNLive"
set "VENVPY=%BASE%\venv\Scripts\python.exe"
if exist "%VENVPY%" goto :deps
set "PY="
for %%I in (python.exe) do if not defined PY set "PY=%%~$PATH:I"
if defined PY goto :mkvenv
set "PY="
for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%P"
if defined PY goto :mkvenv
echo [ValorantCNLive] Python not found. Please install Python 3.12 or 3.13 from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH", then run install.bat again.
pause
exit /b 1
:mkvenv
echo Creating venv at %BASE%\venv ...
"%PY%" -m venv "%BASE%\venv"
if not exist "%VENVPY%" goto :fail
:deps
echo Installing dependency mitmproxy ...
"%VENVPY%" -m pip install --disable-pip-version-check -q -i https://pypi.tuna.tsinghua.edu.cn/simple mitmproxy==12.3.2
if not errorlevel 1 goto :done
echo Retry with default PyPI index ...
"%VENVPY%" -m pip install --disable-pip-version-check -q mitmproxy==12.3.2
if errorlevel 1 goto :fail
:done
echo.
echo Done. Now double-click run.bat to start ValorantCNLive.
pause
exit /b 0
:fail
echo [ValorantCNLive] Install failed. Check network / Python version (need 3.12 or 3.13) and retry.
pause
exit /b 1
