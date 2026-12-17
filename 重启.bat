@echo off
rem Restart the gateway in one shot: kill every chain_router.py instance,
rem start a fresh one, then wait until /healthz proves it is the NEW process.
rem All Chinese messages are printed by python -X utf8 (router/restart.py),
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
