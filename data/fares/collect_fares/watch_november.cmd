@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYEXEC=%~dp0runtime\python.exe"
if not exist "%PYEXEC%" (
    echo Keep the runtime folder next to watch_november.cmd.
    pause
    exit /b 1
)
:run
title APC77 Live - CargoLink
if /I "%~1"=="demo" goto demo
if /I "%~1"=="status" goto status
if /I "%~1"=="export" goto export
if /I "%~1"=="single" goto single
if /I "%~1"=="finish" goto finish
if not "%~1"=="" goto usage
"%PYEXEC%" -B -X utf8 cargolink_collector.py plan
if errorlevel 1 goto failed
"%PYEXEC%" -B -X utf8 cargolink_collector.py collect --headed --all --tabs 2 --delay 1.5 --monday
if errorlevel 1 goto failed
goto export
:demo
"%PYEXEC%" -B -X utf8 cargolink_collector.py collect --headed --all --max-routes 2 --tabs 2 --delay 1.5
if errorlevel 1 goto failed
goto export
:finish
"%PYEXEC%" -B -X utf8 cargolink_collector.py collect --headed --all --tabs 2 --delay 1.5
if errorlevel 1 goto failed
goto export
:single
"%PYEXEC%" -B -X utf8 cargolink_collector.py collect --headed --all --tabs 1 --delay 3 --monday
if errorlevel 1 goto failed
:export
"%PYEXEC%" -B -X utf8 cargolink_collector.py export --out apc_rates_202611.csv --distances apc_routes_202611.csv
if errorlevel 1 goto failed
goto done
:status
"%PYEXEC%" -B -X utf8 cargolink_collector.py status
if errorlevel 1 goto failed
goto done
:usage
echo Usage: watch_november.cmd [demo, status, export, single or finish]
exit /b 2
:failed
echo Check the message above. Run the same command again to resume.
if "%~1"=="" pause
exit /b 1
:done
if "%~1"=="" pause
exit /b 0

