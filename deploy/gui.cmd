@echo off
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found in PATH. Install Python 3.9+ first.
    pause
    exit /b 1
)
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
python -m lmdeploy.gui %*
if errorlevel 1 pause
endlocal
