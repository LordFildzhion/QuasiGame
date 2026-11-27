@echo off
rem launchbar: hide -- started from the Configurator icon strip via launchbar.txt.
call "%~dp0env.bat"
cd /d "%RESONANCE_DIR%\bin"
start "recorderService" recorderService.exe %*
