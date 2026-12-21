"""Constantes, catálogo de módulos DAM y utilidades compartidas de E/S segura."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MODULOS_DAM: dict[str, tuple[str, str]] = {
    "si": ("SI", "Sistemas Informáticos (1º DAM)"),
    "dasp": ("DASP", "Digitalización Aplicada a los Sectores Productivos (DASP)"),
    "sasp": ("SASP", "Sostenibilidad Aplicada al Sistema Productivo (SASP)"),
    "ipe": ("IPE", "Itinerario Personal para la Empleabilidad I (IPE I - 1º DAM)"),
    "ipe2": ("IPE2", "Itinerario Personal para la Empleabilidad II (IPE II - 2º DAM)"),
    "sge": ("SGE", "Sistemas de Gestión Empresarial (2º DAM)"),
    "di": ("DI", "Desarrollo de Interfaces (2º DAM)"),
}

_RE_MOODLE_ID_CARPETA = re.compile(r"_(\d+)_assignsubmission_", re.IGNORECASE)
_PREFIJOS_FORMULA_CSV = ("=", "+", "-", "@", "\t", "\r")

# Valores por defecto centralizados para Ollama (entorno híbrido RTX 3060 12 GB + 32 GB RAM DDR3-1600)
DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:32b"
DEFAULT_OLLAMA_NUM_CTX = 8192
DEFAULT_OLLAMA_KEEP_ALIVE = "15m"
DEFAULT_OLLAMA_TIMEOUT = 600
DEFAULT_OLLAMA_TEMPERATURE = 0.15
DEFAULT_OLLAMA_VISION_MODEL = ""


def obtener_config_ollama_entorno() -> dict[str, Any]:
    """Lee y valida la configuración de Ollama desde variables de entorno.

    Permite cambiar modelo, contexto, keep-alive, timeout, temperatura y modelo
    de visión sin tocar el código, manteniendo los valores por defecto del
    entorno híbrido ``qwen2.5-coder:32b`` (RTX 3060 12 GB + 32 GB RAM DDR3-1600).

    Variables soportadas:
        - ``OLLAMA_HOST``: URL base del servidor Ollama.
        - ``OLLAMA_MODEL``: Modelo principal de evaluación.
        - ``OLLAMA_NUM_CTX``: Ventana de contexto (entero, mínimo 2048).
        - ``OLLAMA_KEEP_ALIVE``: Tiempo de permanencia en memoria (ej. ``"15m"``, ``"0"``, ``"-1"``).
        - ``OLLAMA_TIMEOUT``: Timeout HTTP de petición en segundos (entero, mínimo 30).
        - ``OLLAMA_TEMPERATURE``: Temperatura de generación acotada a ``[0.0, 2.0]``.
        - ``OLLAMA_VISION_MODEL``: Modelo multimodal opcional para entregas con capturas.

    Returns:
        Diccionario con los valores efectivos y flags ``*_env`` indicando qué
        parámetros fueron definidos explícitamente en el entorno.
    """
    raw_host = os.environ.get("OLLAMA_HOST", "").strip()
    ollama_url = raw_host or DEFAULT_OLLAMA_URL
    if not ollama_url.startswith(("http://", "https://")):
        ollama_url = f"http://{ollama_url}"
    partes = urlsplit(ollama_url)
    host_norm = (partes.hostname or "").strip().lower()
    if host_norm in ("0.0.0.0", "::"):
        puerto = partes.port or 11434
        ollama_url = f"{partes.scheme}://127.0.0.1:{puerto}"
    else:
        ollama_url = ollama_url.rstrip("/")

    raw_model = os.environ.get("OLLAMA_MODEL", "").strip()
    modelo = raw_model or DEFAULT_OLLAMA_MODEL

    raw_ctx = os.environ.get("OLLAMA_NUM_CTX", "").strip()
    num_ctx = DEFAULT_OLLAMA_NUM_CTX
    num_ctx_env = False
    if raw_ctx:
        try:
            num_ctx = max(2048, int(raw_ctx))
            num_ctx_env = True
        except ValueError:
            pass

    raw_ka = os.environ.get("OLLAMA_KEEP_ALIVE", "").strip()
    keep_alive = raw_ka if raw_ka else DEFAULT_OLLAMA_KEEP_ALIVE

    raw_timeout = os.environ.get("OLLAMA_TIMEOUT", "").strip()
    timeout = DEFAULT_OLLAMA_TIMEOUT
    timeout_env = False
    if raw_timeout:
        try:
            timeout = max(30, int(raw_timeout))
            timeout_env = True
        except ValueError:
            pass

    raw_temp = os.environ.get("OLLAMA_TEMPERATURE", "").strip()
    temperatura = DEFAULT_OLLAMA_TEMPERATURE
    temperatura_env = False
    if raw_temp:
        try:
            temperatura = max(0.0, min(2.0, float(raw_temp.replace(",", "."))))
            temperatura_env = True
        except ValueError:
            pass

    raw_vis = os.environ.get("OLLAMA_VISION_MODEL", "").strip()
    modelo_vision = raw_vis or DEFAULT_OLLAMA_VISION_MODEL

    return {
        "ollama_url": ollama_url,
        "ollama_url_env": bool(raw_host),
        "modelo": modelo,
        "modelo_env": bool(raw_model),
        "num_ctx": num_ctx,
        "num_ctx_env": num_ctx_env,
        "keep_alive": keep_alive,
        "keep_alive_env": bool(raw_ka),
        "timeout": timeout,
        "timeout_env": timeout_env,
        "temperatura": temperatura,
        "temperatura_env": temperatura_env,
        "modelo_vision": modelo_vision,
        "modelo_vision_env": bool(raw_vis),
    }


def sanear_celda_csv(valor: Any) -> str:
    """Neutraliza prefijos de fórmulas en celdas textuales para Excel/Calc."""
    if valor is None:
        return ""
    texto = str(valor).replace("\r", " ")
    if not texto:
        return ""
    sin_espacios_izq = texto.lstrip(" ")
    if sin_espacios_izq.startswith(_PREFIJOS_FORMULA_CSV):
        return "'" + texto
    return texto


def escribir_json_atomico(ruta: Path, datos: Any) -> None:
    """Escribe un archivo JSON de forma atómica usando temporal en el mismo directorio."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    contenido = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=ruta.parent,
            prefix=f".{ruta.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = Path(tf.name)
            tf.write(contenido)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, ruta)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def _nombre_base_seguro(nombre: str) -> str:
    limpio = re.sub(r'[<>:"/\\|?*]+', "", nombre).strip()
    limpio = re.sub(r"\s+", "_", limpio)
    return limpio or "alumno"


