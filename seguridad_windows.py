"""Utilidades de seguridad (DPAPI nativo Windows), arranque de Ollama y notificaciones.

Sin dependencias externas:
  - En Windows cifra/descifra credenciales mediante CryptProtectData / CryptUnprotectData
    (DPAPI de crypt32.dll), vinculadas exclusivamente al usuario actual de Windows.
  - Comprueba si Ollama está respondiendo y, si no lo está en localhost, lo arranca.
  - Muestra una notificación discreta de escritorio en Windows cuando se evalúan tareas nuevas.
"""

from __future__ import annotations

import base64
import ctypes
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from pathlib import Path


# ---------------------------------------------------------------------------
# 1. Cifrado DPAPI nativo de Windows (ctypes + crypt32.dll)
# ---------------------------------------------------------------------------


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _configurar_dpapi() -> tuple[object, object]:
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    p_blob = ctypes.POINTER(_DATA_BLOB)

    crypt32.CryptProtectData.argtypes = [
        p_blob,
        ctypes.c_wchar_p,
        p_blob,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        p_blob,
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int

    crypt32.CryptUnprotectData.argtypes = [
        p_blob,
        ctypes.POINTER(ctypes.c_wchar_p),
        p_blob,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        p_blob,
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int

    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def _dpapi_cifrar(datos: bytes) -> bytes:
    crypt32, kernel32 = _configurar_dpapi()
    buf = ctypes.create_string_buffer(datos, len(datos))
    blob_in = _DATA_BLOB(len(datos), buf)
    blob_out = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "EvaluadorDAM",
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        raise OSError("CryptProtectData falló")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _dpapi_descifrar(datos_cifrados: bytes) -> bytes:
    crypt32, kernel32 = _configurar_dpapi()
    buf = ctypes.create_string_buffer(datos_cifrados, len(datos_cifrados))
    blob_in = _DATA_BLOB(len(datos_cifrados), buf)
    blob_out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        raise OSError("CryptUnprotectData falló")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _opt_in_b64_activo(permitir_b64: bool | None) -> bool:
    """Determina si el uso de Base64 sin cifrado DPAPI tiene opt-in explícito."""
    if permitir_b64 is not None:
        return bool(permitir_b64)
    return os.environ.get("EVALUADOR_PERMITIR_SECRETO_B64") == "1"


def proteger_secreto(texto: str, permitir_b64: bool | None = None) -> str:
    """Cifra un secreto usando DPAPI en Windows o exige opt-in para Base64.

    Args:
        texto: Secreto en texto plano (token o contraseña).
        permitir_b64: Controla si se permite guardar en Base64 (no cifrado)
            cuando DPAPI no está disponible. Si es ``None``, se consulta la
            variable de entorno ``EVALUADOR_PERMITIR_SECRETO_B64=1``.

    Returns:
        Cadena con prefijo ``dpapi:`` (Windows DPAPI) o ``b64:`` (solo con
        opt-in explícito).

    Raises:
        RuntimeError: Si DPAPI no está disponible y no se otorgó opt-in
            explícito para Base64.
    """
    raw = texto.encode("utf-8")
    detalle_dpapi = ""
    if sys.platform.startswith("win"):
        try:
            cif = _dpapi_cifrar(raw)
            return "dpapi:" + base64.b64encode(cif).decode("ascii")
        except Exception as exc:
            detalle_dpapi = f" (DPAPI no disponible: {exc})"

    if not _opt_in_b64_activo(permitir_b64):
        raise RuntimeError(
            "DPAPI de Windows no está disponible en este entorno"
            f"{detalle_dpapi} y Base64 es solo codificación (no cifrado). "
            "Usa las variables de entorno MOODLE_TOKEN o MOODLE_PASSWORD "
            "(recomendado), o activa explícitamente EVALUADOR_PERMITIR_SECRETO_B64=1 "
            "con permisos chmod 0600 en config_moodle.json."
        )

    aviso = (
        "Base64 es codificación reversible, no cifrado"
        f"{detalle_dpapi}. Protege config_moodle.json con chmod 0600 o "
        "migra a MOODLE_TOKEN/MOODLE_PASSWORD en variables de entorno."
    )
    warnings.warn(aviso, RuntimeWarning, stacklevel=2)
    print(f"[AVISO de seguridad] {aviso}", file=sys.stderr)
    return "b64:" + base64.b64encode(raw).decode("ascii")


def desproteger_secreto(valor: str, permitir_b64: bool | None = None) -> str:
    """Descifra un secreto protegido con ``proteger_secreto`` o Base64 heredado.

    Args:
        valor: Secreto con prefijo ``dpapi:``, ``b64:`` o Base64 heredado sin
            prefijo.
        permitir_b64: Si es ``False``, rechaza formatos ``b64:`` y heredados
            sin prefijo con ``RuntimeError``. Si es ``True`` o ``None``, los
            decodifica emitiendo un ``RuntimeWarning``.

    Returns:
        Secreto en texto plano.

    Raises:
        RuntimeError: Si el secreto es ``dpapi:`` fuera de Windows o si es
            ``b64:``/heredado y ``permitir_b64 is False``.
    """
    if not valor:
        return ""
    if valor.startswith("dpapi:"):
        if not sys.platform.startswith("win"):
            raise RuntimeError(
                "Este secreto está cifrado con DPAPI de Windows y no puede descifrarse en este sistema operativo."
            )
        raw = base64.b64decode(valor[6:].encode("ascii"))
        return _dpapi_descifrar(raw).decode("utf-8")

    if permitir_b64 is False:
        raise RuntimeError(
            "Se rechazó una credencial sin cifrado DPAPI (formato b64:/heredado). "
            "Usa MOODLE_TOKEN/MOODLE_PASSWORD en variables de entorno o habilita "
            "permitir_b64 explícitamente."
        )

    if valor.startswith("b64:"):
        warnings.warn(
            "Leyendo credencial codificada en Base64 (no cifrada). "
            "Se recomienda usar MOODLE_TOKEN/MOODLE_PASSWORD en variables de entorno.",
            RuntimeWarning,
            stacklevel=2,
        )
        return base64.b64decode(valor[4:].encode("ascii")).decode("utf-8")

    warnings.warn(
        "Leyendo credencial en formato heredado sin prefijo (no cifrada con DPAPI). "
        "Se recomienda usar MOODLE_TOKEN/MOODLE_PASSWORD en variables de entorno.",
        RuntimeWarning,
        stacklevel=2,
    )
    try:
        return base64.b64decode(valor.encode("ascii")).decode("utf-8")
    except Exception:
        return valor


def restringir_permisos_archivo_windows(ruta: Path) -> None:
    """Restringe ACL en Windows al usuario actual (best-effort) o chmod 0600 en POSIX."""
    if not sys.platform.startswith("win"):
        try:
            os.chmod(ruta, 0o600)
        except OSError:
            pass
        return
    usuario = os.environ.get("USERNAME", "").strip()
    if not usuario:
        return
    dominio = os.environ.get("USERDOMAIN", "").strip()
    cuenta = f"{dominio}\\{usuario}" if dominio else usuario
    try:
        subprocess.run(
            ["icacls", str(ruta), "/inheritance:r", "/grant:r", f"{cuenta}:(R,W)"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 2. Comprobación y arranque automático de Ollama local
# ---------------------------------------------------------------------------


def _ollama_responde(base_url: str) -> bool:
    url = f"{base_url.rstrip('/')}/api/tags"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, method="GET"), timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def asegurar_ollama_activo(base_url: str = "http://localhost:11434", espera_seg: int = 18) -> bool:
    """Verifica que Ollama esté activo; si es localhost y está detenido, lo arranca."""
    url = (base_url or "http://localhost:11434").strip().rstrip("/")
    if _ollama_responde(url):
        return True

    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        return False

    ollama_bin = shutil.which("ollama")
    if not ollama_bin:
        return False

    kwargs: dict[str, object] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform.startswith("win"):
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        kwargs["creationflags"] = creationflags
    else:
        kwargs["start_new_session"] = True

    try:
        subprocess.Popen([ollama_bin, "serve"], **kwargs)  # type: ignore[arg-type]
    except Exception:
        return False

    for _ in range(espera_seg):
        time.sleep(1)
        if _ollama_responde(url):
            return True
    return False


# ---------------------------------------------------------------------------
# 3. Notificación de escritorio en Windows
# ---------------------------------------------------------------------------


def notificar_windows(titulo: str, mensaje: str) -> None:
    """Muestra una notificación globo discreta en Windows (sin efecto en otros SO)."""
    if not sys.platform.startswith("win"):
        return
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        "$n.ShowBalloonTip(7000, $env:EVAL_TOAST_TITLE, $env:EVAL_TOAST_MSG, [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 8; $n.Dispose()"
    )
    env = os.environ.copy()
    env["EVAL_TOAST_TITLE"] = str(titulo)
    env["EVAL_TOAST_MSG"] = str(mensaje)
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
    except Exception:
        pass
