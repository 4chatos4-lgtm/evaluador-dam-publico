#!/usr/bin/env python3
"""Utilidad de retención y limpieza segura de datos de alumnado (LOPDGDD/RGPD).

Localiza carpetas y archivos con datos de alumnado (``evaluaciones_moodle/``,
``informes_evaluacion/``, ``cuaderno_LOMLOE_*.csv``) cuya antigüedad sea igual o
superior a ``--dias`` (por defecto 365). Funciona en modo simulación
(``--dry-run``) por defecto y únicamente borra con ``--confirmar`` explícito.
Nunca elimina código fuente ni ``config_moodle.json``.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _ultima_modificacion_ruta(ruta: Path) -> float:
    """Devuelve el timestamp mtime más reciente de un archivo o árbol de directorio.

    Args:
        ruta: Archivo o directorio a inspeccionar.

    Returns:
        Marca de tiempo Unix de la modificación más reciente.
    """
    try:
        mas_reciente = ruta.stat().st_mtime
    except OSError:
        return 0.0
    if ruta.is_dir():
        for hijo in ruta.rglob("*"):
            try:
                mt = hijo.stat().st_mtime
            except OSError:
                continue
            if mt > mas_reciente:
                mas_reciente = mt
    return mas_reciente


def localizar_datos_antiguos(
    raiz: Path,
    dias: int = 365,
    ahora_ts: float | None = None,
) -> list[Path]:
    """Localiza datos de alumnado con antigüedad igual o superior a ``dias``.

    Busca subdirectorios ``informes_evaluacion/``, archivos
    ``cuaderno_LOMLOE_*.csv`` y subcarpetas de tareas dentro de
    ``evaluaciones_moodle/`` sin incluir jamás código fuente ni
    ``config_moodle.json``.

    Args:
        raiz: Directorio base donde buscar (ej. carpeta padre o proyecto).
        dias: Antigüedad mínima en días para considerar una ruta expirada.
        ahora_ts: Marca de tiempo de referencia opcional (útil en tests).

    Returns:
        Lista ordenada de rutas candidatas a eliminación.
    """
    if not raiz.is_dir():
        return []
    ahora = time.time() if ahora_ts is None else ahora_ts
    umbral_seg = max(0, int(dias)) * 86400.0
    candidatos: set[Path] = set()

    def _evaluar(ruta: Path) -> None:
        if ruta.is_symlink():
            return
        if ruta.name == "config_moodle.json" or ruta.suffix.lower() == ".py":
            return
        mt = _ultima_modificacion_ruta(ruta)
        if mt > 0.0 and (ahora - mt) >= umbral_seg:
            candidatos.add(ruta)

    # 1) Carpetas evaluaciones_moodle/<MODULO>/<TAREA> y cuadernos
    moodle_dir = raiz if raiz.name == "evaluaciones_moodle" else raiz / "evaluaciones_moodle"
    if moodle_dir.is_dir():
        for mod_dir in sorted(p for p in moodle_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
            for cuad in mod_dir.glob("cuaderno_LOMLOE_*.csv"):
                if cuad.is_file():
                    _evaluar(cuad)
            for tarea_dir in sorted(p for p in mod_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                _evaluar(tarea_dir)

    # 2) Otras carpetas informes_evaluacion/ y cuaderno_LOMLOE_*.csv bajo raiz
    for inf_dir in sorted(raiz.rglob("informes_evaluacion")):
        if not inf_dir.is_dir():
            continue
        if any(parent in candidatos for parent in inf_dir.parents):
            continue
        _evaluar(inf_dir)

    for cuad in sorted(raiz.rglob("cuaderno_LOMLOE_*.csv")):
        if not cuad.is_file():
            continue
        if any(parent in candidatos for parent in cuad.parents):
            continue
        _evaluar(cuad)

    # Filtrar elementos ya incluidos dentro de un directorio candidato padre
    ordenados = sorted(candidatos, key=lambda p: (len(p.parts), str(p).lower()))
    finales: list[Path] = []
    for ruta in ordenados:
        if any(prev in ruta.parents for prev in finales):
            continue
        finales.append(ruta)
    return finales


def limpiar_datos_antiguos(
    raiz: Path,
    dias: int = 365,
    confirmar: bool = False,
    ahora_ts: float | None = None,
) -> tuple[list[Path], list[Path]]:
    """Simula o ejecuta el borrado de datos de alumnado expirados.

    Args:
        raiz: Directorio base a inspeccionar.
        dias: Antigüedad mínima en días (por defecto 365).
        confirmar: Si es ``True``, elimina físicamente las rutas detectadas;
            si es ``False``, opera en modo ``--dry-run``.
        ahora_ts: Timestamp de referencia opcional.

    Returns:
        Tupla ``(candidatos, eliminados)``.
    """
    candidatos = localizar_datos_antiguos(raiz, dias=dias, ahora_ts=ahora_ts)
    eliminados: list[Path] = []
    if not confirmar:
        return candidatos, eliminados

    for ruta in candidatos:
        try:
            if ruta.is_dir():
                shutil.rmtree(ruta)
            elif ruta.is_file():
                ruta.unlink()
            eliminados.append(ruta)
        except OSError as exc:
            print(f"[ERROR] No se pudo eliminar '{ruta}': {exc}", file=sys.stderr)
    return candidatos, eliminados


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI para la limpieza de datos de alumnado antiguos.

    Args:
        argv: Lista opcional de argumentos CLI.

    Returns:
        ``0`` si finaliza correctamente, ``1`` si el directorio base no existe.
    """
    parser = argparse.ArgumentParser(
        description="Localiza y elimina datos de alumnado antiguos conforme a retención LOPDGDD."
    )
    parser.add_argument(
        "--raiz",
        type=str,
        default=str(BASE_DIR.parent),
        help="Directorio raíz donde buscar evaluaciones_moodle/ e informes_evaluacion/.",
    )
    parser.add_argument(
        "--dias",
        type=int,
        default=365,
        help="Antigüedad mínima en días para proponer limpieza (por defecto: 365).",
    )
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula la limpieza sin borrar ningún archivo (modo por defecto).",
    )
    modo.add_argument(
        "--confirmar",
        action="store_true",
        help="Ejecuta el borrado definitivo de los elementos expirados.",
    )
    args = parser.parse_args(argv)

    raiz = Path(args.raiz).resolve()
    if not raiz.is_dir():
        print(f"[ERROR] El directorio no existe: {raiz}", file=sys.stderr)
        return 1

    candidatos, eliminados = limpiar_datos_antiguos(
        raiz=raiz,
        dias=args.dias,
        confirmar=bool(args.confirmar),
    )
    if not candidatos:
        print(f"[OK] No se encontraron datos de alumnado con antigüedad >= {args.dias} día(s) en {raiz}.")
        return 0

    if not args.confirmar:
        print(f"[DRY-RUN] {len(candidatos)} elemento(s) con antigüedad >= {args.dias} día(s):")
        for ruta in candidatos:
            print(f"  - {ruta}")
        print("\nEjecuta con --confirmar para eliminar definitivamente estas rutas.")
        return 0

    print(f"[OK] Eliminados {len(eliminados)} de {len(candidatos)} elemento(s) expirados.")
    for ruta in eliminados:
        print(f"  - [BORRADO] {ruta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
