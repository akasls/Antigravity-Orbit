@echo off
chcp 65001 >nul
title Antigravity Orbit 嵌入式伴侣部署工具

set "DIR=%~dp0"
cd /d "%DIR%"

echo ========================================================
echo   Antigravity Orbit - 反重力内置设置弹窗部署工具
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未在系统 PATH 中检测到 Python 环境，无法执行部署。
    pause
    exit /b 1
)

echo   [1] 一键注入反重力设置弹窗 (无独立窗口，以后直接开反重力自动生效)
echo   [2] 还原反重力官方原版英文 (卸载补丁并停止后台服务)
echo   [0] 退出
echo.
set "CHOICE=1"
set /p "CHOICE=请选择操作 [1/2/0, 默认 1]: "

if "%CHOICE%"=="1" goto :opt_install
if "%CHOICE%"=="2" goto :opt_restore
exit /b 0

:opt_install
echo.
echo [1/2] 正在向 Antigravity 客户端注入汉化、代理、热切号与内置设置弹窗...
python "%DIR%main.py" localize install
if errorlevel 1 goto :install_fail
echo.
echo [2/2] 正在确保 Orbit 无头后台服务就绪...
python "%DIR%main.py" start
echo.
echo ========================================================
echo   [完成] 注入成功！
echo   以后无需再运行本脚本或任何独立窗口，直接打开 Antigravity，
echo   按 Ctrl+, 或点击设置即可使用全部 Orbit 功能！
echo ========================================================
pause
exit /b 0

:install_fail
echo.
echo [失败] 注入过程中发生错误，请检查上方日志。
pause
exit /b 1

:opt_restore
python "%DIR%main.py" localize restore
python "%DIR%main.py" stop
pause
exit /b 0
