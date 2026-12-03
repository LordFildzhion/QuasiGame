@echo off
setlocal
set "ROOT=%~dp0"
set "RES=%ROOT%Resonance"

if exist "%RES%env.bat" call "%RES%env.bat"

if exist "%RES%python\python.exe" (
    set "PYTHON_EXE=%RES%python\python.exe"
) else (
    set "PYTHON_EXE=python"
)

"%PYTHON_EXE%" -c "import PyQt5, matplotlib, pylsl" >nul 2>&1
if errorlevel 1 (
    echo EMG Pipeline Lab dependencies are missing.
    echo Run Install_EMG_Lab.bat first. If pylsl cannot load liblsl, install the Windows liblsl runtime.
    pause
    exit /b 1
)

"%PYTHON_EXE%" "%ROOT%Speed\pipeline_gui.py" --root "%ROOT%"
exit /b %ERRORLEVEL%
