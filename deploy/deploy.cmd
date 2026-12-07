@echo off
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
python -m lmdeploy %*
if "%~1"=="" pause
exit /b %errorlevel%
