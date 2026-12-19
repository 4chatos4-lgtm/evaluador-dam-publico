@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ====================================================================
echo   GENERADOR DE SdAs DE REPASO Y AMPLIACION (DAM)
echo ====================================================================
echo.
python generador_sda.py ^
  --moodle-dir "..\evaluaciones_moodle" ^
  --mortadelo-dir "..\primero\si\EJERCICIOS_LINUX\Mortadelo_y_filemon" ^
  --salida "..\SdAs_Repaso_Ampliacion" %*

echo.
pause
