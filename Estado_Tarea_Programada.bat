@echo off
chcp 65001 >nul
cd /d "%~dp0"
python "%~dp0programar_tarea_windows.py" --estado
echo.
pause
