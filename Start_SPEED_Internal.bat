@echo off
setlocal
set "SPEED_ROOT=%~dp0Resonance"
if not exist "%SPEED_ROOT%\env.bat" (
    echo Missing Resonance environment: "%SPEED_ROOT%\env.bat"
    pause
    exit /b 1
)
call "%SPEED_ROOT%\SPEED.bat"
if errorlevel 1 (
    echo SPEED exited with error code %ERRORLEVEL%.
    pause
)
