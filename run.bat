@echo off
title Evelyn

rem ---- Locate the venv python -------------------------------------
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo  [ERROR] .venv is missing.
    echo  Please run  setup.bat  first.
    echo.
    pause
    exit /b 1
)

rem ---- First-run: copy .env.example if no .env exists ---------------
if not exist ".env" (
    echo  No .env found - copying .env.example. You'll be asked for keys.
    copy /y ".env.example" ".env" >nul
)

rem ---- Doctor mode: health table instead of launching the pet ------
if /I "%~1"=="--doctor" goto :doctor
if /I "%~1"=="doctor" goto :doctor

echo  Starting Evelyn...
echo  (The app will ask for your API keys on first launch.)
echo.

".venv\Scripts\python.exe" src\app.py
if errorlevel 1 (
    echo.
    echo  Evelyn exited with an error.
    echo  Run  diagnose.bat  and send diagnose_out.txt to the developer.
    echo.
    pause
)
exit /b 0

:doctor
shift
".venv\Scripts\python.exe" -m src.doctor %1 %2 %3 %4 %5 %6
exit /b %errorlevel%
