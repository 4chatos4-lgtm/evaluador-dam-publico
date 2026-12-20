#!/usr/bin/env python3
"""Sincronización incremental diaria de informes y copias de seguridad a Google Drive.

Usa exclusivamente el CLI oficial `gdrive` (cuenta conectada en Antigravity).
Nunca sube credenciales (`config_moodle.json`, `estado_moodle.json`, logs ni caches).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

SRC_CODE = Path(__file__).resolve().parent


def _cargar_cfg_moodle() -> dict[str, object]:
    """Carga ``config_moodle.json`` si existe junto al script para leer IDs y rutas locales."""
    cfg_path = SRC_CODE / "config_moodle.json"
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


_CFG_MOODLE = _cargar_cfg_moodle()
ROOT_FOLDER_ID = (
    os.environ.get("EVALUADOR_DRIVE_ROOT_ID")
    or str(_CFG_MOODLE.get("drive_root_folder_id") or "")
).strip()
INFORMES_FOLDER_ID = (
    os.environ.get("EVALUADOR_DRIVE_INFORMES_ID")
    or str(_CFG_MOODLE.get("drive_informes_folder_id") or "")
).strip()

_data_env = os.environ.get("EVALUADOR_DAM_DATA_DIR", "").strip()
_moodle_cfg = str(_CFG_MOODLE.get("carpeta_base_evaluaciones") or "").strip()
if _moodle_cfg:
    MOODLE_ROOT = Path(_moodle_cfg)
elif _data_env:
    MOODLE_ROOT = Path(_data_env) / "evaluaciones_moodle"
else:
    MOODLE_ROOT = SRC_CODE.parent / "evaluaciones_moodle"

_sdas_env = os.environ.get("EVALUADOR_SDAS_DIR", "").strip()
SDAS_ROOT = Path(_sdas_env) if _sdas_env else (MOODLE_ROOT.parent / "SdAs_Repaso_Ampliacion")

_extra_env = os.environ.get("EVALUADOR_EXTRA_INFORMES_DIR", "").strip()
EXTRA_INF = Path(_extra_env) if _extra_env else None
ESTADO_DRIVE = SRC_CODE / ".estado_drive_sync.json"

EXTENSIONES_SUBIR = (
    "_evaluacion.pdf",
    "_retroalimentacion.txt",
)
NOMBRES_SUBIR = {
    "resumen_calificaciones.csv",
    "informe_grupo_profesor.html",
    "informe_grupo_profesor.md",
    "retroalimentacion_moodle.zip",
    "calificaciones_moodle_relleno.csv",
}

DIRS_EXCLUIDOS_BACKUP_CODIGO = frozenset({
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    ".agents",
    ".pytest_cache",
    ".mypy_cache",
    "evaluaciones_moodle",
    "informes_evaluacion",
    "SdAs_Repaso_Ampliacion",
})

NOMBRES_EXCLUIDOS_BACKUP_CODIGO = frozenset({
    "config_moodle.json",
    "estado_moodle.json",
    ".estado_drive_sync.json",
    "moodle_auto.log",
    "ejecutar_tarea_programada.bat",
    "credentials.json",
    "token.json",
    "id_rsa",
    "id_ed25519",
    ".env",
    ".env.local",
    ".env.production",
    "programaciones_dam.json",
    "retroalimentacion_moodle.zip",
    "calificaciones_moodle_relleno.csv",
})

EXTENSIONES_EXCLUIDAS_BACKUP_CODIGO = frozenset({
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".kdbx",
    ".log",
    ".bak",
    ".tmp",
    ".lock",
    ".pyc",
    ".pyo",
})

CLAVES_CONFIG_SENSIBLES = frozenset({
    "token",
    "token_protegido",
    "password",
    "password_cifrada",
    "password_protegida",
    "password_b64",
    "usuario",
    "wol_mac",
    "drive_root_folder_id",
})

HOSTS_MOODLE_EJEMPLO = frozenset({
    "moodle.ejemplo.es",
    "moodle.ejemplo.com",
    "moodle.example.com",
    "ejemplo.es",
    "ejemplo.com",
    "example.com",
    "localhost",
    "127.0.0.1",
})


def _archivo_excluido_backup_codigo(rel: Path, ruta_abs: Path | None = None) -> bool:
    """Determina si un archivo debe excluirse del ZIP de copia de seguridad de código.

    Excluye caches, metadatos Git/entornos, credenciales, claves, logs, datos
    reales de alumnado, ``programaciones_dam.json`` y cualquier
    ``config_*.json`` que no sea ejemplo y contenga secretos o parámetros de
    despliegue real.

    Args:
        rel: Ruta relativa respecto a la raíz del código fuente.
        ruta_abs: Ruta absoluta opcional del archivo en disco para inspeccionar
            su contenido JSON cuando proceda.

    Returns:
        ``True`` si el archivo debe omitirse del backup, ``False`` en caso contrario.
    """
    if any(part in DIRS_EXCLUIDOS_BACKUP_CODIGO for part in rel.parts):
        return True

    nombre = rel.name
    nombre_low = nombre.lower()
    if nombre in NOMBRES_EXCLUIDOS_BACKUP_CODIGO or nombre_low in NOMBRES_EXCLUIDOS_BACKUP_CODIGO:
        return True
    if nombre_low.startswith(".env."):
        return True
    if rel.suffix.lower() in EXTENSIONES_EXCLUIDAS_BACKUP_CODIGO:
        return True
    if nombre_low.endswith(("_evaluacion.pdf", "_retroalimentacion.txt")):
        return True
    if nombre_low.startswith("cuaderno_lomloe_") and nombre_low.endswith(".csv"):
        return True

    if (
        nombre_low.startswith("config_")
        and nombre_low.endswith(".json")
        and not nombre_low.endswith(".ejemplo.json")
        and nombre_low != "config_ejemplo.json"
        and ruta_abs is not None
    ):
        try:
            datos = json.loads(ruta_abs.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return True
        if isinstance(datos, dict):
            for clave in CLAVES_CONFIG_SENSIBLES:
                if clave in datos:
                    val = datos[clave]
                    if isinstance(val, str) and val.strip():
                        return True
                    if val not in (None, "", False, [], {}):
                        return True
            moodle_url = str(datos.get("moodle_url", "") or "").strip()
            if moodle_url:
                host = (urllib.parse.urlparse(moodle_url).hostname or "").lower()
                if (
                    host
                    and host not in HOSTS_MOODLE_EJEMPLO
                    and not host.endswith((".ejemplo.es", ".ejemplo.com", ".example.com"))
                ):
                    return True
    return False


_esta_excluido = _archivo_excluido_backup_codigo


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_gdrive(args: list[str], intentos: int = 5) -> str:
    """Ejecuta el CLI ``gdrive`` con reintentos y backoff exponencial ante límites de cuota.

    Args:
        args: Lista de argumentos a pasar a ``gdrive``.
        intentos: Número máximo de intentos ante errores transitorios (403/429/5xx).

    Returns:
        Salida estándar recortada del comando ``gdrive``.

    Raises:
        RuntimeError: Si el comando falla definitivamente tras los reintentos.
    """
    delay = 1.5
    for intento in range(1, intentos + 1):
        res = subprocess.run(["gdrive", *args], capture_output=True, text=True)
        if res.returncode == 0:
            time.sleep(0.35)
            return res.stdout.strip()
        err = (res.stderr or res.stdout or "").strip()
        if any(k in err.lower() for k in ("403", "rate", "quota", "429", "500", "503", "timeout")) and intento < intentos:
            time.sleep(delay)
            delay = min(delay * 2.0, 20.0)
            continue
        raise RuntimeError(f"gdrive {' '.join(args)} fallo ({res.returncode}): {err}")
    raise RuntimeError("No se pudo completar comando gdrive")


def listar_carpeta(folder_id: str) -> dict[str, str]:
    """Lista los archivos y subcarpetas directos de una carpeta de Google Drive.

    Args:
        folder_id: Identificador de la carpeta en Google Drive.

    Returns:
        Mapa ``{nombre: file_id}`` de los elementos contenidos.
    """
    out = run_gdrive(["readonly", "ls", folder_id, "--json"])
    if not out:
        return {}
    items = json.loads(out)
    return {str(it["name"]): str(it["id"]) for it in items if "name" in it and "id" in it}


def asegurar_carpeta(nombre: str, parent_id: str, cache_hijos: dict[str, str]) -> str:
    """Obtiene el ID de una subcarpeta en Drive o la crea si aún no existe.

    Args:
        nombre: Nombre de la subcarpeta deseada.
        parent_id: ID de la carpeta padre en Google Drive.
        cache_hijos: Caché mutable ``{nombre: id}`` de los hijos del padre.

    Returns:
        ID de la subcarpeta existente o recién creada.
    """
    if nombre in cache_hijos:
        return cache_hijos[nombre]
    out = run_gdrive(["mutate", "mkdir", nombre, "--parent", parent_id])
    m = re.search(r"ID:\s*([A-Za-z0-9_-]+)", out)
    if not m:
        raise RuntimeError(f"No se pudo obtener ID al crear carpeta '{nombre}': {out}")
    fid = m.group(1)
    cache_hijos[nombre] = fid
    return fid


def cargar_estado() -> dict[str, str]:
    """Carga el mapa local de hashes SHA-256 ya sincronizados con Google Drive.

    Returns:
        Diccionario ``{clave_relativa: sha256}``.
    """
    if ESTADO_DRIVE.is_file():
        try:
            data = json.loads(ESTADO_DRIVE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except Exception:
            pass
    return {}


def guardar_estado(estado: dict[str, str]) -> None:
    """Persiste de forma atómica el registro incremental ``.estado_drive_sync.json``.

    Args:
        estado: Diccionario ``{clave_relativa: sha256}`` actualizado.
    """
    tmp = ESTADO_DRIVE.with_suffix(".tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(ESTADO_DRIVE)


def sincronizar_archivo(
    local_path: Path,
    clave_estado: str,
    parent_id: str,
    existentes: dict[str, str],
    estado: dict[str, str],
    contadores: dict[str, int],
) -> None:
    """Sube o actualiza un archivo en Google Drive solo si su SHA-256 ha cambiado.

    Args:
        local_path: Ruta del archivo local a subir.
        clave_estado: Clave única dentro del registro incremental de sincronización.
        parent_id: ID de la carpeta destino en Google Drive.
        existentes: Mapa ``{nombre: id}`` ya presente en la carpeta destino.
        estado: Diccionario mutable de hashes sincronizados.
        contadores: Contadores mutables ``nuevos``, ``actualizados`` y ``omitidos``.
    """
    digest = _sha256(local_path)
    if estado.get(clave_estado) == digest and local_path.name in existentes:
        contadores["omitidos"] += 1
        return
    if local_path.name in existentes:
        run_gdrive(["mutate", "update", existentes[local_path.name], str(local_path)])
        contadores["actualizados"] += 1
        print(f"  [UPD] {clave_estado}", flush=True)
    else:
        out = run_gdrive(["mutate", "upload", str(local_path), "--parent", parent_id])
        m = re.search(r"ID:\s*([A-Za-z0-9_-]+)", out)
        if m:
            existentes[local_path.name] = m.group(1)
        contadores["nuevos"] += 1
        print(f"  [NEW] {clave_estado}", flush=True)
    estado[clave_estado] = digest


def main(argv: list[str] | None = None) -> int:
    """Ejecuta la sincronización incremental con Google Drive.

    Por defecto solo sube materiales genéricos (SdAs) y el backup de código
    fuente limpio; para subir informes/cuadernos con datos de alumnado exige
    opt-in explícito (``--incluir-datos-alumnado``,
    ``EVALUADOR_DRIVE_BACKUP_ALUMNADO=1`` o
    ``EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1``). ``--solo-codigo`` fuerza omitir
    datos de alumnado y ``--dry-run`` simula sin invocar ``gdrive``.

    Args:
        argv: Lista opcional de argumentos CLI.

    Returns:
        ``0`` si no hubo errores, ``1`` en caso contrario.
    """
    parser = argparse.ArgumentParser(
        description="Sincroniza copias de seguridad (y opcionalmente informes) con Google Drive."
    )
    parser.add_argument(
        "--incluir-datos-alumnado",
        action="store_true",
        help="Opt-in LOPDGDD para incluir informes y cuadernos con datos de alumnado.",
    )
    parser.add_argument(
        "--solo-codigo",
        action="store_true",
        help="Fuerza excluir datos de alumnado aunque las variables de entorno estén en 1.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula la ejecución sin llamar a gdrive ni escribir .estado_drive_sync.json.",
    )
    args = parser.parse_args(argv)
    env_alumnado = (
        os.environ.get("EVALUADOR_DRIVE_BACKUP_ALUMNADO") == "1"
        or os.environ.get("EVALUADOR_DRIVE_INCLUIR_ALUMNADO") == "1"
    )
    incluir_alumnado = False if args.solo_codigo else bool(args.incluir_datos_alumnado or env_alumnado)
    dry_run = bool(args.dry_run)

    if not dry_run and (not ROOT_FOLDER_ID or (incluir_alumnado and not INFORMES_FOLDER_ID)):
        print(
            "[ERROR] Faltan los IDs de carpeta de Google Drive.\n"
            "Define EVALUADOR_DRIVE_ROOT_ID y EVALUADOR_DRIVE_INFORMES_ID en el entorno, o añade "
            "'drive_root_folder_id' y 'drive_informes_folder_id' en config_moodle.json.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    if incluir_alumnado:
        print(
            "[AVISO LOPDGDD] Subida de datos de alumnado ACTIVADA. Verifica que la cuenta "
            "destino de Google Drive sea institucional/autorizada y cuente con acuerdo de "
            "encargado de tratamiento conforme al RGPD/LOPDGDD.",
            flush=True,
        )
    else:
        print(
            "[INFO] Backups de informes/cuadernos omitidos "
            "(activa EVALUADOR_DRIVE_BACKUP_ALUMNADO=1 y consulta la guía de protección de datos).",
            flush=True,
        )

    estado = {} if dry_run else cargar_estado()
    contadores = {"nuevos": 0, "actualizados": 0, "omitidos": 0, "errores": 0}
    errores: list[str] = []

    def safe_sync(local_path: Path, clave: str, parent_id: str, existentes: dict[str, str]) -> None:
        if dry_run:
            print(f"  [DRY-RUN] Subiría: {clave}", flush=True)
            contadores["nuevos"] += 1
            return
        try:
            sincronizar_archivo(local_path, clave, parent_id, existentes, estado, contadores)
        except Exception as exc:
            contadores["errores"] += 1
            errores.append(f"{clave}: {exc}")
            print(f"  [ERR] {clave}: {exc}", file=sys.stderr, flush=True)

    def _listar(fid: str) -> dict[str, str]:
        return {} if dry_run else listar_carpeta(fid)

    def _asegurar(nombre: str, parent_id: str, cache: dict[str, str]) -> str:
        return f"dry:{nombre}" if dry_run else asegurar_carpeta(nombre, parent_id, cache)

    # 1. Informes navegables de Moodle por Modulo/Tarea + Cuadernos LOMLOE (solo con opt-in)
    if incluir_alumnado:
        mod_folders = _listar(INFORMES_FOLDER_ID)
        if MOODLE_ROOT.is_dir():
            for mod_dir in sorted(p for p in MOODLE_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")):
                mod_id = _asegurar(mod_dir.name, INFORMES_FOLDER_ID, mod_folders)
                mod_children = _listar(mod_id)

                # Cuaderno LOMLOE del modulo
                for cuad in sorted(mod_dir.glob("cuaderno_LOMLOE_*.csv")):
                    safe_sync(cuad, f"moodle/{mod_dir.name}/{cuad.name}", mod_id, mod_children)

                # Tareas dentro del modulo
                for tarea_dir in sorted(p for p in mod_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                    inf_dir = tarea_dir / "informes_evaluacion"
                    if not inf_dir.is_dir():
                        continue
                    archivos = [
                        f
                        for f in sorted(inf_dir.iterdir())
                        if f.is_file()
                        and (f.name in NOMBRES_SUBIR or f.name.endswith(EXTENSIONES_SUBIR))
                    ]
                    if not archivos:
                        continue
                    tarea_id = _asegurar(tarea_dir.name, mod_id, mod_children)
                    tarea_children = _listar(tarea_id)
                    for f in archivos:
                        safe_sync(f, f"moodle/{mod_dir.name}/{tarea_dir.name}/{f.name}", tarea_id, tarea_children)

        # 2. Carpeta adicional opcional de informes locales (EVALUADOR_EXTRA_INFORMES_DIR, solo con opt-in)
        if EXTRA_INF is not None and EXTRA_INF.is_dir():
            extra_root_id = _asegurar("Locales", INFORMES_FOLDER_ID, mod_folders)
            extra_root_children = _listar(extra_root_id)
            extra_id = _asegurar(EXTRA_INF.parent.name or EXTRA_INF.name, extra_root_id, extra_root_children)
            extra_children = _listar(extra_id)
            for f in sorted(EXTRA_INF.iterdir()):
                if f.is_file() and (f.name in NOMBRES_SUBIR or f.name.endswith(EXTENSIONES_SUBIR)):
                    safe_sync(f, f"extra/{EXTRA_INF.parent.name}/{f.name}", extra_id, extra_children)

    # 3. Backups ZIP consolidados y SdAs en la raiz Evaluador_DAM_2026-2027
    root_children = _listar(ROOT_FOLDER_ID)

    # 3.0 Situaciones de Aprendizaje de Repaso y Ampliación
    if SDAS_ROOT.is_dir():
        sdas_root_id = _asegurar("SdAs_Repaso_Ampliacion", ROOT_FOLDER_ID, root_children)
        sdas_root_children = _listar(sdas_root_id)
        for f in sorted(p for p in SDAS_ROOT.iterdir() if p.is_file()):
            safe_sync(f, f"sdas/{f.name}", sdas_root_id, sdas_root_children)
        for mod_dir in sorted(p for p in SDAS_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")):
            mod_id = _asegurar(mod_dir.name, sdas_root_id, sdas_root_children)
            mod_children = _listar(mod_id)
            for f in sorted(p for p in mod_dir.iterdir() if p.is_file()):
                safe_sync(f, f"sdas/{mod_dir.name}/{f.name}", mod_id, mod_children)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # 3a. Backup de codigo fuente (exclusiones estrictas de secretos y datos de alumnado)
        zip_code = tmp_path / "evaluador-dam_ultimo.zip"
        with zipfile.ZipFile(zip_code, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(SRC_CODE.rglob("*")):
                if not f.is_file():
                    continue
                rel = f.relative_to(SRC_CODE)
                if _archivo_excluido_backup_codigo(rel, f):
                    continue
                zf.write(f, arcname=str(rel))
        safe_sync(zip_code, "backup/evaluador-dam_ultimo.zip", ROOT_FOLDER_ID, root_children)

        # 3b. Backup de informes y cuadernos Moodle (solo con opt-in LOPDGDD)
        if incluir_alumnado and MOODLE_ROOT.is_dir():
            zip_inf = tmp_path / "evaluaciones_moodle_informes_ultimo.zip"
            with zipfile.ZipFile(zip_inf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(MOODLE_ROOT.rglob("*")):
                    if not f.is_file():
                        continue
                    rel = f.relative_to(MOODLE_ROOT)
                    if "informes_evaluacion" in rel.parts or f.name.startswith("cuaderno_LOMLOE_"):
                        zf.write(f, arcname=str(rel))
            safe_sync(zip_inf, "backup/evaluaciones_moodle_informes_ultimo.zip", ROOT_FOLDER_ID, root_children)

    if not dry_run:
        guardar_estado(estado)
    print(
        f"\n[RESUMEN DRIVE{' DRY-RUN' if dry_run else ''}] Nuevos: {contadores['nuevos']} | Actualizados: {contadores['actualizados']} "
        f"| Sin cambios: {contadores['omitidos']} | Errores: {contadores['errores']}",
        flush=True,
    )
    return 0 if contadores["errores"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
