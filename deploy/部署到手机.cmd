@echo off
chcp 65001 >nul
rem Full deployment: install both APKs, harden the system, finish settings.
rem Wrap of deploy.ps1 so users can double-click.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy.ps1" %*
echo.
pause
