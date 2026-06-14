@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

REM Change to the agent directory.
pushd "%~dp0..\agent" || exit /b 1

REM Run the agent with uv.
uv run python __main__.py
set EXIT_CODE=%ERRORLEVEL%
popd
exit /b %EXIT_CODE%
