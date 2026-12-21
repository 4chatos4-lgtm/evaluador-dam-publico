#!/usr/bin/env python3
"""Servidor local o remoto en VPN HTML para el Panel Central del Evaluador DAM.

Sirve `menu_central.html` en `127.0.0.1` (localhost) por defecto —o en una IP
privada con HTTP Basic Auth obligatoria fuera de loopback— y permite lanzar
todas las acciones del proyecto desde el navegador con salida en vivo,
protegido con token CSRF por sesión y lista blanca estricta de acciones.

Uso:
  python panel_web.py              # Arranca en http://127.0.0.1:8765 y abre el navegador
  python panel_web.py --no-browser # Arranca sin abrir navegador automáticamente
  python panel_web.py --puerto 8770
"""

from __future__ import annotations

import argparse
import base64
import csv
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import warnings
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from constantes_dam import escribir_json_atomico, obtener_config_ollama_entorno
from pdf_extractor import pymupdf_disponible

BASE_DIR = Path(__file__).resolve().parent
HTML_PATH = BASE_DIR / "menu_central.html"
MODULOS_CUADERNO = frozenset({"DI", "SGE", "DASP", "IPE", "IPE2", "SI", "SASP"})


def _resolver_rutas_proyecto(base_dir: Path = BASE_DIR) -> dict[str, Path]:
    """Localiza las carpetas reales del proyecto tanto en Windows como en Linux/WSL."""
    padre = base_dir.parent
    moodle_dir = padre / "evaluaciones_moodle"
    sdas_dir = padre / "SdAs_Repaso_Ampliacion"
    mortadelo_dir = padre / "primero" / "si" / "EJERCICIOS_LINUX" / "Mortadelo_y_filemon"
    prog_dir = padre / "PROGRAMACIONES 2026-2027"

    # Si se ejecuta desde otra ubicación, permitir indicar una carpeta raíz de datos por entorno
    data_env = os.environ.get("EVALUADOR_DAM_DATA_DIR", "").strip()
    alt_root = Path(data_env) if data_env else None
    if not moodle_dir.is_dir() and alt_root and (alt_root / "evaluaciones_moodle").is_dir():
        moodle_dir = alt_root / "evaluaciones_moodle"
        sdas_dir = alt_root / "SdAs_Repaso_Ampliacion"
        mortadelo_dir = alt_root / "primero" / "si" / "EJERCICIOS_LINUX" / "Mortadelo_y_filemon"
        prog_dir = alt_root / "PROGRAMACIONES 2026-2027"

    return {
        "codigo": base_dir,
        "moodle": moodle_dir,
        "sdas": sdas_dir,
        "mortadelo": mortadelo_dir,
        "programaciones": prog_dir,
    }


def _leer_cfg_moodle(base_dir: Path) -> dict[str, Any]:
    candidatos = [base_dir / "config_moodle.json"]
    data_env = os.environ.get("EVALUADOR_DAM_DATA_DIR", "").strip()
    if data_env:
        candidatos.append(Path(data_env) / "evaluador-dam" / "config_moodle.json")
    for cand in candidatos:
        if cand.is_file():
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return {}


def _comprobar_ollama(
    base_url: str = "http://127.0.0.1:11434",
    modelo_esperado: str = "",
) -> dict[str, Any]:
    env_ollama = obtener_config_ollama_entorno()
    objetivo = (modelo_esperado or env_ollama["modelo"]).strip()
    urls = [base_url.rstrip("/")]
    # En Windows, localhost puede intentar IPv6 (::1) y agotar timeout antes de IPv4;
    # 0.0.0.0 / [::] son direcciones de escucha, no válidas como destino cliente.
    for cand_norm in list(urls):
        if "://0.0.0.0" in cand_norm or "://[::]" in cand_norm or "://localhost" in cand_norm:
            v4 = (
                cand_norm.replace("://0.0.0.0", "://127.0.0.1")
                .replace("://[::]", "://127.0.0.1")
                .replace("://localhost", "://127.0.0.1")
            )
            if v4 == "http://127.0.0.1":
                v4 = "http://127.0.0.1:11434"
            if v4 not in urls:
                urls.insert(0, v4)
    if os.name != "nt":
        try:
            out = subprocess.check_output(["ip", "route"], text=True, timeout=2)
            for ln in out.splitlines():
                if ln.startswith("default via "):
                    gw = f"http://{ln.split()[2]}:11434"
                    if gw not in urls:
                        urls.append(gw)
        except Exception:
            pass

    for url in urls:
        try:
            req = urllib.request.Request(f"{url}/api/tags", method="GET")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                modelos = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                tiene_obj = any(
                    m == objetivo or (":" not in objetivo and m == f"{objetivo}:latest")
                    for m in modelos
                )
                detalle = f"{len(modelos)} modelo(s) · {objetivo} {'OK' if tiene_obj else 'no encontrado'}"
                return {"ok": True, "url": url, "modelos": modelos, "modelo": objetivo, "detalle": detalle}
        except Exception:
            continue
    return {"ok": False, "url": base_url, "modelos": [], "modelo": objetivo, "detalle": "Ollama no responde en puerto 11434"}


