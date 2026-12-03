@echo off
setlocal
set "ROOT=%~dp0"
set "RES=%ROOT%Resonance"

if exist "%RES%env.bat" call "%RES%env.bat"

if exist "%RES%python\python.exe" (
    "%RES%python\python.exe" "%ROOT%Speed\pipeline_gui.py" --root "%ROOT%"
    exit /b %ERRORLEVEL%
)

python "%ROOT%Speed\pipeline_gui.py" --root "%ROOT%"
exit /b %ERRORLEVEL%
