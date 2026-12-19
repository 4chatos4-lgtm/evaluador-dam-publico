#!/usr/bin/env python3
"""Asistente para preparar una nueva práctica de Moodle para el Evaluador DAM.

Lee un enunciado en .pdf, .docx, .odt, .md o .txt y la plantilla base del módulo
(si, dasp, sasp, ipe, sge, di) y crea en la carpeta de la práctica:
  - enunciado_<practica>.md   (texto extraído listo para revisar/ajustar)
  - config_<practica>.json    (rúbrica preconfigurada del módulo lista para editar)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from constantes_dam import MODULOS_DAM
from moodle_io import extraer_texto_enunciado

MODULOS_DISPONIBLES: dict[str, str] = {k: desc for k, (_, desc) in MODULOS_DAM.items()}


def _slug(texto: str) -> str:
    limpio = re.sub(r"[^A-Za-z0-9]+", "_", texto.strip().lower()).strip("_")
    return limpio[:48] or "practica"


def preparar_practica(
    modulo_clave: str,
    archivo_enunciado: Path,
    carpeta_destino: Path | None = None,
    titulo: str | None = None,
) -> tuple[Path, Path]:
    """Genera ``config_practica.json`` y un lanzador ``Evaluar_Practica.bat`` para una tarea local.

    Args:
        modulo_clave: Clave corta del módulo DAM (``si``, ``dasp``, ``sasp``, ``ipe``, ``ipe2``, ``sge``, ``di``).
        archivo_enunciado: Ruta al enunciado de la práctica (PDF, DOCX, ODT, MD o TXT).
        carpeta_destino: Directorio de salida; si es ``None`` usa la carpeta del enunciado.
        titulo: Título personalizado de la práctica (opcional).

    Returns:
        Tupla ``(ruta_config_json, ruta_bat)`` creada en ``carpeta_destino``.

    Raises:
        FileNotFoundError: Si no existe la plantilla del módulo o el enunciado.
    """
    clave = modulo_clave.strip().lower()
    if clave not in MODULOS_DISPONIBLES:
        raise FileNotFoundError(
            f"Módulo '{modulo_clave}' no reconocido. Disponibles: {', '.join(MODULOS_DISPONIBLES)}"
        )
    dir_tpl = Path(__file__).resolve().parent / "plantillas_dam"
    ruta_tpl = dir_tpl / f"{clave}.json"
    if not ruta_tpl.is_file():
        raise FileNotFoundError(
            f"Falta el archivo de plantilla para el módulo '{clave}': {ruta_tpl}"
        )

    enunciado_path = archivo_enunciado.resolve()
    if not enunciado_path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo del enunciado: {enunciado_path}")

    destino = (carpeta_destino or enunciado_path.parent).resolve()
    destino.mkdir(parents=True, exist_ok=True)

    titulo_final = (titulo or enunciado_path.stem.replace("_", " ").replace("-", " ")).strip()
    slug = _slug(titulo_final)

    texto_enunciado = extraer_texto_enunciado(enunciado_path)
    ruta_md = destino / f"enunciado_{slug}.md"
    ruta_md.write_text(
        f"# {titulo_final}\n\n"
        f"**Módulo:** {MODULOS_DISPONIBLES[clave]}  \n"
        f"**Archivo original:** `{enunciado_path.name}`\n\n"
        f"{texto_enunciado}\n",
        encoding="utf-8",
    )

    cfg = json.loads(ruta_tpl.read_text(encoding="utf-8"))
    cfg["titulo_ejercicio"] = titulo_final
    cfg["archivo_enunciado"] = ruta_md.name

    ruta_cfg = destino / f"config_{slug}.json"
    ruta_cfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ruta_cfg, ruta_md


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Genera enunciado .md y config .json a partir de un PDF/DOCX/ODT/MD de práctica."
    )
    parser.add_argument(
        "--modulo",
        required=True,
        choices=sorted(MODULOS_DISPONIBLES.keys()),
        help="Clave del módulo: si, dasp, sasp, ipe, sge, di.",
    )
    parser.add_argument(
        "--enunciado",
        required=True,
        help="Ruta al enunciado (.pdf, .docx, .odt, .md o .txt).",
    )
    parser.add_argument(
        "--titulo",
        help="Título opcional de la práctica (por defecto usa el nombre del archivo).",
    )
    parser.add_argument(
        "--destino",
        help="Carpeta donde guardar el .md y el .json (por defecto la misma carpeta del enunciado).",
    )
    args = parser.parse_args()

    try:
        ruta_cfg, ruta_md = preparar_practica(
            modulo_clave=args.modulo,
            archivo_enunciado=Path(args.enunciado),
            carpeta_destino=Path(args.destino) if args.destino else None,
            titulo=args.titulo,
        )
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    print("Práctica preparada correctamente:")
    print(f"  - Enunciado extraído: {ruta_md}")
    print(f"  - Configuración JSON: {ruta_cfg}")
    print("\nPara evaluar un ZIP o carpeta de Moodle con esta práctica:")
    print(
        f'  python "{Path(__file__).resolve().parent / "evaluador.py"}" '
        f'--config "{ruta_cfg}" --entregas "<entregas_moodle.zip>" '
        f'--salida "{ruta_cfg.parent / "informes_evaluacion"}" --paquete-moodle'
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
