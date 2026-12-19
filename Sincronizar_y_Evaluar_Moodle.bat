@echo off
chcp 65001 >nul
cd /d "%~dp0"
python moodle_auto.py %*
echo.
if "%~1"=="" pause
