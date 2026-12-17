@echo off
rem Restart the gateway in one shot by asking the resident guard (router.guard).
rem The guard owns the only gateway process and is started outside the caller's
rem process tree (Task Scheduler or WMI); this script never kills or starts a gateway itself.
rem All output comes from python -X utf8 (router/restart.py) as one JSON line,
rem so this .bat stays pure ASCII - no code page trouble, and it never waits for a keypress.
chcp 65001 >nul
title restart gateway
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo python not found in PATH. Install Python 3 first.
  exit /b 1
)

python -X utf8 -m router.restart
set "rc=%ERRORLEVEL%"
exit /b %rc%
