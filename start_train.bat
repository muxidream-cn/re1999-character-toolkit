@echo off
rem One-click retrain: write reports, results and model vectors to release/
rem Keep this file ASCII-only: cmd.exe parses batch files using the active code page.
setlocal
title re1999 one-click training
cd /d "%~dp0"
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo Python env not found: %PYTHON%
    echo Please create .venv with Python 3.12 first.
    set "EXITCODE=1"
    goto :done
)
"%PYTHON%" "%~dp0scripts\train_release.py" %*
set "EXITCODE=%ERRORLEVEL%"
:done
echo.
if not "%EXITCODE%"=="0" echo [exit code %EXITCODE%]
echo Press any key to close...
pause >nul
exit /b %EXITCODE%
