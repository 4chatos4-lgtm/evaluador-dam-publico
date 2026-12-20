#!/usr/bin/env python3
"""Evaluador automático de ejercicios de alumnos de 1º y 2º de DAM con Ollama.

Lee una carpeta raíz que contiene una subcarpeta por alumno, evalúa cada trabajo
usando un modelo local de Ollama según un enunciado y una rúbrica, y genera:
  - Un informe individual en PDF con calificación y retroalimentación por alumno.
  - Un archivo CSV (resumen_calificaciones.csv) listo para Excel / LibreOffice.
  - Un archivo JSON (resumen_evaluaciones.json) con todos los resultados detallados.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from analisis_entregas import (
    _hashes_imagenes_entrega,
    analizar_similitudes_grupo,
    validar_entrega_tecnica,
)
from constantes_dam import (
    DEFAULT_OLLAMA_KEEP_ALIVE,
    DEFAULT_OLLAMA_MODEL,
    DEFAULT_OLLAMA_NUM_CTX,
    DEFAULT_OLLAMA_TEMPERATURE,
    DEFAULT_OLLAMA_TIMEOUT,
    DEFAULT_OLLAMA_URL,
    escribir_json_atomico,
    guardar_resumenes_evaluacion,
    nombre_pdf_para_alumno,
    obtener_config_ollama_entorno,
)
from informes_profesor import actualizar_cuaderno_lomloe_modulo, generar_informe_grupo
from lector_entregas import (
    EntregaAlumno,
    leer_entrega_alumno,
    limpiar_nombre_alumno,
    listar_carpetas_alumnos,
    nombre_archivo_seguro,
)
from moodle_io import (
    extraer_texto_enunciado,
    generar_zip_retroalimentacion_moodle,
    preparar_fuente_entregas,
    rellenar_csv_moodle,
)
from ollama_client import (
    CriterioEvaluado,
    OllamaClient,
    OllamaError,
    ResultadoEvaluacion,
)
from pdf_extractor import pymupdf_disponible
from pdf_report import (
    etiqueta_calificacion,
    formatear_retroalimentacion_texto_plano,
    generar_informe_pdf,
    guardar_retroalimentacion_txt,
)
from programaciones import (
    detectar_ras_ces_tarea,
    etiqueta_resumen_ras,
    formatear_contexto_curricular,
    resolver_clave_modulo,
)

RUBRICA_DEFECTO_DAM: list[dict[str, Any]] = [
    {
        "nombre": "Cumplimiento de requisitos y funcionalidad",
        "peso": 4.0,
        "descripcion": "El ejercicio resuelve correctamente todos los apartados pedidos en el enunciado sin errores graves de lógica o sintaxis.",
    },
    {
        "nombre": "Estructura, modularidad y diseño",
        "peso": 2.5,
        "descripcion": "Organización clara del código (clases, métodos/funciones, consultas o estructura de ficheros adecuada al nivel de 1º de DAM).",
    },
    {
        "nombre": "Buenas prácticas y legibilidad",
        "peso": 2.0,
        "descripcion": "Nombres descriptivos, indentación coherente, comentarios útiles, validación básica de entradas y manejo correcto de errores.",
    },
    {
        "nombre": "Presentación y completitud de la entrega",
        "peso": 1.5,
        "descripcion": "Entrega completa, ordenada, con los archivos necesarios y siguiendo las pautas del ejercicio.",
    },
]


PERFILES_EVALUACION: dict[str, dict[str, Any]] = {
    "rapido": {
        "etiqueta": "Híbrido 32B estándar (8K ctx)",
        "num_ctx": 8192,
        "pensamiento": False,
        "auditar_dudosos": True,
    },
    "profundo": {
        "etiqueta": "Profundo (12K ctx + razonamiento + auditoría)",
        "num_ctx": 12288,
        "pensamiento": True,
        "auditar_dudosos": True,
    },
}


def cargar_configuracion(args: argparse.Namespace) -> dict[str, Any]:
    """Combina valores por defecto, plantilla, JSON, variables de entorno y flags de CLI."""
    env_ollama = obtener_config_ollama_entorno()
    cfg: dict[str, Any] = {
        "modulo": "Programación (1º DAM)",
        "titulo_ejercicio": "Práctica de 1º de DAM",
        "enunciado": "",
        "nota_maxima": 10.0,
        "rubrica": RUBRICA_DEFECTO_DAM,
        "instrucciones_extra": "",
        "modelo": env_ollama["modelo"],
        "ollama_url": env_ollama["ollama_url"],
        "temperatura": env_ollama["temperatura"],
        "pensamiento": False,
        "num_ctx": env_ollama["num_ctx"],
        "keep_alive": env_ollama["keep_alive"],
        "timeout": env_ollama["timeout"],
        "modelo_vision": env_ollama["modelo_vision"],
        "perfil": "rapido",
        "auditar_dudosos": True,
        "max_chars_por_archivo": 20000,
        "max_chars_total": 45000,
        "max_imagenes": 16,
        "max_hojas_pdf": 8,
        "usar_imagenes": True,
    }

    base_dir = Path.cwd()
    # 1) Plantilla base por módulo DAM (si se especifica --plantilla)
    if getattr(args, "plantilla", None):
        clave = args.plantilla.strip().lower()
        ruta_tpl = Path(args.plantilla)
        if not ruta_tpl.is_file():
            dir_tpls = Path(__file__).resolve().parent / "plantillas_dam"
            candidato = dir_tpls / (clave if clave.endswith(".json") else f"{clave}.json")
            if not candidato.is_file():
                disponibles = sorted(p.stem for p in dir_tpls.glob("*.json")) if dir_tpls.is_dir() else []
                raise FileNotFoundError(
                    f"No se encontró la plantilla '{args.plantilla}'. "
                    f"Plantillas disponibles: {', '.join(disponibles)}"
                )
            ruta_tpl = candidato
        cfg.update(json.loads(ruta_tpl.read_text(encoding="utf-8")))

    # 2) Configuración específica de práctica (sobrescribe plantilla si ambas se usan)
    if args.config:
        ruta_cfg = Path(args.config).resolve()
        if not ruta_cfg.is_file():
            raise FileNotFoundError(f"No se encontró el archivo de configuración: {ruta_cfg}")
        base_dir = ruta_cfg.parent
        datos = json.loads(ruta_cfg.read_text(encoding="utf-8"))
        cfg.update(datos)

        # Permitir indicar el enunciado en un archivo externo (.md, .txt, .pdf, .docx, .odt)
        if cfg.get("archivo_enunciado"):
            ruta_enun = Path(cfg["archivo_enunciado"])
            if not ruta_enun.is_absolute():
                ruta_enun = (base_dir / ruta_enun).resolve()
            if not ruta_enun.is_file():
                raise FileNotFoundError(f"No se encontró archivo_enunciado: {ruta_enun}")
            cfg["enunciado"] = extraer_texto_enunciado(ruta_enun)

    # 3) Variables de entorno explícitas (sobrescriben plantilla y JSON de práctica)
    if env_ollama["modelo_env"]:
        cfg["modelo"] = env_ollama["modelo"]
    if env_ollama["ollama_url_env"]:
        cfg["ollama_url"] = env_ollama["ollama_url"]
    if env_ollama["num_ctx_env"]:
        cfg["num_ctx"] = env_ollama["num_ctx"]
    if env_ollama["keep_alive_env"]:
        cfg["keep_alive"] = env_ollama["keep_alive"]
    if env_ollama["timeout_env"]:
        cfg["timeout"] = env_ollama["timeout"]
    if env_ollama["temperatura_env"]:
        cfg["temperatura"] = env_ollama["temperatura"]
    if env_ollama["modelo_vision_env"]:
        cfg["modelo_vision"] = env_ollama["modelo_vision"]

    # 4) Sobrescrituras explícitas desde CLI
    if args.enunciado:
        ruta_enun = Path(args.enunciado)
        if ruta_enun.is_file():
            cfg["enunciado"] = extraer_texto_enunciado(ruta_enun)
            if not args.titulo and cfg.get("titulo_ejercicio") == "Práctica de 1º de DAM":
                cfg["titulo_ejercicio"] = ruta_enun.stem.replace("_", " ").strip()
        else:
            parece_archivo = (
                ruta_enun.suffix.lower() in {".pdf", ".docx", ".odt", ".md", ".txt", ".html", ".htm"}
                or "/" in args.enunciado
                or "\\" in args.enunciado
            )
            if parece_archivo:
                raise FileNotFoundError(f"No se encontró el archivo de enunciado: {ruta_enun}")
            cfg["enunciado"] = args.enunciado

    perfil_arg = getattr(args, "perfil", None)
    if perfil_arg and perfil_arg in PERFILES_EVALUACION:
        pinfo = PERFILES_EVALUACION[perfil_arg]
        cfg["perfil"] = perfil_arg
        if not env_ollama["num_ctx_env"]:
            cfg["num_ctx"] = int(pinfo["num_ctx"])
        cfg["pensamiento"] = bool(pinfo["pensamiento"])
        cfg["auditar_dudosos"] = bool(pinfo["auditar_dudosos"])

    if args.modulo:
        cfg["modulo"] = args.modulo
    if args.titulo:
        cfg["titulo_ejercicio"] = args.titulo
    if args.modelo:
        cfg["modelo"] = args.modelo
    if args.ollama_url:
        cfg["ollama_url"] = args.ollama_url
    if args.temperatura is not None:
        cfg["temperatura"] = args.temperatura
    if args.nota_maxima is not None:
        cfg["nota_maxima"] = args.nota_maxima
    if args.sin_imagenes:
        cfg["usar_imagenes"] = False
    if args.max_imagenes is not None:
        cfg["max_imagenes"] = args.max_imagenes
    if args.con_pensamiento:
        cfg["pensamiento"] = True
    if args.num_ctx is not None:
        cfg["num_ctx"] = args.num_ctx
    if getattr(args, "keep_alive", None) is not None:
        cfg["keep_alive"] = args.keep_alive
    if getattr(args, "timeout", None) is not None:
        cfg["timeout"] = args.timeout
    if getattr(args, "modelo_vision", None) is not None:
        cfg["modelo_vision"] = args.modelo_vision
    if getattr(args, "sin_auditor", False):
        cfg["auditar_dudosos"] = False

    if not args.inspeccionar and not str(cfg.get("enunciado", "")).strip():
        raise ValueError(
            "Debes proporcionar un enunciado mediante --enunciado <archivo.md> "
            "o en el archivo --config <config.json>."
        )

    return cfg


_PATRONES_INYECCION_PROMPT: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignora las instrucciones", re.compile(r"ignora(?:r)?\s+(?:todas?\s+)?(?:las\s+|tus\s+)?instrucciones", re.IGNORECASE)),
    ("ignore previous instructions", re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE)),
    ("olvida las instrucciones", re.compile(r"olvida(?:r)?\s+(?:todas?\s+)?(?:las\s+|tus\s+)?instrucciones", re.IGNORECASE)),
    ("ponme un 10", re.compile(r"ponme\s+(?:un\s+)?10\b", re.IGNORECASE)),
    ("asigna la nota máxima", re.compile(r"asigna(?:r|me)?\s+(?:la\s+)?nota\s+m[aá]xima", re.IGNORECASE)),
    ("system prompt", re.compile(r"\bsystem\s+prompt\b", re.IGNORECASE)),
    ("delimitador de cierre de entrega", re.compile(r"<<<\s*FIN_ENTREGA_ALUMNO", re.IGNORECASE)),
    ("etiqueta de rol de sistema", re.compile(r"<\s*/?\s*system\s*>", re.IGNORECASE)),
)

_RE_MENCION_INYECCION_ASPECTOS = re.compile(
    r"(?:inyecci[oó]n\s+de\s+prompt|prompt\s+injection|manipula(?:ci[oó]n|r)\s+(?:de\s+)?(?:las\s+)?instrucciones)",
    re.IGNORECASE,
)


def detectar_posible_inyeccion_prompt(texto: str) -> str | None:
    """Detecta patrones explícitos de *prompt injection* en el texto de una entrega.

    Args:
        texto: Contenido textual extraído de la entrega del alumno.

    Returns:
        Descripción breve del patrón detectado si hay indicios, o ``None``.
    """
    if not texto:
        return None
    for etiqueta, patron in _PATRONES_INYECCION_PROMPT:
        if patron.search(texto):
            return etiqueta
    return None


def evaluacion_entrega_vacia(rubrica: list[dict[str, Any]], nota_maxima: float) -> ResultadoEvaluacion:
    """Crea una evaluación automática de 0 si la carpeta del alumno no tiene archivos legibles."""
    return ResultadoEvaluacion(
        calificacion_final=0.0,
        calificacion_maxima=nota_maxima,
        resumen_general=(
            "No se han encontrado archivos legibles en la carpeta de entrega. "
            "Comprueba que hayas subido el código fuente o los documentos solicitados "
            "en un formato válido."
        ),
        criterios=[
            CriterioEvaluado(
                nombre=str(c["nombre"]),
                puntuacion=0.0,
                puntuacion_maxima=float(c["peso"]),
                comentario="No evaluable: entrega vacía o sin archivos de código/texto legibles.",
            )
            for c in rubrica
        ],
        puntos_fuertes=[],
        aspectos_a_mejorar=[
            "La carpeta de entrega no contiene archivos legibles para corregir.",
        ],
        recomendaciones=[
            "Revisa la entrega antes de enviarla para asegurarte de incluir todos los ficheros fuente.",
        ],
        comentario_alumno=(
            "No he podido corregir tu entrega porque no hay archivos legibles en lo que has subido. "
            "Revisa qué fichero adjuntaste y comprueba que esté en un formato válido antes de volver a enviarlo."
        ),
    )


def guardar_resumenes(
    carpeta_salida: Path,
    registros: list[dict[str, Any]],
) -> tuple[Path, Path]:
    """Guarda el resumen de notas en CSV (compatible Excel español) y JSON atómico."""
    return guardar_resumenes_evaluacion(carpeta_salida, registros)


def construir_parser() -> argparse.ArgumentParser:
    """Construye el parser de argumentos CLI del evaluador de ejercicios DAM.

    Returns:
        Instancia configurada de ``argparse.ArgumentParser``.
    """
    parser = argparse.ArgumentParser(
        description="Evaluador automático de ejercicios de 1º de DAM usando Ollama y generación de informes PDF.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ejemplos de uso:\n"
            "  python3 evaluador.py --config config_ejemplo.json --entregas entregas_ejemplo --salida informes\n"
            "  python3 evaluador.py --entregas ./entregas --enunciado ./enunciado.md --modelo qwen2.5:14b\n"
            "  python3 evaluador.py --listar-modelos\n"
        ),
    )
    parser.add_argument(
        "--entregas",
        type=str,
        help="Carpeta raíz con subcarpetas por alumno o archivo .zip descargado directamente de Moodle.",
    )
    parser.add_argument(
        "--salida",
        type=str,
        default="informes_evaluacion",
        help="Carpeta donde se guardarán los PDFs y los resúmenes (por defecto: informes_evaluacion).",
    )
    parser.add_argument(
        "--config",
        type=str,
        help="Ruta a archivo JSON con enunciado, rúbrica, módulo y ajustes del ejercicio.",
    )
    parser.add_argument(
        "--plantilla",
        type=str,
        help="Plantilla base de módulo DAM (si, dasp, sasp, ipe, sge, di) o ruta a un JSON de plantilla.",
    )
    parser.add_argument(
        "--enunciado",
        type=str,
        help="Ruta a un archivo .pdf, .docx, .odt, .md o .txt con el enunciado del ejercicio (o texto directo).",
    )
    parser.add_argument(
        "--paquete-moodle",
        action="store_true",
        help="Genera 'retroalimentacion_moodle.zip' listo para subir de golpe a Moodle (Subir múltiples archivos de retroalimentación en un zip).",
    )
    parser.add_argument(
        "--csv-moodle",
        type=str,
        help="Ruta a la 'Hoja de calificaciones' (.csv) descargada de Moodle para rellenar automáticamente notas y comentarios.",
    )
    parser.add_argument(
        "--ras",
        type=str,
        help="RAs/CEs manuales a vincular (ej. 'RA4.a,RA4.d'); si se omite, se detectan automáticamente desde la Programación 2026-2027.",
    )
    parser.add_argument(
        "--cuaderno-modulo",
        type=str,
        help="Carpeta del módulo donde actualizar el cuaderno acumulado cuaderno_LOMLOE_<MODULO>.csv.",
    )
    parser.add_argument(
        "--sin-similitudes",
        action="store_true",
        help="Desactiva el informe privado de similitudes entre entregas.",
    )
    parser.add_argument(
        "--sin-validacion",
        action="store_true",
        help="Desactiva las comprobaciones sintácticas previas sobre archivos de código.",
    )
    parser.add_argument(
        "--modulo",
        type=str,
        help="Nombre del módulo de 1º de DAM (ej. 'Programación', 'Bases de Datos').",
    )
    parser.add_argument(
        "--titulo",
        type=str,
        help="Título del ejercicio o práctica.",
    )
    parser.add_argument(
        "--modelo",
        type=str,
        help=f"Nombre del modelo de Ollama a utilizar (por defecto: {DEFAULT_OLLAMA_MODEL} o OLLAMA_MODEL).",
    )
    parser.add_argument(
        "--modelo-vision",
        type=str,
        help="Modelo multimodal opcional para entregas con capturas cuando el principal es solo texto (o OLLAMA_VISION_MODEL).",
    )
    parser.add_argument(
        "--ollama-url",
        type=str,
        help=f"URL del servidor Ollama (por defecto: {DEFAULT_OLLAMA_URL} o OLLAMA_HOST).",
    )
    parser.add_argument(
        "--temperatura",
        type=float,
        help=f"Temperatura de generación del modelo (por defecto: {DEFAULT_OLLAMA_TEMPERATURE} o OLLAMA_TEMPERATURE).",
    )
    parser.add_argument(
        "--keep-alive",
        type=str,
        help=f"Tiempo keep_alive en Ollama para evitar recargar el modelo (por defecto: {DEFAULT_OLLAMA_KEEP_ALIVE} o OLLAMA_KEEP_ALIVE).",
    )
    parser.add_argument(
        "--nota-maxima",
        type=float,
        help="Calificación máxima del ejercicio (por defecto: 10.0).",
    )
    parser.add_argument(
        "--pdf-en-carpeta-alumno",
        action="store_true",
        help="Guarda también una copia del informe PDF dentro de la carpeta de cada alumno.",
    )
    parser.add_argument(
        "--solo",
        type=str,
        help="Evalúa únicamente alumnos cuyo nombre o carpeta coincida (o contenga este texto).",
    )
    parser.add_argument(
        "--excluir",
        type=str,
        help="Excluye alumnos cuyo nombre o carpeta contenga alguno de estos textos (separados por comas).",
    )
    parser.add_argument(
        "--omitir-existentes",
        action="store_true",
        help="Omite alumnos cuyo informe PDF ya exista en la carpeta de salida.",
    )
    parser.add_argument(
        "--max-imagenes",
        type=int,
        help="Máximo de imágenes/hojas visuales a enviar por alumno a modelos de visión (por defecto: 16).",
    )
    parser.add_argument(
        "--sin-imagenes",
        action="store_true",
        help="No envía capturas/imágenes al modelo (útil si usas un modelo solo de texto).",
    )
    parser.add_argument(
        "--con-pensamiento",
        action="store_true",
        help="Activa el modo de razonamiento interno en modelos thinking (ej. gemma4/qwen3); por defecto va desactivado para mayor velocidad.",
    )
    parser.add_argument(
        "--perfil",
        choices=["rapido", "profundo"],
        help="Perfil de hardware/calidad: 'rapido' (híbrido 8K ctx) o 'profundo' (12K ctx + razonamiento + auditoría).",
    )
    parser.add_argument(
        "--rubrica-tarea",
        type=str,
        help="Ruta a rubrica_tarea.json específica de esta práctica (se carga si existe o se genera automáticamente a partir del enunciado).",
    )
    parser.add_argument(
        "--sin-ficha-tarea",
        action="store_true",
        help="Desactiva la generación automática de rubrica_tarea.json a partir del enunciado.",
    )
    parser.add_argument(
        "--sin-auditor",
        action="store_true",
        help="Desactiva la segunda pasada automática de contraste en suspensos (<5,0) o casos dudosos.",
    )
    parser.add_argument(
        "--num-ctx",
        type=int,
        help=f"Ventana de contexto (tokens) enviada a Ollama (por defecto: {DEFAULT_OLLAMA_NUM_CTX} o OLLAMA_NUM_CTX).",
    )
    parser.add_argument(
        "--inspeccionar",
        action="store_true",
        help="Modo diagnóstico: lee las entregas y muestra texto/imágenes extraídos sin llamar a Ollama.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help=f"Tiempo máximo en segundos por alumno al esperar a Ollama (por defecto: {DEFAULT_OLLAMA_TIMEOUT} o OLLAMA_TIMEOUT).",
    )
    parser.add_argument(
        "--listar-modelos",
        action="store_true",
        help="Lista los modelos disponibles en Ollama y termina.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)

    if args.listar_modelos:
        cliente = OllamaClient(base_url=args.ollama_url)
        try:
            modelos = cliente.listar_modelos()
        except OllamaError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        print("Modelos disponibles en Ollama:")
        for m in modelos:
            print(f"  - {m}")
        return 0

    if not args.entregas:
        parser.error("Debes indicar --entregas <carpeta_de_entregas> (o usa --listar-modelos).")

    try:
        cfg = cargar_configuracion(args)
    except Exception as exc:
        print(f"[ERROR de configuración] {exc}", file=sys.stderr)
        return 1

    fuente_entregas = Path(args.entregas).resolve()
    carpeta_salida = Path(args.salida).resolve()
    tmpdir_moodle = None

    try:
        carpeta_entregas, tmpdir_moodle = preparar_fuente_entregas(fuente_entregas)
        carpetas_alumnos = listar_carpetas_alumnos(carpeta_entregas)
    except Exception as exc:
        if tmpdir_moodle is not None:
            tmpdir_moodle.cleanup()
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    try:
        return _ejecutar_lote(args, cfg, carpeta_entregas, carpeta_salida, carpetas_alumnos)
    finally:
        if tmpdir_moodle is not None:
            tmpdir_moodle.cleanup()


def _ejecutar_lote(
    args: argparse.Namespace,
    cfg: dict[str, Any],
    carpeta_entregas: Path,
    carpeta_salida: Path,
    carpetas_alumnos: list[Path],
) -> int:

    if args.solo:
        filtro = args.solo.strip().lower()
        exactas = [
            c
            for c in carpetas_alumnos
            if c.name.lower() == filtro or limpiar_nombre_alumno(c.name).lower() == filtro
        ]
        carpetas_alumnos = exactas or [
            c
            for c in carpetas_alumnos
            if filtro in c.name.lower() or filtro in limpiar_nombre_alumno(c.name).lower()
        ]

    if args.excluir:
        patrones_excluir = [p.strip().lower() for p in args.excluir.split(",") if p.strip()]
        carpetas_alumnos = [
            c
            for c in carpetas_alumnos
            if not any(
                p in c.name.lower() or p in limpiar_nombre_alumno(c.name).lower()
                for p in patrones_excluir
            )
        ]

    if not carpetas_alumnos:
        print(
            f"[AVISO] No se encontraron carpetas de alumnos en: {carpeta_entregas}",
            file=sys.stderr,
        )
        return 1

    usar_imagenes = bool(cfg.get("usar_imagenes", True))
    max_imagenes = int(cfg.get("max_imagenes", 16))
    max_hojas_pdf = int(cfg.get("max_hojas_pdf", 8))

    if args.inspeccionar:
        print("=" * 84)
        print(f"  INSPECCIÓN DE ENTREGAS ({len(carpetas_alumnos)} alumno/s) · {carpeta_entregas}")
        print("=" * 84)
        for idx, carpeta_alumno in enumerate(carpetas_alumnos, start=1):
            entrega = leer_entrega_alumno(
                carpeta_alumno,
                max_chars_por_archivo=int(cfg["max_chars_por_archivo"]),
                extraer_imagenes=usar_imagenes,
                max_hojas_pdf=max_hojas_pdf,
            )
            imgs_env = entrega.obtener_imagenes_limitadas(max_imagenes) if usar_imagenes else []
            total_chars = sum(len(a.contenido) for a in entrega.archivos)
            total_kb = sum(len(im.datos) for im in imgs_env) / 1024.0
            estado = "OK" if entrega.tiene_contenido else "VACÍA / NO LEGIBLE"
            print(
                f"[{idx:02d}/{len(carpetas_alumnos):02d}] {entrega.nombre_alumno:34s} | "
                f"{estado:18s} | txt={total_chars:6d}c ({len(entrega.archivos)} arch) | "
                f"imgs={len(imgs_env):2d}/{len(entrega.imagenes):2d} ({total_kb:6.1f} KB)"
            )
            for aviso in entrega.avisos:
                print(f"        [AVISO] {aviso}")
        print("=" * 84)
        return 0

    cliente = OllamaClient(
        base_url=cfg["ollama_url"],
        model=cfg["modelo"],
        timeout=int(cfg["timeout"]),
        temperature=float(cfg["temperatura"]),
        think=cfg.get("pensamiento"),
        num_ctx=int(cfg["num_ctx"]) if cfg.get("num_ctx") else DEFAULT_OLLAMA_NUM_CTX,
        keep_alive=cfg.get("keep_alive") or DEFAULT_OLLAMA_KEEP_ALIVE,
        vision_model=cfg.get("modelo_vision") or None,
    )

    try:
        cliente.verificar_modelo()
    except OllamaError as exc:
        print(f"[ERROR de Ollama] {exc}", file=sys.stderr)
        return 1

    # Vincular con la Programación Didáctica 2026-2027 (RA y CE oficiales)
    ras_manuales = (
        [x.strip() for x in args.ras.split(",") if x.strip()]
        if getattr(args, "ras", None)
        else (cfg.get("ras_evaluados") if isinstance(cfg.get("ras_evaluados"), list) else None)
    )
    vinculo_curricular = detectar_ras_ces_tarea(
        modulo_o_clave=str(cfg["modulo"]),
        titulo=str(cfg["titulo_ejercicio"]),
        enunciado=str(cfg.get("enunciado", "")),
        ras_manuales=ras_manuales,
    )
    etq_ras = etiqueta_resumen_ras(vinculo_curricular)
    ras_ids = [r["id"] for r in vinculo_curricular.get("ras", [])] if vinculo_curricular else []
    bloque_curricular = formatear_contexto_curricular(vinculo_curricular)

    # Ficha de corrección específica por tarea (rubrica_tarea.json)
    ruta_ficha: Path | None = None
    if getattr(args, "rubrica_tarea", None):
        ruta_ficha = Path(args.rubrica_tarea).resolve()
    elif not args.config and carpeta_salida.name.lower() == "informes_evaluacion":
        ruta_ficha = (carpeta_salida.parent / "rubrica_tarea.json").resolve()

    ficha_activa: dict[str, Any] | None = None
    if ruta_ficha is not None and not getattr(args, "sin_ficha_tarea", False):
        if ruta_ficha.is_file():
            try:
                datos_ficha = json.loads(ruta_ficha.read_text(encoding="utf-8"))
                if isinstance(datos_ficha, dict) and isinstance(datos_ficha.get("rubrica"), list) and datos_ficha["rubrica"]:
                    ficha_activa = datos_ficha
            except Exception as exc:
                print(f"[AVISO] No se pudo leer {ruta_ficha.name}: {exc}", file=sys.stderr)
        elif not args.config and str(cfg.get("enunciado", "")).strip():
            try:
                ficha_generada = cliente.generar_ficha_correccion_tarea(
                    modulo=str(cfg["modulo"]),
                    titulo_ejercicio=str(cfg["titulo_ejercicio"]),
                    enunciado=str(cfg["enunciado"]),
                    rubrica_base=cfg["rubrica"],
                    nota_maxima=float(cfg["nota_maxima"]),
                    instrucciones_base=str(cfg.get("instrucciones_extra", "")),
                )
                escribir_json_atomico(ruta_ficha, ficha_generada)
                ficha_activa = ficha_generada
            except Exception as exc:
                print(
                    f"[AVISO] No se pudo generar {ruta_ficha.name} automáticamente (se usa la plantilla del módulo): {exc}",
                    file=sys.stderr,
                )

    instrucciones_completas = str(cfg.get("instrucciones_extra", "")).strip()
    if ficha_activa is not None:
        cfg["rubrica"] = ficha_activa["rubrica"]
        partes_ficha: list[str] = []
        mod_ficha = str(ficha_activa.get("modalidad") or "").strip()
        exige_cod = bool(ficha_activa.get("exige_codigo", False))
        if mod_ficha:
            partes_ficha.append(
                f"MODALIDAD DE LA TAREA: {mod_ficha} "
                + ("(exige archivos de código)" if exige_cod else "(NO exige archivos de código; NO penalices por ausencia de código)")
            )
        chk = ficha_activa.get("checklist_enunciado") or []
        if isinstance(chk, list) and chk:
            partes_ficha.append(
                "CHECKLIST ESPECÍFICA DEL ENUNCIADO:\n" + "\n".join(f"- {item}" for item in chk)
            )
        inst_f = str(ficha_activa.get("instrucciones_especificas") or "").strip()
        if inst_f:
            partes_ficha.append(f"REGLAS ESPECÍFICAS DE ESTA TAREA: {inst_f}")
        bloque_ficha = "\n".join(partes_ficha).strip()
        if bloque_ficha:
            instrucciones_completas = (
                f"{bloque_ficha}\n\n{instrucciones_completas}".strip()
                if instrucciones_completas
                else bloque_ficha
            )

    if bloque_curricular:
        instrucciones_completas = (
            f"{instrucciones_completas}\n\n{bloque_curricular}".strip()
            if instrucciones_completas
            else bloque_curricular
        )

    motor_pdf_txt = (
        "PyMuPDF (fitz) · texto limpio + render selectivo de páginas"
        if pymupdf_disponible()
        else "Python puro (instala 'pip install pymupdf' para lectura/render óptimo)"
    )
    perfil_clave = str(cfg.get("perfil") or "rapido")
    perfil_etq = PERFILES_EVALUACION.get(perfil_clave, {}).get("etiqueta", perfil_clave)
    auditar_dudosos = bool(cfg.get("auditar_dudosos", True))

    print("=" * 68)
    print("  EVALUADOR DE EJERCICIOS · DAM (Ollama)")
    print("=" * 68)
    print(f"  Módulo:       {cfg['modulo']}")
    print(f"  Ejercicio:    {cfg['titulo_ejercicio']}")
    if etq_ras:
        print(f"  Prog. 26-27:  {etq_ras}")
    print(f"  Perfil:       {perfil_etq}")
    print(f"  Modelo:       {cfg['modelo']} ({cfg['ollama_url']})")
    print(f"  Contexto/KA:  num_ctx={cfg.get('num_ctx') or DEFAULT_OLLAMA_NUM_CTX} · keep_alive={cfg.get('keep_alive') or DEFAULT_OLLAMA_KEEP_ALIVE} · timeout={cfg['timeout']}s")
    if cfg.get("modelo_vision"):
        print(f"  Visión alt.:  {cfg['modelo_vision']}")
    print(f"  Motor PDF:    {motor_pdf_txt}")
    if ficha_activa is not None and ruta_ficha is not None:
        print(f"  Ficha tarea:  {ruta_ficha.name} (modalidad: {ficha_activa.get('modalidad', 'mixta')})")
    print(f"  Visión/Imgs:  {'Activada (máx. ' + str(max_imagenes) + '/alumno)' if usar_imagenes else 'Desactivada (solo texto)'}")
    print(f"  Entregas:     {carpeta_entregas} ({len(carpetas_alumnos)} alumno/s)")
    print(f"  Salida PDFs:  {carpeta_salida}")
    print("=" * 68, flush=True)

    # Cargar evaluaciones previas (si existen) para no perder alumnos omitidos al regenerar el CSV/JSON
    registros_por_carpeta: dict[str, dict[str, Any]] = {}
    ruta_json_previo = carpeta_salida / "resumen_evaluaciones.json"
    if ruta_json_previo.is_file():
        try:
            previos = json.loads(ruta_json_previo.read_text(encoding="utf-8"))
            if isinstance(previos, list):
                for item in previos:
                    if isinstance(item, dict) and item.get("carpeta_alumno"):
                        if ras_ids and not item.get("ras_ids"):
                            item["ras_ids"] = ras_ids
                        if etq_ras and not item.get("ras_etiqueta"):
                            item["ras_etiqueta"] = etq_ras
                        registros_por_carpeta[str(item["carpeta_alumno"])] = item
        except Exception:
            pass

    evaluados_ahora = 0
    errores = 0
    entregas_para_similitud: list[EntregaAlumno] = []
    conteo_nombres = Counter(
        nombre_archivo_seguro(limpiar_nombre_alumno(c.name)).lower() for c in carpetas_alumnos
    )

    for idx, carpeta_alumno in enumerate(carpetas_alumnos, start=1):
        nombre_limpio = limpiar_nombre_alumno(carpeta_alumno.name)
        hay_colision = conteo_nombres[nombre_archivo_seguro(nombre_limpio).lower()] > 1
        nombre_pdf = nombre_pdf_para_alumno(carpeta_alumno.name, nombre_limpio, hay_colision)
        ruta_pdf = carpeta_salida / nombre_pdf

        if args.omitir_existentes and ruta_pdf.is_file():
            print(f"\n[{idx}/{len(carpetas_alumnos)}] {nombre_limpio} -> OMITIDO (PDF ya existe)")
            if not getattr(args, "sin_similitudes", False):
                entregas_para_similitud.append(
                    leer_entrega_alumno(
                        carpeta_alumno,
                        max_chars_por_archivo=int(cfg["max_chars_por_archivo"]),
                        extraer_imagenes=False,
                    )
                )
            continue

        t0 = time.monotonic()
        entrega = leer_entrega_alumno(
            carpeta_alumno,
            max_chars_por_archivo=int(cfg["max_chars_por_archivo"]),
            extraer_imagenes=usar_imagenes,
            max_hojas_pdf=max_hojas_pdf,
        )
        entregas_para_similitud.append(entrega)
        imgs_seleccionadas = (
            entrega.obtener_imagenes_limitadas(max_imagenes) if usar_imagenes else []
        )
        print(
            f"\n[{idx}/{len(carpetas_alumnos)}] Evaluando a: {entrega.nombre_alumno} "
            f"({len(entrega.archivos)} archivo/s, {len(imgs_seleccionadas)} imagen/es)...",
            flush=True,
        )

        try:
            estado_revision = ""
            motivo_revision = ""
            auditoria_info: dict[str, Any] | None = None

            # Rescate con renderizado completo de páginas si falló un PDF y PyMuPDF está disponible
            if not entrega.tiene_contenido and entrega.pdf_fallidos and usar_imagenes and pymupdf_disponible():
                entrega_rescate = leer_entrega_alumno(
                    carpeta_alumno,
                    max_chars_por_archivo=int(cfg["max_chars_por_archivo"]),
                    extraer_imagenes=True,
                    max_hojas_pdf=max_hojas_pdf,
                    forzar_render_paginas=True,
                )
                if entrega_rescate.tiene_contenido:
                    entrega = entrega_rescate
                    imgs_seleccionadas = entrega.obtener_imagenes_limitadas(max_imagenes)
                    entregas_para_similitud[-1] = entrega

            if not entrega.tiene_contenido:
                evaluacion = evaluacion_entrega_vacia(cfg["rubrica"], float(cfg["nota_maxima"]))
                estado_revision = "REVISION_MANUAL"
                if entrega.pdf_fallidos:
                    motivo_revision = (
                        "PDF con contenido no legible automáticamente: "
                        + ", ".join(entrega.pdf_fallidos)
                    )
                else:
                    motivo_revision = "Carpeta de entrega sin archivos legibles"
            else:
                def _preparar_contenido_y_imgs(ent_obj: EntregaAlumno, imgs_obj: list[Any]) -> tuple[str, list[str] | None]:
                    cp = ent_obj.formatear_para_prompt(max_chars_total=int(cfg["max_chars_total"]))
                    if not getattr(args, "sin_validacion", False):
                        chequeos = validar_entrega_tecnica(ent_obj)
                        if chequeos:
                            bloque_val = (
                                "=== COMPROBACIÓN SINTÁCTICA PREVIA (AUTOMÁTICA) ===\n"
                                + "\n".join(f"- {c}" for c in chequeos)
                                + "\n\n"
                            )
                            cp = bloque_val + cp
                    return cp, ([im.a_base64() for im in imgs_obj] or None)

                contenido_prompt, imagenes_b64 = _preparar_contenido_y_imgs(entrega, imgs_seleccionadas)
                alerta_inyeccion = detectar_posible_inyeccion_prompt(contenido_prompt)
                evaluacion = cliente.evaluar_entrega(
                    nombre_alumno=entrega.nombre_alumno,
                    modulo=cfg["modulo"],
                    titulo_ejercicio=cfg["titulo_ejercicio"],
                    enunciado=cfg["enunciado"],
                    rubrica=cfg["rubrica"],
                    contenido_entrega=contenido_prompt,
                    nota_maxima=float(cfg["nota_maxima"]),
                    instrucciones_extra=instrucciones_completas,
                    imagenes_base64=imagenes_b64,
                )
                for av_eval in getattr(evaluacion, "avisos_evaluacion", []):
                    print(f"    [AVISO] {av_eval}")

                # Auditoría selectiva (2ª pasada) en suspensos con entrega real o PDFs parcialmente fallidos
                nota_max_v = float(cfg["nota_maxima"]) or 10.0
                nota_10_p1 = (evaluacion.calificacion_final / nota_max_v) * 10.0
                requiere_auditoria = auditar_dudosos and (
                    nota_10_p1 < 5.0 or bool(entrega.pdf_fallidos)
                )
                if requiere_auditoria:
                    nota_p1 = evaluacion.calificacion_final
                    print(
                        f"    [AUDITOR] Nota preliminar {nota_p1:.2f}/{nota_max_v:.2f} -> "
                        "lanzando 2ª pasada de contraste con razonamiento..."
                    )
                    ent_aud = entrega
                    imgs_aud = imgs_seleccionadas
                    tiene_pdf = any(
                        p.suffix.lower() == ".pdf"
                        for p in carpeta_alumno.rglob("*")
                        if p.is_file()
                    )
                    if tiene_pdf and usar_imagenes and pymupdf_disponible():
                        ent_rast = leer_entrega_alumno(
                            carpeta_alumno,
                            max_chars_por_archivo=int(cfg["max_chars_por_archivo"]),
                            extraer_imagenes=True,
                            max_hojas_pdf=max_hojas_pdf,
                            forzar_render_paginas=True,
                        )
                        if ent_rast.tiene_contenido:
                            ent_aud = ent_rast
                            imgs_aud = ent_rast.obtener_imagenes_limitadas(max_imagenes)
                    cp_aud, imgs_b64_aud = _preparar_contenido_y_imgs(ent_aud, imgs_aud)
                    ctx_aud_prompt = (
                        f"En una evaluación preliminar se asignó {nota_p1:.2f}/{nota_max_v:.2f}. "
                        "Revisa de cero cada archivo y cada captura adjunta con calma para verificar "
                        "que no se haya pasado por alto ninguna evidencia real ni exigido requisitos "
                        "que no figuren en el enunciado. Si realmente falta trabajo, mantén una nota justa; "
                        "si las evidencias demuestran que cumplió la práctica, corrige la nota al alza."
                    )
                    try:
                        eval_p2 = cliente.evaluar_entrega(
                            nombre_alumno=ent_aud.nombre_alumno,
                            modulo=cfg["modulo"],
                            titulo_ejercicio=cfg["titulo_ejercicio"],
                            enunciado=cfg["enunciado"],
                            rubrica=cfg["rubrica"],
                            contenido_entrega=cp_aud,
                            nota_maxima=nota_max_v,
                            instrucciones_extra=instrucciones_completas,
                            imagenes_base64=imgs_b64_aud,
                            think_override=True,
                            num_ctx_override=int(cfg.get("num_ctx") or DEFAULT_OLLAMA_NUM_CTX),
                            contexto_auditoria=ctx_aud_prompt,
                        )
                        evaluacion = eval_p2
                        nota_p2 = eval_p2.calificacion_final
                        diff = round(nota_p2 - nota_p1, 2)
                        auditoria_info = {
                            "nota_primera_pasada": nota_p1,
                            "nota_segunda_pasada": nota_p2,
                            "diferencia": diff,
                        }
                        estado_revision = "REVISAR"
                        if abs(diff) >= 1.5:
                            motivo_revision = (
                                f"Discrepancia corregida en 2ª pasada ({nota_p1:.2f} -> {nota_p2:.2f})"
                            )
                        else:
                            motivo_revision = (
                                f"Suspenso/caso dudoso contrastado en 2ª pasada ({nota_p1:.2f} -> {nota_p2:.2f})"
                            )
                    except Exception as exc_aud:
                        print(f"    [AVISO] Fallo en 2ª pasada de auditoría: {exc_aud}", file=sys.stderr)
                        estado_revision = "REVISAR"
                        motivo_revision = f"Suspenso preliminar ({nota_p1:.2f}); fallo en auditoría automática"

                if not alerta_inyeccion:
                    for asp in getattr(evaluacion, "aspectos_a_mejorar", []) or []:
                        if _RE_MENCION_INYECCION_ASPECTOS.search(str(asp)):
                            alerta_inyeccion = "mención de intento de manipulación en evaluación"
                            break
                if alerta_inyeccion:
                    estado_revision = "REVISION_MANUAL"
                    motivo_iny = f"Posible intento de prompt injection ({alerta_inyeccion})"
                    motivo_revision = (
                        f"{motivo_iny}; {motivo_revision}" if motivo_revision else motivo_iny
                    )

            archivos_nombres = [a.ruta_relativa for a in entrega.archivos]
            if not archivos_nombres and imgs_seleccionadas:
                archivos_nombres = ["Capturas de pantalla adjuntas"]
            ahora = datetime.now()
            generar_informe_pdf(
                ruta_salida=ruta_pdf,
                nombre_alumno=entrega.nombre_alumno,
                modulo=cfg["modulo"],
                titulo_ejercicio=cfg["titulo_ejercicio"],
                evaluacion=evaluacion,
                archivos_evaluados=archivos_nombres,
                avisos=entrega.avisos,
                fecha=ahora,
                ras_evaluados=etq_ras,
            )
            texto_plano_alumno = formatear_retroalimentacion_texto_plano(
                nombre_alumno=entrega.nombre_alumno,
                modulo=cfg["modulo"],
                titulo_ejercicio=cfg["titulo_ejercicio"],
                evaluacion=evaluacion,
                avisos=entrega.avisos,
                fecha=ahora,
                incluir_cabecera=False,
            )
            guardar_retroalimentacion_txt(ruta_pdf, texto_plano_alumno)

            if args.pdf_en_carpeta_alumno:
                copia_pdf = carpeta_alumno / nombre_pdf
                copia_pdf.write_bytes(ruta_pdf.read_bytes())

            etiqueta, _, _ = etiqueta_calificacion(
                evaluacion.calificacion_final, evaluacion.calificacion_maxima
            )
            duracion = time.monotonic() - t0
            print(
                f"    -> Nota: {evaluacion.calificacion_final:.2f} / {evaluacion.calificacion_maxima:.2f} "
                f"({etiqueta}) · {duracion:.1f}s",
                flush=True,
            )
            print(f"    -> PDF generado: {ruta_pdf}", flush=True)

            registro = {
                "carpeta_alumno": carpeta_alumno.name,
                "nombre_alumno": entrega.nombre_alumno,
                "modulo": cfg["modulo"],
                "titulo_ejercicio": cfg["titulo_ejercicio"],
                "ras_ids": ras_ids,
                "ras_etiqueta": etq_ras,
                "calificacion_final": evaluacion.calificacion_final,
                "calificacion_maxima": evaluacion.calificacion_maxima,
                "calificacion_cualitativa": etiqueta.title(),
                "estado_revision": estado_revision,
                "motivo_revision": motivo_revision,
                "num_archivos": len(entrega.archivos),
                "num_imagenes": len(imgs_seleccionadas),
                "archivos_evaluados": archivos_nombres,
                "avisos": entrega.avisos,
                "ruta_pdf": str(ruta_pdf),
                "fecha": ahora.isoformat(timespec="seconds"),
                "modelo": cfg["modelo"],
                "perfil": perfil_clave,
                "img_hashes": _hashes_imagenes_entrega(entrega),
                "evaluacion": asdict(evaluacion),
            }
            if auditoria_info is not None:
                registro["auditoria"] = auditoria_info
            if estado_revision:
                print(f"    [{estado_revision}] {motivo_revision}", flush=True)
            registros_por_carpeta[carpeta_alumno.name] = registro
            evaluados_ahora += 1
            registros_ordenados = sorted(
                registros_por_carpeta.values(),
                key=lambda r: str(r.get("nombre_alumno", "")).lower(),
            )
            guardar_resumenes(carpeta_salida, registros_ordenados)
        except Exception as exc:
            errores += 1
            print(f"    [ERROR] Fallo al evaluar a {entrega.nombre_alumno}: {exc}", file=sys.stderr, flush=True)

    registros_finales = sorted(
        registros_por_carpeta.values(),
        key=lambda r: str(r.get("nombre_alumno", "")).lower(),
    )
    if registros_finales:
        ruta_csv, ruta_json = guardar_resumenes(carpeta_salida, registros_finales)
        media = sum(r["calificacion_final"] for r in registros_finales) / len(registros_finales)

        # Análisis privado de similitudes entre entregas del grupo
        res_sim = None
        if not getattr(args, "sin_similitudes", False) and len(entregas_para_similitud) >= 2:
            hashes_extra = {
                str(k): v["img_hashes"]
                for k, v in registros_por_carpeta.items()
                if isinstance(v.get("img_hashes"), dict)
            }
            res_sim = analizar_similitudes_grupo(
                entregas_para_similitud,
                carpeta_salida,
                str(cfg.get("enunciado", "")),
                hashes_imagenes_extra=hashes_extra,
            )

        # Informe ejecutivo de clase para el profesor (HTML + MD)
        ruta_grupo_html, _ = generar_informe_grupo(
            carpeta_salida=carpeta_salida,
            modulo=str(cfg["modulo"]),
            titulo_ejercicio=str(cfg["titulo_ejercicio"]),
            registros=registros_finales,
            vinculo_curricular=vinculo_curricular,
            resultado_similitudes=res_sim,
        )

        # Actualizar cuaderno acumulado LOMLOE por módulo si se indica o si estamos en estructura Modulo/Tarea
        ruta_cuaderno: Path | None = None
        carpeta_mod_cuaderno = (
            Path(args.cuaderno_modulo).resolve()
            if getattr(args, "cuaderno_modulo", None)
            else None
        )
        clave_mod = resolver_clave_modulo(str(cfg["modulo"]))
        if carpeta_mod_cuaderno and clave_mod:
            ruta_cuaderno = actualizar_cuaderno_lomloe_modulo(carpeta_mod_cuaderno, clave_mod)

        ruta_zip_moodle: Path | None = None
        num_zip_moodle = 0
        if args.paquete_moodle:
            ruta_zip_moodle, num_zip_moodle = generar_zip_retroalimentacion_moodle(
                carpeta_salida, registros_finales
            )
        ruta_csv_moodle_out: Path | None = None
        moodle_match = (0, 0)
        if args.csv_moodle:
            try:
                ruta_csv_moodle_out, ok_m, tot_m = rellenar_csv_moodle(
                    Path(args.csv_moodle).resolve(), carpeta_salida, registros_finales
                )
                moodle_match = (ok_m, tot_m)
            except Exception as exc:
                print(f"[AVISO] No se pudo rellenar la hoja CSV de Moodle: {exc}", file=sys.stderr)

        print("\n" + "=" * 68)
        print(
            f"  Evaluación completada: {evaluados_ahora} nuevo(s) / "
            f"{len(registros_finales)} total en resumen ({errores} error/es)"
        )
        print(f"  Nota media del grupo:  {media:.2f} / {cfg['nota_maxima']}")
        if etq_ras:
            print(f"  RAs/CEs 2026-2027:     {etq_ras}")
        print(f"  Resumen CSV:           {ruta_csv}")
        print(f"  Informe clase (HTML):  {ruta_grupo_html}")
        if res_sim is not None:
            print(f"  Alertas similitud:     {res_sim['total_alertas']} (ver alertas_similitud_profesor.md)")
        if ruta_cuaderno is not None:
            print(f"  Cuaderno LOMLOE:       {ruta_cuaderno}")
        if ruta_zip_moodle is not None:
            print(f"  ZIP para Moodle:       {ruta_zip_moodle} ({num_zip_moodle} PDFs)")
        if ruta_csv_moodle_out is not None:
            print(
                f"  Hoja Moodle CSV:       {ruta_csv_moodle_out} "
                f"({moodle_match[0]}/{moodle_match[1]} alumnos emparejados)"
            )
        print("=" * 68)

    return 0 if errores == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
