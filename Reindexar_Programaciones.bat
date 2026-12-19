@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "RUTA_PROG=%~1"
if "%RUTA_PROG%"=="" (
    set /p "RUTA_PROG=Introduce la ruta a la carpeta PROGRAMACIONES 2026-2027: "
)
if "%RUTA_PROG%"=="" (
    echo [ERROR] No se indico ninguna carpeta.
    pause
    exit /b 1
)
python programaciones.py --carpeta "%RUTA_PROG%"
echo.
pause