def _recopilar_estado(base_dir: Path = BASE_DIR) -> dict[str, Any]:
    rutas = _resolver_rutas_proyecto(base_dir)
    cfg_m = _leer_cfg_moodle(base_dir)
    env_ollama = obtener_config_ollama_entorno()
    modelo_act = env_ollama["modelo"] if env_ollama["modelo_env"] else str(cfg_m.get("modelo") or env_ollama["modelo"])
    url_act = env_ollama["ollama_url"] if env_ollama["ollama_url_env"] else str(cfg_m.get("ollama_url") or env_ollama["ollama_url"])
    ollama = _comprobar_ollama(url_act, modelo_act)

    # Estado Moodle
    estado_path = base_dir / "estado_moodle.json"
    data_env = os.environ.get("EVALUADOR_DAM_DATA_DIR", "").strip()
    if not estado_path.is_file() and data_env:
        alt = Path(data_env) / "evaluador-dam" / "estado_moodle.json"
        if alt.is_file():
            estado_path = alt

    tareas_moodle: list[dict[str, Any]] = []
    ultima_ej = ""
    if estado_path.is_file():
        try:
            raw = json.loads(estado_path.read_text(encoding="utf-8"))
            for k, v in (raw.get("tareas", {}) or {}).items():
                m_id = re.search(r"(\d+)$", str(k))
                id_num = m_id.group(1) if m_id else str(k)
                u = str(v.get("ultima_ejecucion", ""))
                if u > ultima_ej:
                    ultima_ej = u
                tareas_moodle.append(
                    {
                        "clave": k,
                        "id_num": id_num,
                        "modulo": str(v.get("carpeta_modulo") or v.get("modulo") or "").upper(),
                        "nombre": str(v.get("nombre_tarea") or k),
                        "completada": bool(v.get("completada")),
                        "num_entregas": int(v.get("num_entregas") or 0),
                    }
                )
        except Exception:
            pass
    tareas_moodle.sort(key=lambda x: (x["modulo"], x["nombre"].lower()))
    completadas = sum(1 for t in tareas_moodle if t["completada"])

    # Tareas locales disponibles para inspeccionar, editar rúbrica o generar SdA
    tareas_locales: list[dict[str, Any]] = []
    if rutas["moodle"].is_dir():
        for mod_dir in sorted(p for p in rutas["moodle"].iterdir() if p.is_dir() and not p.name.startswith(".")):
            for tdir in sorted(p for p in mod_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                if (tdir / "entregas").is_dir() or (tdir / "informes_evaluacion").is_dir():
                    tareas_locales.append(
                        {
                            "modulo": mod_dir.name,
                            "nombre": tdir.name,
                            "ruta": str(tdir),
                            "tiene_rubrica": (tdir / "rubrica_tarea.json").is_file(),
                        }
                    )
    if rutas["mortadelo"].is_dir():
        tareas_locales.append(
            {
                "modulo": "SI",
                "nombre": "Mortadelo_y_filemon",
                "ruta": str(rutas["mortadelo"]),
                "tiene_rubrica": (rutas["mortadelo"] / "rubrica_tarea.json").is_file(),
            }
        )

    # Recopilar alumnos marcados REVISION_MANUAL o REVISAR en las tareas locales
    alertas_revision: list[dict[str, Any]] = []
    for tinfo in tareas_locales:
        res_json = Path(tinfo["ruta"]) / "informes_evaluacion" / "resumen_evaluaciones.json"
        if not res_json.is_file():
            continue
        try:
            datos_res = json.loads(res_json.read_text(encoding="utf-8"))
            if not isinstance(datos_res, list):
                continue
            for reg in datos_res:
                if not isinstance(reg, dict):
                    continue
                est_rev = str(reg.get("estado_revision") or "").strip().upper()
                if est_rev in ("REVISION_MANUAL", "REVISAR"):
                    alertas_revision.append(
                        {
                            "modulo": tinfo["modulo"],
                            "tarea": tinfo["nombre"],
                            "ruta_tarea": tinfo["ruta"],
                            "carpeta_alumno": str(reg.get("carpeta_alumno") or ""),
                            "nombre_alumno": str(reg.get("nombre_alumno") or ""),
                            "nota": float(reg.get("calificacion_final", 0.0)),
                            "nota_maxima": float(reg.get("calificacion_maxima", 10.0)),
                            "estado_revision": est_rev,
                            "motivo_revision": str(reg.get("motivo_revision") or ""),
                        }
                    )
        except Exception:
            continue
    alertas_revision.sort(
        key=lambda a: (0 if a["estado_revision"] == "REVISION_MANUAL" else 1, a["modulo"], a["tarea"], a["nombre_alumno"].lower())
    )

    tiene_fitz = pymupdf_disponible()

    # SdAs
    sdas_docx = [
        p
        for p in (rutas["sdas"].rglob("SdA_*.docx") if rutas["sdas"].is_dir() else [])
        if not p.name.endswith("_Bandura.docx")
    ]

    # Programaciones
    prog_json = base_dir / "programaciones_dam.json"
    num_mods = 0
    num_ras = 0
    if prog_json.is_file():
        try:
            pdata = json.loads(prog_json.read_text(encoding="utf-8"))
            mods = pdata.get("modulos", {}) or {}
            num_mods = len(mods)
            num_ras = sum(len(m.get("ras", []) or []) for m in mods.values())
        except Exception:
            pass

    centro = str(cfg_m.get("centro") or os.environ.get("EVALUADOR_DAM_CENTRO") or "").strip()
    moodle_raw = str(cfg_m.get("moodle_url") or "").strip().rstrip("/")
    moodle_url = "" if (not moodle_raw or "moodle.ejemplo.es" in moodle_raw.lower()) else moodle_raw
    drive_root_id = str(cfg_m.get("drive_root_folder_id") or os.environ.get("EVALUADOR_DRIVE_ROOT_ID") or "").strip()
    drive_sdas_id = str(cfg_m.get("drive_sdas_folder_id") or os.environ.get("EVALUADOR_DRIVE_SDAS_ID") or "").strip()
    github_url = str(
        cfg_m.get("github_url")
        or os.environ.get("EVALUADOR_GITHUB_URL")
        or "https://github.com/4chatos4-lgtm/evaluador-dam-publico"
    ).strip()

    return {
        "enlaces": {
            "centro": centro,
            "moodle_url": moodle_url,
            "drive_root_url": f"https://drive.google.com/drive/folders/{drive_root_id}" if drive_root_id else "",
            "drive_sdas_url": f"https://drive.google.com/drive/folders/{drive_sdas_id}" if drive_sdas_id else "",
            "github_url": github_url,
        },
        "ollama": ollama,
        "pdf_motor": {
            "pymupdf": tiene_fitz,
            "detalle": "PyMuPDF (fitz) · modo mixto" if tiene_fitz else "Python puro (pip install pymupdf)",
        },
        "alertas_revision": alertas_revision,
        "moodle": {
            "total": len(tareas_moodle),
            "completadas": completadas,
            "ultima_ejecucion": ultima_ej.replace("T", " "),
            "tareas": tareas_moodle,
        },
        "tareas_locales": tareas_locales,
        "sdas": {
            "total": len(sdas_docx),
            "carpeta": str(rutas["sdas"]) if rutas["sdas"].is_dir() else "",
        },
        "programaciones": {
            "modulos": num_mods,
            "ras": num_ras,
        },
    }


@dataclass
class Job:
    """Representa un proceso lanzado desde el Panel Central con su salida acumulada en vivo."""

    job_id: str
    comando_visible: str
    en_curso: bool = True
    returncode: int | None = None
    inicio: float = field(default_factory=time.monotonic)
    fin: float | None = None
    lineas: list[str] = field(default_factory=list)
    proc: subprocess.Popen[str] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def agregar(self, texto: str) -> None:
        with self.lock:
            self.lineas.append(texto)
            if len(self.lineas) > 4000:
                self.lineas = self.lineas[-3000:]

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            dur = round((self.fin or time.monotonic()) - self.inicio, 1)
            return {
                "job_id": self.job_id,
                "comando": self.comando_visible,
                "en_curso": self.en_curso,
                "returncode": self.returncode,
                "duracion": dur,
                "salida": "".join(self.lineas),
            }


class GestorTrabajos:
    """Administra el ciclo de vida (inicio, consulta y detención) de subprocesos del Panel HTML."""

    def __init__(self, base_dir: Path = BASE_DIR) -> None:
        self.base_dir = base_dir
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def iniciar(self, cmd: list[str], cwd: Path | None = None, etiqueta: str = "") -> Job:
        job_id = secrets.token_hex(6)
        visible = etiqueta or " ".join(cmd)
        job = Job(job_id=job_id, comando_visible=visible)
        with self._lock:
            self.jobs[job_id] = job

        def _runner() -> None:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(cwd or self.base_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                )
                job.proc = proc
                assert proc.stdout is not None
                for ln in proc.stdout:
                    job.agregar(ln)
                rc = proc.wait()
                job.returncode = rc
            except Exception as exc:
                job.agregar(f"\n[ERROR] No se pudo ejecutar el comando: {exc}\n")
                job.returncode = 1
            finally:
                job.en_curso = False
                job.fin = time.monotonic()

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        return job

    def obtener(self, job_id: str) -> Job | None:
        with self._lock:
            return self.jobs.get(job_id)

    def detener(self, job_id: str) -> bool:
        job = self.obtener(job_id)
        if not job or not job.proc or not job.en_curso:
            return False
        try:
            job.proc.terminate()
            job.agregar("\n[AVISO] Proceso detenido por el usuario.\n")
            return True
        except Exception:
            return False


def _validar_ruta_dentro(ruta_str: str, permitidas: list[Path]) -> Path | None:
    if not ruta_str:
        return None
    try:
        cand = Path(ruta_str).resolve()
    except Exception:
        return None
    for base in permitidas:
        try:
            b = base.resolve()
            if cand == b or b in cand.parents:
                return cand
        except Exception:
            continue
    return None


def _construir_accion(
    accion: str,
    params: dict[str, Any],
    base_dir: Path,
) -> tuple[list[str] | None, Path | None, str, str | None]:
    """Valida una acción de la lista blanca y devuelve (cmd, cwd, etiqueta, mensaje_inmediato)."""
    rutas = _resolver_rutas_proyecto(base_dir)
    py = sys.executable

    perfil = str(params.get("perfil", "")).strip().lower()
    if perfil not in ("", "rapido", "profundo"):
        raise ValueError("Perfil no válido (usa 'rapido' o 'profundo').")

    if accion == "moodle_listar":
        return [py, str(base_dir / "moodle_auto.py"), "--listar-pendientes"], base_dir, "moodle_auto.py --listar-pendientes", None

    if accion == "moodle_evaluar":
        cmd = [py, str(base_dir / "moodle_auto.py")]
        if perfil:
            cmd.extend(["--perfil", perfil])
        etq = f"moodle_auto.py (perfil: {perfil or 'rapido'})"
        return cmd, base_dir, etq, None

    if accion == "moodle_solo_descargar":
        return [py, str(base_dir / "moodle_auto.py"), "--solo-descargar"], base_dir, "moodle_auto.py --solo-descargar", None

    if accion == "moodle_tarea":
        tid = str(params.get("tarea_id", "")).strip()
        if not re.fullmatch(r"\d{1,10}", tid):
            raise ValueError("El ID de tarea debe ser un número entero.")
        cmd = [py, str(base_dir / "moodle_auto.py"), "--tarea", tid]
        if perfil:
            cmd.extend(["--perfil", perfil])
        if params.get("incluir_antiguas"):
            cmd.append("--incluir-antiguas")
        if params.get("forzar"):
            cmd.append("--forzar")
        return cmd, base_dir, " ".join(cmd[1:]), None

    if accion == "evaluar_mortadelo":
        mdir = rutas["mortadelo"]
        if not mdir.is_dir():
            raise ValueError(f"No se encontró la carpeta Mortadelo_y_filemon en {mdir}")
        eval_dir = mdir / "evaluador"
        cfg_m = eval_dir / "config_mortadelo_filemon.json"
        cmd = [
            py,
            str(base_dir / "evaluador.py"),
            "--config",
            str(cfg_m),
            "--entregas",
            str(mdir / "ejerciciosLinux-main"),
            "--salida",
            str(mdir / "informes_evaluacion"),
            "--omitir-existentes",
        ]
        if perfil:
            cmd.extend(["--perfil", perfil])
        return cmd, base_dir, "evaluador.py (Mortadelo y Filemón)", None

    if accion == "reevaluar_alumno":
        cand = _validar_ruta_dentro(str(params.get("ruta_tarea", "")), [rutas["moodle"], rutas["mortadelo"]])
        if cand is None or not cand.is_dir():
            raise ValueError("Ruta de tarea no válida para reevaluar alumno.")
        alumno = str(params.get("carpeta_alumno") or params.get("nombre_alumno") or "").strip()
        if (
            not alumno
            or len(alumno) > 180
            or alumno.startswith("-")
            or ".." in alumno
            or any(c in alumno for c in ("/", "\\", "\n", "\r", "\x00"))
        ):
            raise ValueError("Identificador de alumno no válido.")
        ent = cand / "entregas"
        if not ent.is_dir() and (cand / "ejerciciosLinux-main").is_dir():
            ent = cand / "ejerciciosLinux-main"
        if not ent.is_dir():
            raise ValueError(f"No se encontró carpeta de entregas dentro de {cand.name}.")
        salida = cand / "informes_evaluacion"
        cfg_m = _leer_cfg_moodle(base_dir)
        cmd = [
            py,
            str(base_dir / "evaluador.py"),
            "--entregas",
            str(ent),
            "--salida",
            str(salida),
            "--solo",
            alumno,
            "--paquete-moodle",
        ]
        config_local = cand / "config_practica.json"
        if not config_local.is_file() and (cand / "evaluador" / "config_mortadelo_filemon.json").is_file():
            config_local = cand / "evaluador" / "config_mortadelo_filemon.json"
        if config_local.is_file():
            cmd.extend(["--config", str(config_local)])
        else:
            mod_clave = "si" if cand == rutas["mortadelo"].resolve() else cand.parent.name.strip().lower()
            if not re.fullmatch(r"[a-z0-9_]+", mod_clave):
                raise ValueError("Clave de módulo no válida.")
            plantillas_dir = (base_dir / "plantillas_dam").resolve()
            tpl_path = (plantillas_dir / f"{mod_clave}.json").resolve()
            if not tpl_path.is_relative_to(plantillas_dir):
                raise ValueError("Ruta de plantilla fuera de plantillas_dam.")
            cmd.extend(["--plantilla", mod_clave])
            enun = cand / "enunciado.md"
            if enun.is_file():
                cmd.extend(["--enunciado", str(enun)])
            cmd.extend(["--rubrica-tarea", str(cand / "rubrica_tarea.json")])
            if cand.parent.is_dir() and cand.parent.name.upper() in MODULOS_CUADERNO:
                cmd.extend(["--cuaderno-modulo", str(cand.parent)])
        if perfil:
            cmd.extend(["--perfil", perfil])
        modelo_usar = str(cfg_m.get("modelo") or "").strip()
        if perfil == "profundo" and str(cfg_m.get("modelo_profundo") or "").strip():
            modelo_usar = str(cfg_m["modelo_profundo"]).strip()
        if modelo_usar and not config_local.is_file():
            cmd.extend(["--modelo", modelo_usar])
        if cfg_m.get("ollama_url"):
            cmd.extend(["--ollama-url", str(cfg_m["ollama_url"])])
        return cmd, base_dir, f"evaluador.py --solo {alumno} ({cand.name})", None

    if accion == "inspeccionar_tarea":
        cand = _validar_ruta_dentro(str(params.get("ruta", "")), [rutas["moodle"], rutas["mortadelo"]])
        if cand is None or not cand.is_dir():
            raise ValueError("Ruta de tarea no válida o fuera de las carpetas del proyecto.")
        ent = cand / "entregas"
        if not ent.is_dir() and (cand / "ejerciciosLinux-main").is_dir():
            ent = cand / "ejerciciosLinux-main"
        if not ent.is_dir():
            raise ValueError(f"No se encontró subcarpeta de entregas dentro de {cand.name}.")
        cmd = [py, str(base_dir / "evaluador.py"), "--entregas", str(ent), "--inspeccionar"]
        return cmd, base_dir, f"evaluador.py --inspeccionar ({cand.name})", None

    if accion == "generar_sdas":
        cmd = [
            py,
            str(base_dir / "generador_sda.py"),
            "--moodle-dir",
            str(rutas["moodle"]),
            "--salida",
            str(rutas["sdas"]),
        ]
        if rutas["mortadelo"].is_dir():
            cmd.extend(["--mortadelo-dir", str(rutas["mortadelo"])])
        return cmd, base_dir, "generador_sda.py (todas las SdAs · Bandura)", None

    if accion == "generar_sda_una":
        cand = _validar_ruta_dentro(str(params.get("ruta", "")), [rutas["moodle"], rutas["mortadelo"]])
        if cand is None or not cand.is_dir():
            raise ValueError("Ruta de tarea no válida para generar SdA.")
        mod_hint = "SI" if cand == rutas["mortadelo"].resolve() else cand.parent.name
        cmd = [
            py,
            str(base_dir / "generador_sda.py"),
            "--tarea",
            str(cand),
            "--modulo",
            mod_hint,
            "--salida",
            str(rutas["sdas"]),
        ]
        return cmd, base_dir, f"generador_sda.py --tarea {cand.name}", None

    if accion == "reindexar_programaciones":
        cmd = [py, str(base_dir / "programaciones.py"), "--reindexar"]
        if rutas["programaciones"].is_dir():
            cmd.extend(["--carpeta", str(rutas["programaciones"])])
        return cmd, base_dir, "programaciones.py --reindexar", None

    if accion == "subir_drive":
        script_drive = base_dir / "sincronizar_drive.py"
        if shutil.which("gdrive"):
            return [py, str(script_drive)], base_dir, "sincronizar_drive.py (Google Drive)", None
        msg = (
            "El CLI 'gdrive' no está en el PATH de este entorno.\n"
            "Instala y autentica 'gdrive', y configura 'drive_root_folder_id' y "
            "'drive_informes_folder_id' en config_moodle.json (o las variables "
            "EVALUADOR_DRIVE_ROOT_ID / EVALUADOR_DRIVE_INFORMES_ID)."
        )
        return None, None, "subir_drive", msg

    if accion == "tarea_estado":
        if os.name == "nt":
            return (
                ["powershell", "-NoProfile", "-Command", "Get-ScheduledTaskInfo -TaskName 'EvaluadorDAM_Moodle' | Format-List"],
                base_dir,
                "Get-ScheduledTaskInfo EvaluadorDAM_Moodle",
                None,
            )
        return None, None, "tarea_estado", "La consulta de tareas programadas de Windows debe ejecutarse abriendo el panel en Windows (Abrir_Panel_DAM.bat)."

    if accion == "tarea_lanzar":
        if os.name == "nt":
            return (
                ["powershell", "-NoProfile", "-Command", "Start-ScheduledTask -TaskName 'EvaluadorDAM_Moodle'; Start-Sleep -Seconds 2; Get-ScheduledTaskInfo -TaskName 'EvaluadorDAM_Moodle' | Format-List"],
                base_dir,
                "Start-ScheduledTask EvaluadorDAM_Moodle",
                None,
            )
        return None, None, "tarea_lanzar", "Start-ScheduledTask solo está disponible cuando abres el panel desde Windows (Abrir_Panel_DAM.bat)."

    if accion == "tarea_programar":
        hora = str(params.get("hora", "")).strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora):
            raise ValueError("Hora no válida. Usa formato HH:MM (ej. 23:00).")
        if os.name != "nt":
            return None, None, "tarea_programar", "Programar la tarea de Windows requiere abrir el panel desde Windows (Abrir_Panel_DAM.bat)."
        return [py, str(base_dir / "programar_tarea_windows.py"), "--hora", hora], base_dir, f"programar_tarea_windows.py --hora {hora}", None

    if accion == "probar_ollama":
        cfg_m = _leer_cfg_moodle(base_dir)
        env_ollama = obtener_config_ollama_entorno()
        url_ol = env_ollama["ollama_url"] if env_ollama["ollama_url_env"] else str(cfg_m.get("ollama_url") or env_ollama["ollama_url"])
        mod_ol = env_ollama["modelo"] if env_ollama["modelo_env"] else str(cfg_m.get("modelo") or env_ollama["modelo"])
        return (
            [
                py,
                str(base_dir / "smoke_test_ollama.py"),
                "--ollama-url",
                url_ol,
                "--modelo",
                mod_ol,
                "--solo-verificar",
            ],
            base_dir,
            f"smoke_test_ollama.py --solo-verificar ({mod_ol} @ {url_ol})",
            None,
        )

    if accion == "despertar_gpu":
        cfg_m = _leer_cfg_moodle(base_dir)
        mac = str(cfg_m.get("wol_mac") or "").strip()
        if not mac:
            msg = (
                "No hay ninguna dirección MAC configurada en config_moodle.json ('wol_mac').\n"
                "Para activar Wake-on-LAN hacia tu PC con RTX 3060, añade en config_moodle.json:\n"
                '  "wol_mac": "AA:BB:CC:DD:EE:FF",\n'
                '  "ollama_url": "http://192.168.1.XX:11434"\n'
                "Consulta GUIA_SERVIDOR_OPTIPLEX_7050.md para los pasos completos."
            )
            return None, None, "Wake-on-LAN (GPU)", msg
        url_ol = str(cfg_m.get("ollama_url") or "http://localhost:11434")
        bcast = str(cfg_m.get("wol_broadcast") or "255.255.255.255")
        espera = str(int(cfg_m.get("wol_espera_segundos") or 120))
        return (
            [py, str(base_dir / "wol_gpu.py"), "--mac", mac, "--ollama-url", url_ol, "--broadcast", bcast, "--espera", espera],
            base_dir,
            f"wol_gpu.py -> {mac} ({url_ol})",
            None,
        )

    if accion == "ejecutar_tests":
        return [py, str(base_dir / "test_evaluador.py")], base_dir, "test_evaluador.py", None

    if accion == "abrir_gui":
        subprocess.Popen([py, str(base_dir / "lanzador_gui.py")], cwd=str(base_dir))
        return None, None, "lanzador_gui.py", "Interfaz gráfica 'Evaluador DAM' lanzada en una ventana nueva."

    if accion == "abrir_carpeta":
        clave_c = str(params.get("carpeta", "")).strip()
        destino = rutas.get(clave_c)
        if destino is None or not destino.is_dir():
            raise ValueError(f"Carpeta no disponible: {clave_c}")
        if os.name == "nt":
            os.startfile(str(destino))  # type: ignore[attr-defined]
            return None, None, f"Explorador -> {destino}", f"Carpeta abierta en el Explorador de Windows:\n{destino}"
        return None, None, f"Ruta -> {destino}", f"Ruta local de la carpeta:\n{destino}"

    raise ValueError(f"Acción no reconocida: {accion}")


