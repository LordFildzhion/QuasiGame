@echo off
setlocal
set "ROOT=%~dp0"

if not exist "%ROOT%params\speed_two_hands.json" (
    echo Missing SPEED service profile: "%ROOT%params\speed_two_hands.json"
    exit /b 1
)
if not exist "%ROOT%..\Speed\config\pipeline_config.json" (
    echo Missing live SPEED pipeline config: "%ROOT%..\Speed\config\pipeline_config.json"
    exit /b 1
)
if not exist "%ROOT%..\Speed\config\pipeline_settings.ini" (
    echo Missing live SPEED settings file: "%ROOT%..\Speed\config\pipeline_settings.ini"
    exit /b 1
)

call "%ROOT%env.bat"
if errorlevel 1 exit /b 1

echo SPEED uses Resonance acquisition and the existing Resonance signal viewers.
echo Configure processing in the SPEED Pipeline panel inside Configurator.
cd /d "%ROOT%bin"
"%ROOT%bin\SPEED.exe" --serviceConfig "%ROOT%params\speed_two_hands.json"
exit /b %ERRORLEVEL%
