@echo off
rem launchbar: hide -- with no --builtIn this IS the Configurator, which configurator.bat already
call "%~dp0env.bat"
cd /d "%RESONANCE_DIR%\bin"
start "quickStimulus" "%RESONANCE_DIR%\bin\quickStimulus.exe" %*
