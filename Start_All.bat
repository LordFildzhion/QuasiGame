@echo off
setlocal
set "PROJECT_ROOT=%~dp0"
set "SPEED_ROOT=%PROJECT_ROOT%Resonance"
set "GAME_PY=%PROJECT_ROOT%Runtime\GameVenv\Scripts\python.exe"
if not exist "%PROJECT_ROOT%Runtime\setup_complete.txt" goto setup
if not exist "%GAME_PY%" goto setup
rem Validate the copied virtual environment before trusting its completion stamp.
"%GAME_PY%" -c "import pygame, numpy, scipy, h5py, matplotlib, pyxdf, pylsl" >nul 2>nul
if errorlevel 1 goto setup
goto launch
:setup
call "%PROJECT_ROOT%Install.bat"
if errorlevel 1 exit /b 1
:launch
if not exist "%SPEED_ROOT%\bin\SPEED.exe" (
  echo SPEED.exe is missing.
  exit /b 1
)
if not exist "%SPEED_ROOT%\params\speed_two_hands.json" (
  echo The two-hand SPEED profile is missing.
  exit /b 1
)
start "SPEED EMG" "%PROJECT_ROOT%Start_SPEED_Internal.bat"
start "Resonance Configurator" "%SPEED_ROOT%\configurator.bat"
set "PYTHONHOME="
set "PYTHONPATH=%PROJECT_ROOT%"
set "PYTHONNOUSERSITE="
start "QuasiGame" /D "%PROJECT_ROOT%" "%GAME_PY%" -m Integration.run_game

echo.
echo SPEED, Resonance Configurator and QuasiGame opened.
echo In Resonance, connect/start NVX136_Data and select the SPEED service.
echo Use the SPEED Pipeline panel to configure channels, stages and the two preview graphs.
echo Keep both hands relaxed during the initial 1-second detector baseline.
echo Keep each hand relaxed during detector baseline, then perform 3 strong contractions per enabled hand for game strength calibration.
echo Calibration contractions are not sent to the game; subsequent contractions are sent over UDP 127.0.0.1:8765.
