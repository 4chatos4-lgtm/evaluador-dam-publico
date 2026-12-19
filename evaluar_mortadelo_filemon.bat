@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ====================================================================
echo   EVALUADOR 1º DAM - Mortadelo y Filemon (Ollama: qwen2.5-coder:32b)
echo ====================================================================
echo.
echo   Entregas: ..\ejerciciosLinux-main
echo   Salida:   ..\informes_evaluacion
echo.

python evaluador.py ^
  --config config_mortadelo_filemon.json ^
  --entregas "..\ejerciciosLinux-main" ^
  --salida "..\informes_evaluacion" ^
  --omitir-existentes %*

echo.
pause
