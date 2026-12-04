@echo off
setlocal
set "PROJECT_ROOT=%~dp0.."
set "RESONANCE_ROOT=%PROJECT_ROOT%\Resonance"

if not exist "%RESONANCE_ROOT%\params\speed_two_hands.json" (
    echo Missing SPEED service profile: "%RESONANCE_ROOT%\params\speed_two_hands.json"
    exit /b 1
)
if not exist "%~dp0config\pipeline_config.json" (
    echo Missing live SPEED pipeline config: "%~dp0config\pipeline_config.json"
    exit /b 1
)
if not exist "%~dp0config\pipeline_settings.ini" (
    echo Missing live SPEED settings file: "%~dp0config\pipeline_settings.ini"
    exit /b 1
)

call "%RESONANCE_ROOT%\env.bat"
if errorlevel 1 exit /b 1

echo SPEED uses Resonance acquisition and the existing Resonance signal viewers.
echo Configure processing in the SPEED Pipeline panel inside Configurator.
cd /d "%RESONANCE_ROOT%\bin"
"%RESONANCE_ROOT%\bin\SPEED.exe" --serviceConfig "%RESONANCE_ROOT%\params\speed_two_hands.json"
exit /b %ERRORLEVEL%
