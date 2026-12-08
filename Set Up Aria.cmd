@echo off
setlocal
pushd "%~dp0backend" || goto error
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto error
)
".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 goto error
popd
pushd "%~dp0frontend" || goto error
call npm ci
if errorlevel 1 goto error
popd
call "%~dp0Start Aria.cmd"
exit /b %errorlevel%

:error
echo Aria setup failed. Check the error above and verify Python 3.11+ and Node.js 24 are installed.
pause
exit /b 1