def _leer_o_plantilla_rubrica(ruta_tarea_str: str, base_dir: Path) -> dict[str, Any]:
    rutas = _resolver_rutas_proyecto(base_dir)
    cand = _validar_ruta_dentro(ruta_tarea_str, [rutas["moodle"], rutas["mortadelo"]])
    if cand is None or not cand.is_dir():
        raise ValueError("Ruta de tarea no válida o fuera del proyecto.")
    ruta_ficha = cand / "rubrica_tarea.json"
    if ruta_ficha.is_file():
        return {
            "existe": True,
            "ruta": str(ruta_ficha),
            "contenido": ruta_ficha.read_text(encoding="utf-8"),
        }
    mod_clave = "si" if cand == rutas["mortadelo"].resolve() else cand.parent.name.strip().lower()
    if not re.fullmatch(r"[a-z0-9_]+", mod_clave):
        raise ValueError("Clave de módulo no válida.")
    plantillas_dir = (base_dir / "plantillas_dam").resolve()
    tpl_path = (plantillas_dir / f"{mod_clave}.json").resolve()
    if not tpl_path.is_relative_to(plantillas_dir):
        raise ValueError("Ruta de plantilla fuera de plantillas_dam.")
    rubrica_base = []
    modulo_lbl = mod_clave.upper()
    if tpl_path.is_file():
        try:
            tdata = json.loads(tpl_path.read_text(encoding="utf-8"))
            rubrica_base = tdata.get("rubrica", [])
            modulo_lbl = str(tdata.get("modulo") or modulo_lbl)
        except Exception:
            pass
    borrador = {
        "version": 1,
        "modulo": modulo_lbl,
        "titulo_ejercicio": cand.name,
        "nota_maxima": 10.0,
        "modalidad": "practica_erp_sistema",
        "exige_codigo": False,
        "resumen_enunciado": "",
        "rubrica": rubrica_base,
        "checklist_enunciado": [],
        "instrucciones_especificas": "",
    }
    return {
        "existe": False,
        "ruta": str(ruta_ficha),
        "contenido": json.dumps(borrador, ensure_ascii=False, indent=2),
    }


