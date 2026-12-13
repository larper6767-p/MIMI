@echo off
title Evelyn Diagnostics

echo.
echo  ==============================================
echo   Evelyn Diagnostics
echo  ==============================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo  [ERROR] .venv is missing. Run setup.bat first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" tools\debug\diagnose_live2d.py
if errorlevel 1 (
    echo.
    echo  Diagnostic script failed to run.
    pause
    exit /b 1
)

echo.
echo  Done. The results were saved to:
echo      diagnose_out.txt
echo.
echo  Please send that file to the developer.
echo.
pause
