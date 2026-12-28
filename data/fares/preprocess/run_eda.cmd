@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not defined APC_OPEN_REPORT set "APC_OPEN_REPORT=1"
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -c "import numpy,pandas" 2>nul
if errorlevel 1 (
 echo Python 3.10+ with pandas and numpy is required. See README.md
 pause
 exit /b 1
)
if "%~1"=="" (
 "%PY%" -B -X utf8 apc_eda.py
) else (
 "%PY%" -B -X utf8 apc_eda.py --csv "%~1"
)
set "RET=%ERRORLEVEL%"
if not "%RET%"=="0" echo Check the database paths or drop apc_training_data.csv onto this file.
if not defined APC_BATCH pause
exit /b %RET%