def _guardar_rubrica_tarea(ruta_tarea_str: str, contenido_json: str, base_dir: Path) -> dict[str, Any]:
    rutas = _resolver_rutas_proyecto(base_dir)
    cand = _validar_ruta_dentro(ruta_tarea_str, [rutas["moodle"], rutas["mortadelo"]])
    if cand is None or not cand.is_dir():
        raise ValueError("Ruta de tarea no válida o fuera del proyecto.")
    try:
        datos = json.loads(contenido_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON no válido: {exc}") from exc
    if not isinstance(datos, dict) or not isinstance(datos.get("rubrica"), list) or not datos["rubrica"]:
        raise ValueError("El JSON debe ser un objeto con una lista no vacía en 'rubrica'.")
    for c in datos["rubrica"]:
        if not isinstance(c, dict) or not str(c.get("nombre", "")).strip():
            raise ValueError("Cada criterio de 'rubrica' debe tener 'nombre' y 'peso'.")
    ruta_ficha = cand / "rubrica_tarea.json"
    escribir_json_atomico(ruta_ficha, datos)
    return {"ok": True, "ruta": str(ruta_ficha)}


def _leer_documento(tipo: str, modulo: str, base_dir: Path) -> dict[str, Any]:
    rutas = _resolver_rutas_proyecto(base_dir)
    if tipo == "log_moodle":
        p = base_dir / "moodle_auto.log"
        data_env = os.environ.get("EVALUADOR_DAM_DATA_DIR", "").strip()
        if not p.is_file() and data_env:
            alt = Path(data_env) / "evaluador-dam" / "moodle_auto.log"
            if alt.is_file():
                p = alt
        if not p.is_file():
            raise FileNotFoundError("Todavía no existe moodle_auto.log.")
        return {"formato": "texto", "contenido": p.read_text(encoding="utf-8", errors="replace")[-40000:]}

    if tipo == "indice_sdas":
        p = rutas["sdas"] / "INDICE_SDAs_2026-2027.md"
        if not p.is_file():
            raise FileNotFoundError("Aún no existe INDICE_SDAs_2026-2027.md. Pulsa 'Generar todas las SdAs'.")
        return {"formato": "texto", "contenido": p.read_text(encoding="utf-8", errors="replace")}

    if tipo == "cuaderno":
        mod = modulo.strip().upper()
        if mod not in MODULOS_CUADERNO:
            raise ValueError("Módulo no válido para cuaderno LOMLOE.")
        p = rutas["moodle"] / mod / f"cuaderno_LOMLOE_{mod}.csv"
        if not p.is_file():
            raise FileNotFoundError(f"No existe aún cuaderno_LOMLOE_{mod}.csv en {p.parent}.")
        raw = p.read_text(encoding="utf-8-sig", errors="replace")
        delim = ";" if raw.splitlines()[0].count(";") >= raw.splitlines()[0].count(",") else ","
        filas = list(csv.reader(raw.splitlines(), delimiter=delim))
        if not filas:
            return {"formato": "texto", "contenido": "(Cuaderno vacío)"}
        return {"formato": "tabla", "cabeceras": filas[0], "filas": filas[1:]}

    raise ValueError("Tipo de documento no soportado.")


def _es_ip_tailscale(host: str) -> bool:
    """Indica si ``host`` es una dirección IPv4 del rango Tailscale (``100.64.0.0/10``).

    Args:
        host: Dirección IP o nombre de host a comprobar.

    Returns:
        ``True`` si pertenece a ``100.64.0.0/10``, ``False`` en caso contrario.
    """
    try:
        ip = ipaddress.ip_address(host.strip().strip("[]"))
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10")


def crear_servidor(
    host: str = "127.0.0.1",
    puerto: int = 8765,
    base_dir: Path = BASE_DIR,
    auth_usuario: str = "",
    auth_password: str = "",
    permitir_http_lan: bool = False,
) -> tuple[ThreadingHTTPServer, str]:
    """Crea y configura el servidor HTTP del Panel Central con CSRF y Basic Auth opcional.

    Args:
        host: Dirección IP de escucha (loopback o IP privada de VPN como Tailscale).
        puerto: Puerto TCP donde enlazar el servidor (0 para puerto efímero).
        base_dir: Directorio raíz del proyecto evaluador.
        auth_usuario: Usuario HTTP Basic Auth (obligatorio fuera de loopback).
        auth_password: Contraseña HTTP Basic Auth (obligatoria fuera de loopback).
        permitir_http_lan: Permite escuchar HTTP en claro fuera de loopback y
            Tailscale (``100.64.0.0/10``) emitiendo un aviso de seguridad.

    Returns:
        Tupla ``(servidor, token_csrf)``.

    Raises:
        ValueError: Si se intenta escuchar fuera de localhost sin credenciales
            Basic Auth, o fuera de loopback/Tailscale sin ``permitir_http_lan``.
    """
    es_loopback = host in ("127.0.0.1", "localhost", "::1")
    usa_auth = bool(auth_usuario or auth_password)
    if not es_loopback and not (auth_usuario and auth_password):
        raise ValueError(
            "Por seguridad, para escuchar fuera de localhost (p. ej. IP privada de Tailscale) "
            "debes indicar --auth-usuario y la variable de entorno PANEL_DAM_PASSWORD."
        )
    if not es_loopback and not _es_ip_tailscale(host):
        if not permitir_http_lan:
            raise ValueError(
                "Por seguridad, HTTP Basic Auth viajaría en claro fuera de loopback o "
                "Tailscale (100.64.0.0/10). Usa una IP de Tailscale o añade "
                "--permitir-http-lan explícitamente bajo tu responsabilidad."
            )
        aviso_http = (
            f"Escuchando HTTP sin cifrado en {host} (fuera de loopback/Tailscale 100.64.0.0/10). "
            "Las credenciales HTTP Basic Auth viajan en claro."
        )
        warnings.warn(aviso_http, RuntimeWarning, stacklevel=2)
        print(f"[AVISO de seguridad] {aviso_http}", file=sys.stderr)

    token = secrets.token_hex(16)
    gestor = GestorTrabajos(base_dir=base_dir)
    html_path = base_dir / "menu_central.html"
    hosts_permitidos = {"127.0.0.1", "localhost", "::1"} if es_loopback else {host.lower().strip("[]")}
    rate_lock = threading.Lock()
    fallos_auth: dict[str, list[float]] = {}
    auth_max_fallos = 5
    auth_ventana_s = 60.0
    # TODO: extraer el JS inline de menu_central.html a panel.js y usar nonce por sesión en script-src.
    csp_valor = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )

    def _extraer_host_cabecera(valor: str) -> str:
        raw = valor.strip().lower()
        if not raw:
            return ""
        if raw.startswith("["):
            fin = raw.find("]")
            if fin == -1:
                return ""
            return raw[1:fin]
        if raw.count(":") == 1:
            return raw.rsplit(":", 1)[0]
        return raw

    class PanelHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def end_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", csp_valor)
            super().end_headers()

        def _validar_host(self) -> bool:
            hdr_host = self.headers.get("Host", "")
            if not hdr_host:
                return True
            hostname = _extraer_host_cabecera(hdr_host)
            if hostname not in hosts_permitidos:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cabecera Host no permitida."})
                return False
            return True

        def _validar_origen_post(self) -> bool:
            sec_fetch = self.headers.get("Sec-Fetch-Site", "").strip().lower()
            if sec_fetch == "cross-site":
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Petición cross-site rechazada."})
                return False
            origin = self.headers.get("Origin", "").strip()
            if not origin:
                return True
            parsed_o = urllib.parse.urlparse(origin)
            if parsed_o.scheme not in ("http", "https"):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cabecera Origin no permitida."})
                return False
            host_o = (parsed_o.hostname or "").lower()
            if host_o not in hosts_permitidos:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cabecera Origin no permitida."})
                return False
            puerto_srv = self.server.server_address[1]
            puerto_o = parsed_o.port
            if puerto_o is None:
                puerto_o = 443 if parsed_o.scheme == "https" else 80
            if puerto_o != puerto_srv:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Puerto de Origin no permitido."})
                return False
            return True

        def _responder_demasiados_intentos(self, retry_after: int) -> None:
            body = json.dumps(
                {"error": "Demasiados intentos de autenticación fallidos. Reintenta más tarde."},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(HTTPStatus.TOO_MANY_REQUESTS)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Retry-After", str(max(1, retry_after)))
            self.end_headers()
            self.wfile.write(body)

        def _verificar_basic_auth(self) -> bool:
            if not usa_auth:
                return True
            ip_cliente = str(self.client_address[0]) if self.client_address else "desconocida"
            ahora = time.monotonic()
            with rate_lock:
                recientes = [t for t in fallos_auth.get(ip_cliente, []) if (ahora - t) < auth_ventana_s]
                if recientes:
                    fallos_auth[ip_cliente] = recientes
                else:
                    fallos_auth.pop(ip_cliente, None)
                if len(recientes) >= auth_max_fallos:
                    retry_after = int(auth_ventana_s - (ahora - recientes[0])) + 1
                    self._responder_demasiados_intentos(retry_after)
                    return False

            def _registrar_fallo() -> None:
                with rate_lock:
                    lista = [t for t in fallos_auth.get(ip_cliente, []) if (ahora - t) < auth_ventana_s]
                    lista.append(ahora)
                    fallos_auth[ip_cliente] = lista

            hdr = self.headers.get("Authorization", "")
            if not hdr.startswith("Basic "):
                _registrar_fallo()
                self._pedir_auth()
                return False
            try:
                dec = base64.b64decode(hdr[6:].strip()).decode("utf-8")
                usr, pwd = dec.split(":", 1)
            except Exception:
                _registrar_fallo()
                self._pedir_auth()
                return False
            ok_u = hmac.compare_digest(usr.encode("utf-8"), auth_usuario.encode("utf-8"))
            ok_p = hmac.compare_digest(pwd.encode("utf-8"), auth_password.encode("utf-8"))
            if not (ok_u and ok_p):
                _registrar_fallo()
                self._pedir_auth()
                return False
            with rate_lock:
                fallos_auth.pop(ip_cliente, None)
            return True

        def _leer_json_post(self, max_bytes: int) -> dict[str, Any] | None:
            raw_len = self.headers.get("Content-Length", "0").strip()
            try:
                length = int(raw_len)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Cabecera Content-Length inválida."})
                return None
            if length < 0:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Content-Length no puede ser negativo."})
                return None
            if length > max_bytes:
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": f"Payload demasiado grande (máximo {max_bytes} bytes)."},
                )
                return None
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                payload = json.loads(raw)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"JSON inválido: {exc}"})
                return None
            if not isinstance(payload, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "El cuerpo JSON debe ser un objeto."})
                return None
            return payload

        def _pedir_auth(self) -> None:
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("WWW-Authenticate", 'Basic realm="Panel Evaluador DAM"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            body = b"Autenticacion requerida."
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._validar_host():
                return
            if not self._verificar_basic_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in ("/", "/index.html", "/menu_central.html"):
                if not html_path.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Falta menu_central.html")
                    return
                html_txt = html_path.read_text(encoding="utf-8").replace("__PANEL_TOKEN__", token)
                body = html_txt.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/estado":
                self._send_json(HTTPStatus.OK, _recopilar_estado(base_dir))
                return

            if parsed.path == "/api/rubrica":
                qs = urllib.parse.parse_qs(parsed.query)
                ruta_t = (qs.get("ruta") or [""])[0]
                try:
                    self._send_json(HTTPStatus.OK, _leer_o_plantilla_rubrica(ruta_t, base_dir))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if parsed.path == "/api/documento":
                qs = urllib.parse.parse_qs(parsed.query)
                tipo = (qs.get("tipo") or [""])[0]
                modulo = (qs.get("modulo") or [""])[0]
                try:
                    self._send_json(HTTPStatus.OK, _leer_documento(tipo, modulo, base_dir))
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            m_job = re.fullmatch(r"/api/job/([a-f0-9]+)", parsed.path)
            if m_job:
                job = gestor.obtener(m_job.group(1))
                if job is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Trabajo no encontrado"})
                    return
                self._send_json(HTTPStatus.OK, job.snapshot())
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if not self._validar_host():
                return
            if not self._verificar_basic_auth():
                return
            if not self._validar_origen_post():
                return
            if not hmac.compare_digest(self.headers.get("X-Panel-Token", ""), token):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Token de sesión inválido."})
                return

            parsed = urllib.parse.urlparse(self.path)
            m_stop = re.fullmatch(r"/api/job/([a-f0-9]+)/stop", parsed.path)
            if m_stop:
                ok = gestor.detener(m_stop.group(1))
                self._send_json(HTTPStatus.OK, {"detenido": ok})
                return

            if parsed.path == "/api/rubrica":
                payload = self._leer_json_post(262144)
                if payload is None:
                    return
                try:
                    res_g = _guardar_rubrica_tarea(
                        str(payload.get("ruta", "")),
                        str(payload.get("contenido", "")),
                        base_dir,
                    )
                    self._send_json(HTTPStatus.OK, res_g)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"No se pudo guardar: {exc}"})
                return

            if parsed.path == "/api/ejecutar":
                payload = self._leer_json_post(65536)
                if payload is None:
                    return
                try:
                    accion = str(payload.get("accion", "")).strip()
                    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
                    cmd, cwd, etiqueta, inmediato = _construir_accion(accion, params, base_dir)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Petición inválida: {exc}"})
                    return

                if inmediato is not None or cmd is None:
                    self._send_json(
                        HTTPStatus.OK,
                        {"comando": etiqueta, "mensaje_inmediato": inmediato or "Acción completada."},
                    )
                    return

                job = gestor.iniciar(cmd, cwd=cwd, etiqueta=etiqueta)
                self._send_json(HTTPStatus.OK, {"job_id": job.job_id, "comando": job.comando_visible})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    srv = ThreadingHTTPServer((host, puerto), PanelHandler)
    return srv, token


