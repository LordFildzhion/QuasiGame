@echo off
rem launchbar: hide -- the worker needs arguments (below); playbackService.bat is the launcher an
if "%~1"=="" (
    echo.
    echo playbackSource: nothing to play.
    echo.
    echo   This is the playback WORKER. Use playbackService.bat for the operator module --
    echo   choose a file, map the streams, press Prepare then Play.
    echo.
    echo   To replay a file with no controller, give it at least --file:
    echo.
    echo     playbackSource.bat --file session.h5 --serviceName NVX136 --autoStart
    echo     playbackSource.bat --file session.h5 --serviceName NVX --stream eeg --speed 2 --loop
    echo.
    pause
    exit /b 2
)
call "%~dp0env.bat"
cd /d "%RESONANCE_DIR%\bin"
start "playbackSource" playbackSource.exe %*
