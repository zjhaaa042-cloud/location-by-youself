@echo off
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
python -m unittest discover -s tests -t . -v
set "CODE=%errorlevel%"
echo.
if "%CODE%"=="0" (echo ALL TESTS PASSED) else (echo TESTS FAILED - exit code %CODE%)
pause
exit /b %CODE%
