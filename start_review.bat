@echo off
rem Single console window: PowerShell and the API run in the foreground, in this window.
rem No nested start/cmd --in-window; extra windows are gone. Closing this window stops the service.
setlocal
chcp 65001 >nul
title re1999 review service
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_review.ps1" %*
set "EXITCODE=%ERRORLEVEL%"
echo.
if not "%EXITCODE%"=="0" echo [exit code %EXITCODE%]
echo Service stopped. Press any key to close...
pause >nul
exit /b %EXITCODE%
