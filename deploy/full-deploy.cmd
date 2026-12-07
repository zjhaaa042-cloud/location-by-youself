@echo off
chcp 65001 >nul
rem Deploy both APKs and finish all phone-side settings.
rem Pass -SkipUi to skip UI automation, -Reinstall to force reinstall.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy.ps1" %*
echo.
pause
