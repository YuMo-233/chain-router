@echo off
chcp 65001 >nul
title 重启路由组服务
cd /d "%~dp0"

REM 杀掉旧进程后必须立刻起新的，否则端口空着、客户端全部报错。
REM 所以「杀」和「起」写在同一个脚本里，一步到位。

echo 正在停掉旧的服务...
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process -Filter \"name like '%%python%%'\" | Where-Object { $_.CommandLine -like '*chain_router*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

timeout /t 2 /nobreak >nul

echo 正在启动新的服务...
start "" /min python chain_router.py

timeout /t 3 /nobreak >nul
netstat -ano | findstr ":18800" | findstr LISTENING
if errorlevel 1 (
  echo.
  echo 启动失败：18800 端口没有监听。手工跑一次 python chain_router.py 看报错。
  pause
  exit /b 1
)
echo.
echo 已启动。这个窗口可以关掉，服务在后台跑。
timeout /t 3 >nul
