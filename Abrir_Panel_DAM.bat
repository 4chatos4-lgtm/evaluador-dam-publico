@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ====================================================================
echo   PANEL CENTRAL HTML - EVALUADOR DAM
echo ====================================================================
echo.
python panel_web.py %*

echo.
pause
