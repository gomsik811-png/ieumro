@echo off
setlocal
cd /d "%~dp0"
set "PY=%~dp0..\runtime\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\Desktop\APC77\runtime\python.exe"
if exist "%PY%" (
    "%PY%" -B -X utf8 route_collector.py export
) else (
    python -B -X utf8 route_collector.py export
)
set "RET=%ERRORLEVEL%"
pause
exit /b %RET%
