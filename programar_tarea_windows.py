#!/usr/bin/env python3
"""Gestor fiable de la Tarea Programada de Windows para Evaluador DAM.

Usa PowerShell con -EncodedCommand (UTF-16LE) para evitar cualquier corrupción
de caracteres especiales (como tildes o la 'ñ' en nombres de carpetas) o problemas de comillas,
permite inspeccionar el estado/último resultado de la tarea y probarla al instante.
"""

from __future__ import annotations

import argparse
import base64
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TASK_NAME = "EvaluadorDAM_Moodle"


def _run_ps(script: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env=env,
    )


def mostrar_estado() -> int:
    """Consulta y muestra en consola el estado de la tarea programada ``EvaluadorDAM_Moodle`` en Windows.

    Returns:
        Código de salida del comando PowerShell (0 si existe).
    """
    ps = """
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$t = Get-ScheduledTask -TaskName $env:EVAL_TASK -ErrorAction SilentlyContinue
if (-not $t) {
    Write-Output ("ESTADO: La tarea '" + $env:EVAL_TASK + "' NO existe en el Programador de tareas.")
    exit 1
}
$info = Get-ScheduledTaskInfo -TaskName $env:EVAL_TASK
Write-Output ("Tarea:          " + $t.TaskName)
Write-Output ("Estado:         " + $t.State)
if ($t.Actions.Count -gt 0) {
    Write-Output ("Ejecutable:     " + $t.Actions[0].Execute)
    Write-Output ("Argumentos:     " + $t.Actions[0].Arguments)
    Write-Output ("Carpeta trab.:  " + $t.Actions[0].WorkingDirectory)
} else {
    Write-Output "Ejecutable:     (sin acción definida)"
}
Write-Output ("WakeToRun:      " + $t.Settings.WakeToRun)
Write-Output ("StartWhenAvail: " + $t.Settings.StartWhenAvailable)
Write-Output ("Solo corriente: " + $t.Settings.DisallowStartIfOnBatteries)
if ($t.Triggers.Count -gt 0) {
    Write-Output ("Disparador:     " + $t.Triggers[0].StartBoundary)
}
Write-Output ("Última ejec.:   " + $info.LastRunTime)
Write-Output ("Último código:  0x" + ("{0:X8}" -f ($info.LastTaskResult -band 0xFFFFFFFF)) + " (" + $info.LastTaskResult + ")")
Write-Output ("Próxima ejec.:  " + $info.NextRunTime)
"""
    res = _run_ps(ps, {"EVAL_TASK": TASK_NAME})
    print(res.stdout.strip())
    if res.stderr.strip():
        print(res.stderr.strip(), file=sys.stderr)
    return res.returncode


def registrar_tarea(hora: str) -> int:
    """Crea o actualiza la tarea diaria ``EvaluadorDAM_Moodle`` en el Programador de Tareas de Windows.

    Args:
        hora: Hora diaria en formato ``HH:MM`` (00:00 a 23:59).

    Returns:
        Código de salida del registro (0 si se registró correctamente).
    """
    python_exe = sys.executable
    script_py = str(BASE_DIR / "moodle_auto.py")
    log_file = str(BASE_DIR / "moodle_auto.log")
    workdir = str(BASE_DIR)
    argumentos = f'"{script_py}" --log "{log_file}"'
    # Comprobar que la hora tiene formato HH:MM válido (00:00..23:59)
    partes = hora.strip().split(":")
    if (
        len(partes) != 2
        or not all(p.isdigit() for p in partes)
        or not (0 <= int(partes[0]) <= 23 and 0 <= int(partes[1]) <= 59)
    ):
        print(f"[ERROR] Hora inválida '{hora}'. Usa formato HH:MM entre 00:00 y 23:59 (ej. 23:00).", file=sys.stderr)
        return 1

    hora_norm = f"{int(partes[0]):02d}:{int(partes[1]):02d}"
    ps = """
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1 2>$null | Out-Null
powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1 2>$null | Out-Null
powercfg /setactive SCHEME_CURRENT 2>$null | Out-Null

$action = New-ScheduledTaskAction -Execute $env:EVAL_PY -Argument $env:EVAL_ARGS -WorkingDirectory $env:EVAL_WORKDIR
$trigger = New-ScheduledTaskTrigger -Daily -At $env:EVAL_HORA
$settings = New-ScheduledTaskSettingsSet `
    -WakeToRun `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask `
    -TaskName $env:EVAL_TASK `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description 'Descarga y evalua entregas vencidas de Moodle DAM con Ollama' `
    -Force | Out-Null
Write-Output ("[OK] Tarea '" + $env:EVAL_TASK + "' registrada correctamente a las " + $env:EVAL_HORA + ".")
Write-Output ("     Python: " + $env:EVAL_PY)
Write-Output ("     Log:    " + $env:EVAL_LOG)
"""
    res = _run_ps(
        ps,
        {
            "EVAL_TASK": TASK_NAME,
            "EVAL_PY": python_exe,
            "EVAL_ARGS": argumentos,
            "EVAL_WORKDIR": workdir,
            "EVAL_LOG": log_file,
            "EVAL_HORA": hora_norm,
        },
    )
    if res.returncode == 0:
        print(res.stdout.strip())
        print("\n--- Verificación de la tarea creada ---")
        mostrar_estado()
        return 0

    print("[ERROR] No se pudo registrar la tarea con PowerShell:", file=sys.stderr)
    print(res.stderr.strip() or res.stdout.strip(), file=sys.stderr)
    print(
        "\nConsejo: haz clic derecho en 'Programar_Evaluacion_Automatica.bat' -> "
        "'Ejecutar como administrador' (necesario para activar WakeToRun y powercfg).",
        file=sys.stderr,
    )
    return 1


def probar_ahora() -> int:
    """Dispara inmediatamente la tarea programada ``EvaluadorDAM_Moodle`` para verificación.

    Returns:
        Código de salida de ``Start-ScheduledTask``.
    """
    ps = "Start-ScheduledTask -TaskName $env:EVAL_TASK; Write-Output '[OK] Tarea lanzada ahora. Revisa moodle_auto.log en unos segundos.'"
    res = _run_ps(ps, {"EVAL_TASK": TASK_NAME})
    print(res.stdout.strip())
    if res.stderr.strip():
        print(res.stderr.strip(), file=sys.stderr)
    return res.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Programa y diagnostica EvaluadorDAM_Moodle en Windows.")
    parser.add_argument("--estado", action="store_true", help="Muestra el estado y último error de la tarea.")
    parser.add_argument("--hora", type=str, help="Registra la tarea diaria a esta hora (HH:MM).")
    parser.add_argument("--probar", action="store_true", help="Lanza la tarea programada inmediatamente.")
    args = parser.parse_args()

    if not sys.platform.startswith("win"):
        print("Este script debe ejecutarse en Windows.")
        return 1

    if args.estado:
        return mostrar_estado()
    if args.probar:
        return probar_ahora()

    hora = args.hora
    if not hora:
        print("=" * 68)
        print("  PROGRAMAR EVALUACION AUTOMATICA DE MOODLE EN WINDOWS")
        print("=" * 68)
        print("\nEstado actual de la tarea:")
        mostrar_estado()
        print()
        hora = input("Nueva hora diaria (HH:MM) [Enter para 23:00]: ").strip() or "23:00"

    rc = registrar_tarea(hora)
    if rc == 0 and not args.hora:
        resp = input("\n¿Quieres probar a lanzarla ahora mismo para verificar moodle_auto.log? (s/N): ").strip().lower()
        if resp in ("s", "si", "sí"):
            probar_ahora()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
