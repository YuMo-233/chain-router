@echo off
chcp 65001 >nul
title 重启路由组服务
cd /d "%~dp0"

REM 杀旧进程只认 18800 端口的监听者：不用 WMI（权限经常被拒），
REM 也不按进程名瞎杀。杀完立刻起新的，端口不空窗给客户端报错。

echo 正在停掉旧的服务...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":18800" ^| findstr "LISTENING"') do (
  REM 同一进程可能有 v4/v6 两行，重复杀的报错忽略
  taskkill /F /PID %%p
)
%SystemRoot%\System32\ping.exe 127.0.0.1 -n 3 >nul

echo 正在启动新的服务...
if not exist runtime mkdir runtime
start "" /min cmd /c "python chain_router.py > runtime\gateway_console.log 2>&1"

REM 启动快慢不一定：轮询最多 15 秒，看到监听才算成；起不来就把新进程输出打出来。
set "ok="
for /l %%i in (1,1,15) do (
  netstat -ano | findstr ":18800" | findstr "LISTENING" >nul
  if not errorlevel 1 (
    set "ok=1"
    goto :check_done
  )
  %SystemRoot%\System32\ping.exe 127.0.0.1 -n 2 >nul
)
:check_done
if not defined ok (
  echo.
  echo 启动失败：15 秒内 18800 没有监听。新进程输出如下：
  if exist runtime\gateway_console.log type runtime\gateway_console.log
  pause
  exit /b 1
)

netstat -ano | findstr ":18800" | findstr "LISTENING"
echo.
echo 已启动。这个窗口可以关掉，服务在后台跑。
echo 新进程日志：runtime\gateway_console.log
%SystemRoot%\System32\ping.exe 127.0.0.1 -n 4 >nul