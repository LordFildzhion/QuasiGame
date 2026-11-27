@echo off
pushd .
cd /d "%~dp0"
set "RESONANCE_DIR=%CD%"
set "RESONANCE_PATH=%CD%\bin;%CD%\qt\bin"

set "RESONANCE_RECORD_PATH=%CD%\data"
set "RESONANCE_PARAMS_PATH=%CD%\params"
set "RESONANCE_PROTOCOLS_PATH=%CD%\protocols"
set "RESONANCE_STIMULI_PATH=%CD%\stimuli"
set "RESONANCE_MONTAGES_PATH=%CD%\montages"
set "RESONANCE_CALIB_PATH=%CD%\calib"
if not exist "%RESONANCE_RECORD_PATH%\" mkdir "%RESONANCE_RECORD_PATH%"
if not exist "%RESONANCE_PARAMS_PATH%\" mkdir "%RESONANCE_PARAMS_PATH%"
if not exist "%RESONANCE_MONTAGES_PATH%\" mkdir "%RESONANCE_MONTAGES_PATH%"

set "QT_PLUGIN_PATH=%CD%\qt\plugins"
set "QML2_IMPORT_PATH=%CD%\bin;%CD%\qt\qml"
if exist "%CD%\python\python312.zip" (
    set "PYTHONHOME=%CD%\python"
    set "PYTHONNOUSERSITE=1"
    set "PYTHONPATH=%CD%\python\Lib\site-packages;%CD%\mulines\src"
    set "PATH=%RESONANCE_PATH%;%CD%\python;%PATH%"
) else (
    set "PATH=%RESONANCE_PATH%;%PATH%"
)
popd
