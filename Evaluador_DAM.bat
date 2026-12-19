@echo off
chcp 65001 >nul
cd /d "%~dp0"
where pythonw >nul 2>&1
if not errorlevel 1 (
    start "" pythonw lanzador_gui.py
) else (
    python lanzador_gui.py
)