def nombre_pdf_para_alumno(
    carpeta_alumno: str,
    nombre_limpio: str,
    hay_colision: bool,
) -> str:
    """Genera el nombre del PDF evitando sobrescritura cuando hay alumnos homónimos."""
    base = _nombre_base_seguro(nombre_limpio)
    if not hay_colision:
        return f"{base}_evaluacion.pdf"
    m = _RE_MOODLE_ID_CARPETA.search(carpeta_alumno or "")
    sufijo = m.group(1) if m else hashlib.sha1((carpeta_alumno or base).encode("utf-8")).hexdigest()[:6]
    return f"{base}_{sufijo}_evaluacion.pdf"


def guardar_resumenes_evaluacion(
    carpeta_salida: Path,
    registros: list[dict[str, Any]],
) -> tuple[Path, Path]:
    """Guarda el resumen de notas en CSV (compatible Excel español) y JSON atómico."""
    carpeta_salida.mkdir(parents=True, exist_ok=True)
    ruta_csv = carpeta_salida / "resumen_calificaciones.csv"
    ruta_json = carpeta_salida / "resumen_evaluaciones.json"

    with ruta_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(
            [
                "Carpeta",
                "Alumno",
                "Calificación",
                "Nota Máxima",
                "Valoración",
                "Estado Revisión",
                "Archivos Evaluados",
                "Informe PDF",
                "Resumen",
            ]
        )
        for reg in registros:
            nota_str = f"{float(reg['calificacion_final']):.2f}".replace(".", ",")
            max_str = f"{float(reg['calificacion_maxima']):.2f}".replace(".", ",")
            resumen_txt = str(reg.get("evaluacion", {}).get("resumen_general", "")).replace("\n", " ")
            est_rev = str(reg.get("estado_revision") or "").strip()
            mot_rev = str(reg.get("motivo_revision") or "").strip()
            estado_celda = f"{est_rev}: {mot_rev}" if (est_rev and mot_rev) else est_rev
            writer.writerow(
                [
                    sanear_celda_csv(reg.get("carpeta_alumno", "")),
                    sanear_celda_csv(reg.get("nombre_alumno", "")),
                    nota_str,
                    max_str,
                    sanear_celda_csv(reg.get("calificacion_cualitativa", "")),
                    sanear_celda_csv(estado_celda),
                    reg.get("num_archivos", 0),
                    sanear_celda_csv(reg.get("ruta_pdf", "")),
                    sanear_celda_csv(resumen_txt),
                ]
            )

    escribir_json_atomico(ruta_json, registros)
    return ruta_csv, ruta_json
