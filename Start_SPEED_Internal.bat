@echo off
setlocal
call "%~dp0SPEED.bat" %*
if errorlevel 1 (
    echo SPEED exited with error code %ERRORLEVEL%.
    pause
)
