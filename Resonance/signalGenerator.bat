@echo off
call "%~dp0env.bat"
cd /d "%RESONANCE_DIR%\bin"
start "signalGenerator" SignalGenerator.exe --serviceName signalGenerator --streamName generated %*
