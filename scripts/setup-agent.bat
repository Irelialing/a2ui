@echo off
REM 切换到 agent 目录
cd /d "%~dp0\..\agent" || exit /b 1

REM 使用 uv 安装依赖并创建虚拟环境
uv sync 
