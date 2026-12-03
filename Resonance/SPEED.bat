@echo off
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%params\speed_two_hands.json" (
    echo Missing SPEED service profile: "%ROOT%params\speed_two_hands.json"
    exit /b 1
)
if not exist "%ROOT%..\Speed\config\speed_configurator.json" (
    echo Missing SPEED settings: "%ROOT%..\Speed\config\speed_configurator.json"
    exit /b 1
)
call "%ROOT%env.bat"
if errorlevel 1 exit /b 1
if exist "%ROOT%python\python.exe" (
    rem Keep a console visible so startup/import errors are not silently hidden.
    start "SPEED realtime control" cmd /k "cd /d ""%ROOT%"" && call env.bat && python\python.exe ..\Speed\speed_gui.py --root .."
) else (
    echo Bundled Python not found; realtime control GUI was not started.
    pause
)
cd /d "%ROOT%bin"
"%ROOT%bin\SPEED.exe" --serviceConfig "%ROOT%params\speed_two_hands.json"
exit /b %ERRORLEVEL%