def main() -> int:
    parser = argparse.ArgumentParser(description="Arranca el Panel Central HTML del Evaluador DAM.")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="IP donde escuchar (127.0.0.1 o IP privada Tailscale).")
    parser.add_argument("--puerto", type=int, default=8765, help="Puerto local (por defecto: 8765).")
    parser.add_argument("--auth-usuario", type=str, default=os.environ.get("PANEL_DAM_USER", ""), help="Usuario para acceso remoto (HTTP Basic Auth).")
    parser.add_argument(
        "--permitir-http-lan",
        action="store_true",
        help="Permite escuchar HTTP en claro fuera de loopback y Tailscale (100.64.0.0/10).",
    )
    parser.add_argument("--no-browser", action="store_true", help="No abrir el navegador automáticamente.")
    args = parser.parse_args()

    auth_pwd = os.environ.get("PANEL_DAM_PASSWORD", "")
    puerto = args.puerto
    srv: ThreadingHTTPServer | None = None
    for p_cand in (puerto, puerto + 1, puerto + 2, 0):
        try:
            srv, _ = crear_servidor(
                args.host,
                p_cand,
                BASE_DIR,
                auth_usuario=args.auth_usuario,
                auth_password=auth_pwd,
                permitir_http_lan=args.permitir_http_lan,
            )
            break
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        except OSError:
            continue
    if srv is None:
        print(f"[ERROR] No se pudo abrir un puerto en {args.host}.", file=sys.stderr)
        return 1

    real_port = srv.server_address[1]
    url = f"http://{args.host}:{real_port}/"
    print("=" * 68)
    print("  PANEL CENTRAL HTML · EVALUADOR DAM")
    print("=" * 68)
    print(f"  Dirección local: {url}")
    print("  Deja esta ventana abierta mientras uses el menú en el navegador.")
    print("  Pulsa Ctrl+C para cerrar el servidor.")
    print("=" * 68, flush=True)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor cerrado.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
