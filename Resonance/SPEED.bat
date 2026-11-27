@echo off
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%params\speed_two_hands.json" (
    echo Missing SPEED service profile: "%ROOT%params\speed_two_hands.json"
    exit /b 1
)
if not exist "%ROOT%params\speed_configurator.json" (
    echo Missing SPEED settings: "%ROOT%params\speed_configurator.json"
    exit /b 1
)
call "%ROOT%env.bat"
if errorlevel 1 exit /b 1
cd /d "%ROOT%bin"
"%ROOT%bin\SPEED.exe" --serviceConfig "%ROOT%params\speed_two_hands.json"
exit /b %ERRORLEVEL%
