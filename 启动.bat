@echo off
chcp 65001 >nul
title 路由组服务
cd /d "%~dp0"

REM 先确认 python 真的是 Python 3。Windows 自带的 WindowsApps\python.exe 是个
REM 存根，运行它会弹微软商店，不是我们要的东西，所以拿版本号验一下。
python -c "import sys; sys.exit(0 if sys.version_info[0]==3 else 1)" >nul 2>nul
if not errorlevel 1 goto runpy

py -3 -c "import sys; sys.exit(0 if sys.version_info[0]==3 else 1)" >nul 2>nul
if not errorlevel 1 goto runpy3

echo.
echo 没有找到可用的 Python 3。
echo 去 python.org 下载安装，安装时记得勾选 "Add Python to PATH"。
echo.
pause
exit /b 1

:runpy
python chain_router.py
goto done

:runpy3
py -3 chain_router.py
goto done

:done
echo.
echo 服务已停止。按任意键关闭窗口。
pause
