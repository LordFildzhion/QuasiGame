@echo off
setlocal
set "ROOT=%~dp0"
set "RES=%ROOT%Resonance"

if exist "%RES%env.bat" call "%RES%env.bat"

if exist "%RES%python\python.exe" (
    "%RES%python\python.exe" -m pip install -r "%ROOT%Speed\requirements.txt"
) else (
    python -m pip install -r "%ROOT%Speed\requirements.txt"
)

if errorlevel 1 (
    echo Dependency installation failed. Check the Python and pip output above.
    pause
    exit /b 1
)

echo EMG Pipeline Lab dependencies installed.
pause
