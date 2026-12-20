#!/usr/bin/env python3
"""Sincronizador y evaluador automático de entregas Moodle por módulo y tarea.

Conecta con la API REST oficial de Moodle (sin dependencias externas), detecta
qué tareas de tus módulos de DAM han superado su fecha de entrega (duedate),
descarga enunciados y trabajos entregados organizados por Módulo/Tarea, ejecuta
el evaluador local con Ollama y deja listos los PDFs y retroalimentacion_moodle.zip
para revisar y subir en 1 clic a Moodle.

Modos de uso:
  python moodle_auto.py --configurar         # Asistente inicial (URL, token y cursos)
  python moodle_auto.py --listar-pendientes  # Ver tareas vencidas sin descargar ni evaluar
  python moodle_auto.py --solo-descargar     # Solo descargar y organizar por Módulo/Tarea
  python moodle_auto.py                      # Descargar vencidas + evaluar + ZIP Moodle
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import html
import http.cookiejar
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import IO, Any, Iterator

from constantes_dam import (
    DEFAULT_OLLAMA_MODEL,
    MODULOS_DAM,
    escribir_json_atomico,
    obtener_config_ollama_entorno,
)
from lector_entregas import limpiar_nombre_alumno, nombre_archivo_seguro
from moodle_io import extraer_texto_enunciado, preparar_fuente_entregas
from seguridad_windows import (
    asegurar_ollama_activo,
    desproteger_secreto,
    notificar_windows,
    proteger_secreto,
    restringir_permisos_archivo_windows,
)

BASE_DIR = Path(__file__).resolve().parent
CONFIG_DEFECTO = BASE_DIR / "config_moodle.json"
ESTADO_DEFECTO = BASE_DIR / "estado_moodle.json"
MAX_BYTES_LOG = 5 * 1024 * 1024


def _rotar_log_si_excede(ruta_log: Path, max_bytes: int = MAX_BYTES_LOG) -> None:
    """Rota el archivo de log a ``<ruta>.1`` si alcanza o supera ``max_bytes``.

    Args:
        ruta_log: Ruta al archivo de registro.
        max_bytes: Umbral máximo en bytes antes de rotar (por defecto 5 MB).
    """
    try:
        if ruta_log.is_file() and ruta_log.stat().st_size >= max_bytes:
            destino = ruta_log.with_suffix(ruta_log.suffix + ".1")
            os.replace(ruta_log, destino)
    except OSError:
        pass


class MoodleAPIError(RuntimeError):
    """Error devuelto por el servidor o servicio web de Moodle."""


class _HtmlATexto(HTMLParser):
    """Convierte HTML de Moodle (intro de tarea o texto en línea) a texto limpio."""

    _IGNORAR = frozenset({"script", "style", "noscript", "svg", "head", "template"})

    def __init__(self) -> None:
        super().__init__()
        self._partes: list[str] = []
        self._ignorar_prof = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._IGNORAR:
            self._ignorar_prof += 1
            return
        if self._ignorar_prof > 0:
            return
        if t in ("p", "div", "br", "h1", "h2", "h3", "h4", "tr"):
            self._partes.append("\n")
        elif t == "li":
            self._partes.append("\n- ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._IGNORAR:
            self._ignorar_prof = max(0, self._ignorar_prof - 1)
            return
        if self._ignorar_prof > 0:
            return
        if t in ("p", "div", "h1", "h2", "h3", "h4", "ul", "ol", "table"):
            self._partes.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignorar_prof == 0:
            self._partes.append(data)

    def texto(self) -> str:
        bruto = html.unescape("".join(self._partes))
        lineas = [re.sub(r"[ \t]+", " ", ln).strip() for ln in bruto.splitlines()]
        limpio = "\n".join(lineas)
        return re.sub(r"\n{3,}", "\n\n", limpio).strip()


def html_a_texto(contenido_html: str) -> str:
    """Convierte un fragmento HTML de Moodle en texto plano limpio.

    Args:
        contenido_html: Código HTML de enunciado o texto en línea.

    Returns:
        Texto plano normalizado sin etiquetas HTML.
    """
    if not contenido_html:
        return ""
    parser = _HtmlATexto()
    parser.feed(contenido_html)
    return parser.texto()


def _carpeta_segura(texto: str, max_len: int = 64) -> str:
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", texto).strip()
    limpio = re.sub(r"\s+", "_", limpio).strip("._ ")
    return (limpio[:max_len] or "sin_nombre").rstrip("._ ")


def _nombre_alumno_moodle(nombre: str) -> str:
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", nombre).strip()
    return re.sub(r"\s+", " ", limpio) or "Alumno"


def _aplanar_params(params: dict[str, Any]) -> list[tuple[str, str]]:
    """Convierte listas/dicts al formato esperado por el endpoint REST de Moodle."""
    pares: list[tuple[str, str]] = []

    def _rec(clave: str, valor: Any) -> None:
        if valor is None:
            return
        if isinstance(valor, list):
            for idx, item in enumerate(valor):
                _rec(f"{clave}[{idx}]", item)
        elif isinstance(valor, dict):
            for sub_k, sub_v in valor.items():
                _rec(f"{clave}[{sub_k}]", sub_v)
        elif isinstance(valor, bool):
            pares.append((clave, "1" if valor else "0"))
        else:
            pares.append((clave, str(valor)))

    for k, v in params.items():
        _rec(k, v)
    return pares


_RE_RUTA_INTERNA_MOODLE = re.compile(
    r"/(?:my|course|login|mod|admin|user|webservice|grade|blocks|calendar)(?:/.*)?$",
    re.IGNORECASE,
)


def normalizar_url_moodle(url: str) -> str:
    """Normaliza cualquier página interna de Moodle a su URL raíz (p. ej. .../moodle)."""
    limpia = url.strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    limpia = _RE_RUTA_INTERNA_MOODLE.sub("", limpia).rstrip("/")
    return limpia


def _crear_opener(
    url: str,
    ssl_ctx: ssl.SSLContext | None,
    cookie_jar: http.cookiejar.CookieJar | None = None,
) -> urllib.request.OpenerDirector:
    handlers: list[Any] = []
    parsed = urllib.parse.urlparse(url)
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        handlers.append(urllib.request.ProxyHandler({}))
    if ssl_ctx is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_ctx))
    if cookie_jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
    return urllib.request.build_opener(*handlers)


_MESES_MAP: dict[str, int] = {
    "enero": 1, "ene": 1, "january": 1, "jan": 1,
    "febrero": 2, "feb": 2, "february": 2,
    "marzo": 3, "mar": 3, "march": 3,
    "abril": 4, "abr": 4, "april": 4, "apr": 4,
    "mayo": 5, "may": 5,
    "junio": 6, "jun": 6, "june": 6,
    "julio": 7, "jul": 7, "july": 7,
    "agosto": 8, "ago": 8, "august": 8, "aug": 8,
    "septiembre": 9, "sep": 9, "sept": 9, "september": 9,
    "octubre": 10, "oct": 10, "october": 10,
    "noviembre": 11, "nov": 11, "november": 11,
    "diciembre": 12, "dic": 12, "december": 12, "dec": 12,
}


def _puerto_efectivo(parsed: urllib.parse.ParseResult) -> int | None:
    if parsed.port is not None:
        return parsed.port
    if parsed.scheme.lower() == "https":
        return 443
    if parsed.scheme.lower() == "http":
        return 80
    return None


def _validar_mismo_origen(base_url: str, target_url: str) -> str:
    """Resuelve rutas relativas y verifica que el destino comparte origen con Moodle."""
    resuelta = urllib.parse.urljoin(base_url.rstrip("/") + "/", target_url)
    p_base = urllib.parse.urlparse(base_url)
    p_dst = urllib.parse.urlparse(resuelta)
    if (
        p_dst.scheme.lower() != p_base.scheme.lower()
        or (p_dst.hostname or "").lower() != (p_base.hostname or "").lower()
        or _puerto_efectivo(p_dst) != _puerto_efectivo(p_base)
    ):
        raise MoodleAPIError(
            f"Descarga rechazada por seguridad: la URL '{target_url}' apunta fuera de {base_url}."
        )
    return resuelta


class _ExtractorDivPorClase(HTMLParser):
    """Extrae el HTML interno del primer <div> cuya clase coincida, respetando divs anidados."""

    def __init__(self, clases_objetivo: tuple[str, ...]) -> None:
        super().__init__(convert_charrefs=False)
        self._objetivos = set(clases_objetivo)
        self._depth = 0
        self._capturando = False
        self._partes: list[str] = []
        self.encontrado: str = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.encontrado:
            return
        t = tag.lower()
        if self._capturando:
            if t == "div":
                self._depth += 1
            self._partes.append(self.get_starttag_text() or f"<{tag}>")
            return
        if t == "div":
            clases = ""
            for k, v in attrs:
                if k.lower() == "class" and v:
                    clases = v
                    break
            if any(c in self._objetivos for c in clases.split()):
                self._capturando = True
                self._depth = 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._capturando and not self.encontrado:
            self._partes.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag: str) -> None:
        if not self._capturando or self.encontrado:
            return
        if tag.lower() == "div":
            self._depth -= 1
            if self._depth <= 0:
                self.encontrado = "".join(self._partes)
                self._capturando = False
                return
        self._partes.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._capturando and not self.encontrado:
            self._partes.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._capturando and not self.encontrado:
            self._partes.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._capturando and not self.encontrado:
            self._partes.append(f"&#{name};")


@contextmanager
def _bloqueo_instancia(ruta_lock: Path) -> Iterator[None]:
    """Garantiza ejecución exclusiva de moodle_auto sobre un archivo de estado."""
    ruta_lock.parent.mkdir(parents=True, exist_ok=True)
    fh = ruta_lock.open("a+b")
    try:
        if sys.platform.startswith("win"):
            import msvcrt

            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            except OSError as exc:
                raise RuntimeError(
                    "Ya hay otra instancia de sincronización de Moodle en ejecución."
                ) from exc
        else:
            import fcntl

            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError(
                    "Ya hay otra instancia de sincronización de Moodle en ejecución."
                ) from exc
        yield
    finally:
        try:
            if sys.platform.startswith("win"):
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()


def parsear_fecha_moodle(texto: str) -> int:
    """Convierte una fecha de entrega HTML de Moodle (ES/EN/ISO) a timestamp Unix (0 si no hay)."""
    if not texto:
        return 0
    limpio = html.unescape(texto).strip().lower()
    if not limpio or limpio in ("-", "—", "sin fecha", "no due date"):
        return 0

    # 1) Formato español: "miércoles, 9 de diciembre de 2026, 23:59" o "9 de diciembre de 2026, 23:59"
    m_es = re.search(
        r"(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{4})(?:[,\s]+(\d{1,2}):(\d{2}))?",
        limpio,
    )
    if m_es:
        mes = _MESES_MAP.get(m_es.group(2))
        if mes:
            try:
                dt = datetime(
                    int(m_es.group(3)),
                    mes,
                    int(m_es.group(1)),
                    int(m_es.group(4) or 23),
                    int(m_es.group(5) or 59),
                )
                return int(dt.timestamp())
            except ValueError:
                pass

    # 2) Formato inglés: "9 December 2026, 11:59 PM" / "9 Dec 2026, 23:59"
    m_en = re.search(
        r"(\d{1,2})\s+([a-z]+)\s+(\d{4})(?:[,\s]+(\d{1,2}):(\d{2})(?:\s*(am|pm))?)?",
        limpio,
    )
    if m_en:
        mes = _MESES_MAP.get(m_en.group(2))
        if mes:
            hora = int(m_en.group(4) or 23)
            minuto = int(m_en.group(5) or 59)
            ampm = m_en.group(6)
            if ampm == "pm" and hora < 12:
                hora += 12
            elif ampm == "am" and hora == 12:
                hora = 0
            try:
                dt = datetime(int(m_en.group(3)), mes, int(m_en.group(1)), hora, minuto)
                return int(dt.timestamp())
            except ValueError:
                pass

    # 3) Formato numérico dd/mm/yyyy HH:MM o yyyy-mm-dd HH:MM
    m_num = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:[,\s]+(\d{1,2}):(\d{2}))?", limpio)
    if m_num:
        try:
            dt = datetime(
                int(m_num.group(3)),
                int(m_num.group(2)),
                int(m_num.group(1)),
                int(m_num.group(4) or 23),
                int(m_num.group(5) or 59),
            )
            return int(dt.timestamp())
        except ValueError:
            pass

    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[T\s]+(\d{1,2}):(\d{2}))?", limpio)
    if m_iso:
        try:
            dt = datetime(
                int(m_iso.group(1)),
                int(m_iso.group(2)),
                int(m_iso.group(3)),
                int(m_iso.group(4) or 23),
                int(m_iso.group(5) or 59),
            )
            return int(dt.timestamp())
        except ValueError:
            pass

    return 0


class MoodleWebClient:
    """Cliente de sesión web directa para Moodle (NO requiere servicios web ni tokens API).

    Inicia sesión exactamente igual que un navegador (cookie MoodleSession + logintoken),
    lista tus cursos, lee las tareas y sus fechas de entrega desde /mod/assign/index.php,
    y descarga directamente el ZIP oficial de entregas (action=downloadall) y la Hoja de
    calificaciones CSV (action=downloadgradingworksheet).
    """

    def __init__(
        self,
        moodle_url: str,
        username: str,
        password: str,
        timeout: int = 60,
        verificar_ssl: bool = True,
    ) -> None:
        self.base_url = normalizar_url_moodle(moodle_url)
        self.username = username.strip()
        self.password = password
        self.timeout = timeout
        self._ssl_ctx: ssl.SSLContext | None = (
            None if verificar_ssl else ssl._create_unverified_context()
        )
        self._cookies = http.cookiejar.CookieJar()
        self._opener = _crear_opener(self.base_url, self._ssl_ctx, self._cookies)
        self.sesskey: str = ""
        self._autenticado: bool = False

    def _get(self, url: str) -> tuple[bytes, str, str]:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (EvaluadorDAM/1.0)"},
            method="GET",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                data = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                final_url = resp.geturl()
                return data, ctype, final_url
        except urllib.error.URLError as exc:
            raise MoodleAPIError(f"Error de red accediendo a {url}: {exc}") from exc

    def _post(self, url: str, body: bytes, content_type: str) -> tuple[bytes, str, str]:
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "User-Agent": "Mozilla/5.0 (EvaluadorDAM/1.0)",
                "Content-Type": content_type,
            },
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                data = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                final_url = resp.geturl()
                return data, ctype, final_url
        except urllib.error.URLError as exc:
            raise MoodleAPIError(f"Error de red enviando datos a {url}: {exc}") from exc

    def iniciar_sesion(self) -> None:
        if self._autenticado:
            return
        login_url = f"{self.base_url}/login/index.php"
        raw, _, _ = self._get(login_url)
        pagina = raw.decode("utf-8", errors="replace")

        m_tok = re.search(
            r'name=["\']logintoken["\'][^>]*value=["\']([^"\']+)["\']', pagina, re.IGNORECASE
        ) or re.search(
            r'value=["\']([^"\']+)["\'][^>]*name=["\']logintoken["\']', pagina, re.IGNORECASE
        )
        form = {
            "username": self.username,
            "password": self.password,
            "anchor": "",
        }
        if m_tok:
            form["logintoken"] = m_tok.group(1)

        raw_post, _, final_url = self._post(
            login_url,
            urllib.parse.urlencode(form).encode("utf-8"),
            "application/x-www-form-urlencoded",
        )
        html_post = raw_post.decode("utf-8", errors="replace")
        if "/login/index.php" in final_url and (
            'id="loginerrormessage"' in html_post or "loginerrors" in html_post
        ):
            raise MoodleAPIError(
                "No se pudo iniciar sesión en Moodle: usuario o contraseña incorrectos."
            )

        m_sess = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html_post)
        if not m_sess:
            raw_my, _, _ = self._get(f"{self.base_url}/my/courses.php")
            html_my = raw_my.decode("utf-8", errors="replace")
            m_sess = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html_my)
        if not m_sess:
            raise MoodleAPIError(
                "Moodle no devolvió sesión autenticada (no se encontró sesskey). "
                "Comprueba tus credenciales o la URL."
            )
        self.sesskey = m_sess.group(1)
        self._autenticado = True

    def _ajax(self, methodname: str, args: dict[str, Any]) -> Any:
        self.iniciar_sesion()
        url = (
            f"{self.base_url}/lib/ajax/service.php?"
            f"sesskey={urllib.parse.quote(self.sesskey)}&info={urllib.parse.quote(methodname)}"
        )
        payload = json.dumps(
            [{"index": 0, "methodname": methodname, "args": args}]
        ).encode("utf-8")
        raw, _, _ = self._post(url, payload, "application/json")
        res = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(res, list) and res and not res[0].get("error"):
            return res[0].get("data")
        return None

    def listar_cursos(self) -> list[dict[str, Any]]:
        """Obtiene los cursos del usuario vía AJAX interno de Moodle o HTML de /my/courses.php."""
        self.iniciar_sesion()
        cursos: dict[int, dict[str, Any]] = {}

        # 1) AJAX estándar de Moodle 4.x (funciona aunque Web Services externos estén desactivados)
        try:
            data = self._ajax(
                "core_course_get_enrolled_courses_by_timeline_classification",
                {"classification": "all", "limit": 0, "offset": 0, "sort": "fullname"},
            )
            if isinstance(data, dict):
                for c in data.get("courses", []):
                    cid = int(c["id"])
                    cursos[cid] = {
                        "id": cid,
                        "shortname": str(c.get("shortname", "")),
                        "fullname": html.unescape(str(c.get("fullname", f"Curso {cid}"))),
                    }
        except Exception:
            pass

        # 2) Respaldo HTML de /my/courses.php y /my/
        if not cursos:
            for ruta in ("/my/courses.php", "/my/", "/"):
                try:
                    raw, _, _ = self._get(f"{self.base_url}{ruta}")
                    pag = raw.decode("utf-8", errors="replace")
                except Exception:
                    continue
                for m in re.finditer(
                    r'<a[^>]+href=["\'][^"\']*course/view\.php\?id=(\d+)[^"\']*["\'][^>]*>(.*?)</a>',
                    pag,
                    re.IGNORECASE | re.DOTALL,
                ):
                    cid = int(m.group(1))
                    nombre = html_a_texto(m.group(2))
                    if cid > 1 and nombre and cid not in cursos:
                        cursos[cid] = {"id": cid, "shortname": "", "fullname": nombre}

        return sorted(cursos.values(), key=lambda x: x["fullname"].lower())

    def tareas_de_curso(self, course_id: int) -> list[dict[str, Any]]:
        """Lee todas las tareas de un curso desde /mod/assign/index.php?id=<course_id>."""
        self.iniciar_sesion()
        raw, _, _ = self._get(f"{self.base_url}/mod/assign/index.php?id={course_id}")
        pag = raw.decode("utf-8", errors="replace")

        tareas: list[dict[str, Any]] = []
        vistos: set[int] = set()

        for m_tr in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", pag, re.IGNORECASE | re.DOTALL):
            fila_html = m_tr.group(1)
            m_link = re.search(
                r'<a[^>]+href=["\'][^"\']*mod/assign/view\.php\?id=(\d+)[^"\']*["\'][^>]*>(.*?)</a>',
                fila_html,
                re.IGNORECASE | re.DOTALL,
            )
            if not m_link:
                continue
            cmid = int(m_link.group(1))
            if cmid in vistos:
                continue
            vistos.add(cmid)
            nombre = html_a_texto(m_link.group(2)) or f"Tarea_{cmid}"

            celdas = [
                html_a_texto(c)
                for c in re.findall(r"<td\b[^>]*>(.*?)</td>", fila_html, re.IGNORECASE | re.DOTALL)
            ]
            duedate = 0
            num_enviados: int | None = None
            for celda in celdas:
                if duedate == 0:
                    ts = parsear_fecha_moodle(celda)
                    if ts > 0:
                        duedate = ts
                        continue
                if re.fullmatch(r"\d+", celda.strip()):
                    num_enviados = int(celda.strip())

            tareas.append(
                {
                    "id": cmid,
                    "cmid": cmid,
                    "name": nombre,
                    "duedate": duedate,
                    "num_enviados": num_enviados,
                }
            )

        return tareas

    def detalle_tarea(self, cmid: int) -> dict[str, Any]:
        """Lee enunciado, adjuntos, fecha límite y número de enviados en /mod/assign/view.php."""
        self.iniciar_sesion()
        raw, _, _ = self._get(f"{self.base_url}/mod/assign/view.php?id={cmid}")
        pag = raw.decode("utf-8", errors="replace")

        # Descripción de la tarea (soporta <div> anidados)
        parser_intro = _ExtractorDivPorClase(("activity-description", "intro"))
        parser_intro.feed(pag)
        parser_intro.close()
        intro_html = parser_intro.encontrado

        # Fecha límite en la página de detalle (por si index.php no la mostraba)
        duedate = 0
        m_due = re.search(
            r"(?:Fecha de entrega|Cierre|Due date|Vencimiento)\s*:?\s*</(?:strong|th|dt|div|span)>\s*(?:<[^>]+>\s*)*([^<\n]+)",
            pag,
            re.IGNORECASE,
        )
        if m_due:
            duedate = parsear_fecha_moodle(m_due.group(1))

        # Número de entregas enviadas
        num_enviados: int | None = None
        m_env = re.search(
            r"(?:Enviados|Submitted)\s*</t[hd]>\s*<td[^>]*>\s*(\d+)",
            pag,
            re.IGNORECASE | re.DOTALL,
        )
        if m_env:
            num_enviados = int(m_env.group(1))

        # Adjuntos del enunciado (/pluginfile.php/.../introattachment/...)
        adjuntos: list[dict[str, str]] = []
        urls_vistas: set[str] = set()
        for m_adj in re.finditer(
            r'<a[^>]+href=["\']([^"\']*pluginfile\.php[^"\']*introattachment[^"\']*)["\'][^>]*>(.*?)</a>',
            pag,
            re.IGNORECASE | re.DOTALL,
        ):
            furl = html.unescape(m_adj.group(1))
            if furl in urls_vistas:
                continue
            urls_vistas.add(furl)
            fname = html_a_texto(m_adj.group(2)) or Path(urllib.parse.urlparse(furl).path).name
            fname = urllib.parse.unquote(fname).strip()
            if fname:
                adjuntos.append({"filename": fname, "fileurl": furl})

        return {
            "intro": intro_html,
            "duedate": duedate,
            "num_enviados": num_enviados,
            "introattachments": adjuntos,
        }

    def descargar_archivo(self, fileurl: str, destino: Path) -> Path:
        self.iniciar_sesion()
        url_segura = _validar_mismo_origen(self.base_url, fileurl)
        data, _, _ = self._get(url_segura)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(data)
        return destino

    def descargar_zip_entregas(self, cmid: int, destino_zip: Path) -> bool:
        """Descarga el ZIP oficial 'Descargar todas las entregas' de Moodle."""
        self.iniciar_sesion()
        url = f"{self.base_url}/mod/assign/view.php?id={cmid}&action=downloadall"
        data, _, _ = self._get(url)
        if len(data) < 4 or data[:2] != b"PK":
            return False
        destino_zip.parent.mkdir(parents=True, exist_ok=True)
        destino_zip.write_bytes(data)
        return True

    def descargar_hoja_calificaciones(self, cmid: int, destino_csv: Path) -> bool:
        """Intenta descargar la Hoja de calificaciones CSV oficial de Moodle (si está habilitada)."""
        self.iniciar_sesion()
        url = f"{self.base_url}/mod/assign/view.php?id={cmid}&action=downloadgradingworksheet"
        try:
            data, ctype, _ = self._get(url)
        except Exception:
            return False
        if "text/html" in ctype.lower() or data.lstrip().startswith((b"<!DOCTYPE", b"<html", b"<HTML")):
            return False
        if len(data) < 20:
            return False
        destino_csv.parent.mkdir(parents=True, exist_ok=True)
        destino_csv.write_bytes(data)
        return True


def _codificar_credencial(texto: str, permitir_b64: bool | None = None) -> str:
    return proteger_secreto(texto, permitir_b64=permitir_b64)


def _decodificar_credencial(valor: str, permitir_b64: bool | None = None) -> str:
    return desproteger_secreto(valor, permitir_b64=permitir_b64)


def _resolver_token_moodle(cfg: dict[str, Any]) -> str:
    """Obtiene el token API priorizando ``MOODLE_TOKEN`` sobre ``config_moodle.json``."""
    env_tok = os.environ.get("MOODLE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if cfg.get("token_protegido"):
        return _decodificar_credencial(str(cfg["token_protegido"]))
    return str(cfg.get("token", "")).strip()


def _resolver_password_moodle(cfg: dict[str, Any]) -> str:
    """Obtiene la contraseña web priorizando ``MOODLE_PASSWORD`` sobre ``config_moodle.json``."""
    env_pwd = os.environ.get("MOODLE_PASSWORD", "")
    if env_pwd:
        return env_pwd
    if cfg.get("password_protegida"):
        return _decodificar_credencial(str(cfg["password_protegida"]))
    if cfg.get("password_b64"):
        return _decodificar_credencial(str(cfg["password_b64"]))
    return str(cfg.get("password", ""))


class MoodleClient:
    """Cliente minimalista para la API REST oficial de Moodle (stdlib)."""

    def __init__(
        self,
        moodle_url: str,
        token: str,
        timeout: int = 45,
        verificar_ssl: bool = True,
    ) -> None:
        self.base_url = normalizar_url_moodle(moodle_url)
        self.token = token.strip()
        self.timeout = timeout
        self._ssl_ctx: ssl.SSLContext | None = None
        if not verificar_ssl:
            self._ssl_ctx = ssl._create_unverified_context()
        self._opener = _crear_opener(self.base_url, self._ssl_ctx)

    @staticmethod
    def obtener_token(
        moodle_url: str,
        username: str,
        password: str,
        service: str = "moodle_mobile_webservice",
        timeout: int = 30,
        verificar_ssl: bool = True,
    ) -> str:
        """Obtiene un token oficial de Moodle sin almacenar la contraseña."""
        url = f"{normalizar_url_moodle(moodle_url)}/login/token.php"
        data = urllib.parse.urlencode(
            {"username": username, "password": password, "service": service}
        ).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        ctx = None if verificar_ssl else ssl._create_unverified_context()
        opener = _crear_opener(url, ctx)
        try:
            with opener.open(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise MoodleAPIError(f"No se pudo conectar con Moodle en {url}: {exc}") from exc

        if "token" in payload and payload["token"]:
            return str(payload["token"])
        err = payload.get("error") or payload.get("message") or str(payload)
        raise MoodleAPIError(
            f"Moodle no devolvió token para el servicio '{service}': {err}. "
            "Puedes copiar tu token manualmente en Moodle -> Preferencias -> Claves de seguridad."
        )

    def llamar(self, wsfunction: str, **params: Any) -> Any:
        url = f"{self.base_url}/webservice/rest/server.php"
        base_params = {
            "wstoken": self.token,
            "wsfunction": wsfunction,
            "moodlewsrestformat": "json",
        }
        pares = _aplanar_params({**base_params, **params})
        body = urllib.parse.urlencode(pares).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.URLError as exc:
            raise MoodleAPIError(f"Error de red llamando a {wsfunction}: {exc}") from exc

        datos = json.loads(raw) if raw.strip() else {}
        if isinstance(datos, dict) and ("exception" in datos or "errorcode" in datos):
            raise MoodleAPIError(
                f"Error Moodle en {wsfunction} ({datos.get('errorcode', '')}): "
                f"{datos.get('message', datos)}"
            )
        return datos

    def site_info(self) -> dict[str, Any]:
        return dict(self.llamar("core_webservice_get_site_info"))

    def cursos_usuario(self, userid: int) -> list[dict[str, Any]]:
        res = self.llamar("core_enrol_get_users_courses", userid=userid)
        return list(res) if isinstance(res, list) else []

    def tareas_de_cursos(self, course_ids: list[int]) -> list[dict[str, Any]]:
        res = self.llamar("mod_assign_get_assignments", courseids=course_ids)
        return list(res.get("courses", [])) if isinstance(res, dict) else []

    def usuarios_matriculados(self, course_id: int) -> dict[int, dict[str, Any]]:
        res = self.llamar("core_enrol_get_enrolled_users", courseid=course_id)
        mapa: dict[int, dict[str, Any]] = {}
        if isinstance(res, list):
            for u in res:
                if isinstance(u, dict) and "id" in u:
                    mapa[int(u["id"])] = u
        return mapa

    def entregas_de_tarea(self, assign_id: int) -> list[dict[str, Any]]:
        res = self.llamar("mod_assign_get_submissions", assignmentids=[assign_id])
        assignments = res.get("assignments", []) if isinstance(res, dict) else []
        if not assignments:
            return []
        return list(assignments[0].get("submissions", []))

    def mapeo_participantes(self, assign_id: int) -> dict[int, int]:
        """Devuelve {userid: participant_id} para nombrar carpetas compatibles con ZIP de Moodle."""
        try:
            res = self.llamar("mod_assign_get_user_mappings", assignmentids=[assign_id])
        except MoodleAPIError:
            return {}
        assignments = res.get("assignments", []) if isinstance(res, dict) else []
        if not assignments:
            return {}
        mapa: dict[int, int] = {}
        for m in assignments[0].get("mappings", []):
            if "userid" in m and "id" in m:
                mapa[int(m["userid"])] = int(m["id"])
        return mapa

    def descargar_archivo(self, fileurl: str, destino: Path) -> Path:
        url_segura = _validar_mismo_origen(self.base_url, fileurl)
        sep = "&" if "?" in url_segura else "?"
        url_auth = f"{url_segura}{sep}token={urllib.parse.quote(self.token)}"
        req = urllib.request.Request(url_auth, method="GET")
        destino.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                destino.write_bytes(resp.read())
        except urllib.error.URLError as exc:
            raise MoodleAPIError(f"Error descargando {fileurl}: {exc}") from exc
        return destino


def cargar_estado(ruta_estado: Path) -> dict[str, Any]:
    """Carga el registro incremental de tareas procesadas desde ``estado_moodle.json``.

    Args:
        ruta_estado: Ruta al archivo JSON de estado.

    Returns:
        Diccionario con la clave ``tareas`` (vacío si el archivo no existe o falla).
    """
    if ruta_estado.is_file():
        try:
            return json.loads(ruta_estado.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"tareas": {}}


def guardar_estado(ruta_estado: Path, estado: dict[str, Any]) -> None:
    """Guarda de forma atómica el estado de sincronización de tareas de Moodle.

    Args:
        ruta_estado: Ruta de destino de ``estado_moodle.json``.
        estado: Diccionario de estado a persistir.
    """
    escribir_json_atomico(ruta_estado, estado)


def _hash_carpetas_entregas(carpeta_entregas: Path) -> dict[str, str]:
    """Calcula una firma SHA-256 por subcarpeta de alumno para detectar reentregas modificadas."""
    firmas: dict[str, str] = {}
    if not carpeta_entregas.is_dir():
        return firmas
    for sub in sorted(carpeta_entregas.iterdir(), key=lambda p: p.name.lower()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        h = hashlib.sha256()
        for f in sorted(sub.rglob("*"), key=lambda p: str(p).lower()):
            if f.is_file() and not f.is_symlink():
                rel = str(f.relative_to(sub)).replace("\\", "/")
                h.update(rel.encode("utf-8", errors="replace"))
                h.update(b"\x00")
                try:
                    h.update(f.read_bytes())
                except OSError:
                    pass
                h.update(b"\x00")
        firmas[sub.name] = h.hexdigest()[:16]
    return firmas


def _invalidar_pdfs_modificados(carpeta_informes: Path, carpetas_cambiadas: set[str]) -> int:
    """Elimina los PDFs previos de alumnos cuya entrega fue modificada para forzar reevaluación."""
    if not carpetas_cambiadas or not carpeta_informes.is_dir():
        return 0
    eliminados = 0
    ruta_json = carpeta_informes / "resumen_evaluaciones.json"
    if ruta_json.is_file():
        try:
            regs = json.loads(ruta_json.read_text(encoding="utf-8"))
            if isinstance(regs, list):
                for r in regs:
                    if isinstance(r, dict) and r.get("carpeta_alumno") in carpetas_cambiadas:
                        ruta_pdf_raw = str(r.get("ruta_pdf", ""))
                        if ruta_pdf_raw:
                            cand = Path(ruta_pdf_raw)
                            if not cand.is_file():
                                cand = carpeta_informes / Path(ruta_pdf_raw.replace("\\", "/")).name
                            if cand.is_file():
                                cand.unlink()
                                eliminados += 1
        except Exception:
            pass

    for carp in carpetas_cambiadas:
        base_pdf = f"{nombre_archivo_seguro(limpiar_nombre_alumno(carp))}_evaluacion.pdf"
        cand = carpeta_informes / base_pdf
        if cand.is_file():
            cand.unlink()
            eliminados += 1
    return eliminados


def _ejecutar_evaluador_tarea(
    cfg: dict[str, Any],
    carpeta_base: Path,
    carpeta_mod: str,
    clave_mod: str,
    carpeta_tarea: Path,
    carpeta_entregas: Path,
    carpeta_informes: Path,
    ruta_enun: Path,
    nombre_tarea: str,
    forzar: bool,
    ruta_csv_moodle: Path | None = None,
    log_fh: IO[str] | None = None,
    perfil: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Construye el comando de evaluador.py respetando config_practica.json y redirigiendo logs."""
    wol_mac = str(cfg.get("wol_mac") or "").strip()
    if wol_mac:
        try:
            from wol_gpu import despertar_y_esperar_ollama

            despertar_y_esperar_ollama(
                mac=wol_mac,
                ollama_url=str(cfg.get("ollama_url") or "http://localhost:11434"),
                broadcast=str(cfg.get("wol_broadcast") or "255.255.255.255"),
                espera_max_s=int(cfg.get("wol_espera_segundos") or 120),
            )
        except Exception as exc:
            print(f"  [AVISO] Wake-on-LAN: {exc}", file=sys.stderr, flush=True)

    config_local = carpeta_tarea / "config_practica.json"
    cmd = [
        sys.executable,
        str(BASE_DIR / "evaluador.py"),
        "--entregas",
        str(carpeta_entregas),
        "--salida",
        str(carpeta_informes),
        "--paquete-moodle",
        "--cuaderno-modulo",
        str(carpeta_base / carpeta_mod),
    ]
    if ruta_csv_moodle is not None:
        cmd.extend(["--csv-moodle", str(ruta_csv_moodle)])

    cfg_local_datos: dict[str, Any] = {}
    if config_local.is_file():
        cmd.extend(["--config", str(config_local)])
        try:
            cfg_local_datos = json.loads(config_local.read_text(encoding="utf-8"))
        except Exception:
            cfg_local_datos = {}
    else:
        cmd.extend(["--plantilla", clave_mod])

    if not cfg_local_datos.get("enunciado") and not cfg_local_datos.get("archivo_enunciado"):
        cmd.extend(["--enunciado", str(ruta_enun)])
    if not cfg_local_datos.get("titulo_ejercicio"):
        cmd.extend(["--titulo", nombre_tarea])
    perfil_eff = (perfil or str(cfg.get("perfil_defecto") or "rapido")).strip().lower()
    if perfil_eff in ("rapido", "profundo"):
        cmd.extend(["--perfil", perfil_eff])
    env_ollama = obtener_config_ollama_entorno()
    modelo_usar = str(cfg.get("modelo") or env_ollama["modelo"]).strip()
    if env_ollama["modelo_env"]:
        modelo_usar = env_ollama["modelo"]
    elif perfil_eff == "profundo" and str(cfg.get("modelo_profundo") or "").strip():
        modelo_usar = str(cfg["modelo_profundo"]).strip()
    if not cfg_local_datos.get("modelo") and modelo_usar:
        cmd.extend(["--modelo", modelo_usar])
    if cfg.get("ollama_url") and not env_ollama["ollama_url_env"]:
        cmd.extend(["--ollama-url", str(cfg["ollama_url"])])
    if cfg.get("keep_alive") and not env_ollama["keep_alive_env"]:
        cmd.extend(["--keep-alive", str(cfg["keep_alive"])])
    if cfg.get("timeout") and not env_ollama["timeout_env"]:
        cmd.extend(["--timeout", str(int(cfg["timeout"]))])
    if cfg.get("num_ctx") and not env_ollama["num_ctx_env"]:
        cmd.extend(["--num-ctx", str(int(cfg["num_ctx"]))])
    if cfg.get("modelo_vision") and not env_ollama["modelo_vision_env"]:
        cmd.extend(["--modelo-vision", str(cfg["modelo_vision"])])
    if not config_local.is_file():
        cmd.extend(["--rubrica-tarea", str(carpeta_tarea / "rubrica_tarea.json")])
    if not forzar:
        cmd.append("--omitir-existentes")

    sys.stdout.flush()
    sys.stderr.flush()
    if log_fh is not None:
        log_fh.flush()
        return subprocess.run(cmd, stdout=log_fh, stderr=log_fh, check=False)  # type: ignore[arg-type]
    return subprocess.run(cmd, check=False)


def _extraer_archivos_y_texto_entrega(
    sub: dict[str, Any],
) -> tuple[list[dict[str, Any]], str]:
    archivos: list[dict[str, Any]] = []
    textos_online: list[str] = []
    for plugin in sub.get("plugins", []):
        ptype = str(plugin.get("type", "")).lower()
        if ptype == "file":
            for area in plugin.get("fileareas", []):
                for f in area.get("files", []):
                    if f.get("fileurl") and f.get("filename"):
                        archivos.append(f)
        elif ptype == "onlinetext":
            for ef in plugin.get("editorfields", []):
                txt = html_a_texto(str(ef.get("text", "")))
                if txt:
                    textos_online.append(txt)
    return archivos, "\n\n".join(textos_online).strip()


def construir_enunciado_tarea(
    cliente: MoodleClient,
    tarea: dict[str, Any],
    modulo_nombre: str,
    carpeta_tarea: Path,
) -> Path:
    """Crea enunciado.md combinando la descripción de Moodle y los PDFs/DOCX adjuntos."""
    nombre_tarea = str(tarea.get("name", "Tarea")).strip()
    intro_txt = html_a_texto(str(tarea.get("intro", "")))
    duedate = int(tarea.get("duedate", 0) or 0)
    fecha_limite = (
        datetime.fromtimestamp(duedate).strftime("%d/%m/%Y %H:%M") if duedate else "Sin fecha"
    )

    bloques: list[str] = [
        f"# {nombre_tarea}",
        f"**Módulo:** {modulo_nombre}  \n**Fecha límite de entrega:** {fecha_limite}",
    ]
    if intro_txt:
        bloques.append("## Descripción de la tarea\n\n" + intro_txt)

    adjuntos = list(tarea.get("introattachments", []) or [])
    if adjuntos:
        dir_adj = carpeta_tarea / "adjuntos_enunciado"
        dir_adj.mkdir(parents=True, exist_ok=True)
        for adj in adjuntos:
            fname = str(adj.get("filename", "")).strip()
            furl = str(adj.get("fileurl", "")).strip()
            if not fname or not furl:
                continue
            destino = dir_adj / nombre_archivo_seguro(fname)
            # Conservar extensión original
            ext_orig = Path(fname).suffix
            if ext_orig and not destino.name.lower().endswith(ext_orig.lower()):
                destino = dir_adj / f"{nombre_archivo_seguro(Path(fname).stem)}{ext_orig}"
            try:
                cliente.descargar_archivo(furl, destino)
                if destino.suffix.lower() in (".pdf", ".docx", ".odt", ".md", ".txt", ".html", ".htm"):
                    txt_adj = extraer_texto_enunciado(destino)
                    if txt_adj:
                        bloques.append(f"## Documento adjunto: {fname}\n\n{txt_adj}")
            except Exception as exc:
                print(f"    [AVISO] No se pudo descargar adjunto '{fname}': {exc}", file=sys.stderr)

    ruta_enun = carpeta_tarea / "enunciado.md"
    ruta_enun.write_text("\n\n".join(bloques).strip() + "\n", encoding="utf-8")
    return ruta_enun


def descargar_entregas_tarea(
    cliente: MoodleClient,
    tarea: dict[str, Any],
    usuarios: dict[int, dict[str, Any]],
    entregas: list[dict[str, Any]],
    carpeta_entregas: Path,
) -> tuple[int, dict[str, int]]:
    """Descarga entregas enviadas en subcarpetas compatibles con el ZIP de Moodle."""
    assign_id = int(tarea["id"])
    mapeo = cliente.mapeo_participantes(assign_id)
    carpeta_entregas.mkdir(parents=True, exist_ok=True)

    descargados = 0
    firmas: dict[str, int] = {}

    for sub in entregas:
        estado = str(sub.get("status", "")).lower()
        if estado != "submitted":
            continue
        uid = int(sub.get("userid", 0) or 0)
        if not uid:
            continue

        archivos, texto_online = _extraer_archivos_y_texto_entrega(sub)
        if not archivos and not texto_online:
            continue

        info_u = usuarios.get(uid, {})
        nombre = _nombre_alumno_moodle(
            str(info_u.get("fullname") or f"Usuario {uid}")
        )
        participant_id = mapeo.get(uid, uid)
        carpeta_alumno = carpeta_entregas / f"{nombre}_{participant_id}_assignsubmission_file"
        carpeta_alumno.mkdir(parents=True, exist_ok=True)

        for f in archivos:
            fname = Path(str(f["filename"])).name
            furl = str(f["fileurl"])
            destino = carpeta_alumno / fname
            try:
                cliente.descargar_archivo(furl, destino)
            except Exception as exc:
                print(f"    [AVISO] Fallo descargando {fname} de {nombre}: {exc}", file=sys.stderr)

        if texto_online:
            (carpeta_alumno / "texto_en_linea.txt").write_text(texto_online + "\n", encoding="utf-8")

        firmas[str(uid)] = int(sub.get("timemodified", 0) or 0)
        descargados += 1

    return descargados, firmas


def _sincronizar_modo_web(
    cfg: dict[str, Any],
    ruta_estado: Path,
    ahora: int,
    minutos_gracia: int,
    dias_atras: int,
    carpeta_base: Path,
    cursos_activos: dict[int, dict[str, Any]],
    listar_pendientes: bool,
    solo_descargar: bool,
    forzar: bool,
    incluir_antiguas: bool,
    filtro_tarea: int | None,
    log_fh: IO[str] | None = None,
    perfil: str | None = None,
) -> dict[str, Any]:
    """Sincroniza y evalúa usando sesión web directa (cookie MoodleSession, sin API REST)."""
    usuario = str(cfg.get("usuario", "")).strip()
    clave = _resolver_password_moodle(cfg)
    if not usuario or not clave:
        raise ValueError(
            "Faltan usuario/contraseña para el modo web (config_moodle.json o "
            "variable de entorno MOODLE_PASSWORD). Ejecuta 'Configurar_Moodle.bat'."
        )

    cliente = MoodleWebClient(
        moodle_url=str(cfg["moodle_url"]),
        username=usuario,
        password=clave,
        timeout=int(cfg.get("timeout_moodle", 60)),
        verificar_ssl=bool(cfg.get("verificar_ssl", True)),
    )
    cliente.iniciar_sesion()

    estado = cargar_estado(ruta_estado)
    estado_tareas: dict[str, Any] = estado.setdefault("tareas", {})
    resumen = {
        "tareas_vencidas_detectadas": 0,
        "tareas_procesadas": 0,
        "tareas_omitidas_ya_evaluadas": 0,
        "tareas_con_error": 0,
        "detalle": [],
    }
    ollama_verificado = False

    print("=" * 72)
    print("  SINCRONIZADOR AUTOMÁTICO MOODLE (SESIÓN WEB) -> EVALUADOR DAM")
    print("=" * 72)
    print(f"  Moodle:  {cliente.base_url}")
    print(f"  Destino: {carpeta_base}")
    print(f"  Cursos:  {len(cursos_activos)} módulo(s) configurado(s)")
    print("=" * 72)

    for cid, info_c in sorted(cursos_activos.items()):
        clave_mod = str(info_c.get("modulo", "si")).strip().lower()
        carpeta_mod, nombre_mod = MODULOS_DAM.get(clave_mod, (clave_mod.upper(), clave_mod.upper()))
        carpeta_mod = str(info_c.get("carpeta") or carpeta_mod)

        try:
            tareas = cliente.tareas_de_curso(cid)
        except Exception as exc:
            print(f"  [ERROR] No se pudieron listar las tareas del curso {cid} [{carpeta_mod}]: {exc}", file=sys.stderr)
            resumen["tareas_con_error"] += 1
            continue

        for tarea in tareas:
            cmid = int(tarea["cmid"])
            if filtro_tarea is not None and cmid != filtro_tarea:
                continue

            nombre_tarea = str(tarea.get("name", f"Tarea_{cmid}")).strip()
            duedate = int(tarea.get("duedate", 0) or 0)
            detalle: dict[str, Any] | None = None
            if duedate <= 0:
                try:
                    detalle = cliente.detalle_tarea(cmid)
                    duedate = int(detalle.get("duedate", 0) or 0)
                except Exception:
                    duedate = 0

            if duedate <= 0:
                continue
            if duedate + (minutos_gracia * 60) > ahora:
                continue
            if not incluir_antiguas and (ahora - duedate) > (dias_atras * 86400):
                continue

            resumen["tareas_vencidas_detectadas"] += 1
            fecha_prefijo = datetime.fromtimestamp(duedate).strftime("%Y-%m-%d")
            slug_tarea = f"{fecha_prefijo}_{_carpeta_segura(nombre_tarea)}_id{cmid}"
            carpeta_tarea = carpeta_base / carpeta_mod / slug_tarea
            carpeta_entregas = carpeta_tarea / "entregas"
            carpeta_informes = carpeta_tarea / "informes_evaluacion"

            if detalle is None:
                try:
                    detalle = cliente.detalle_tarea(cmid)
                except Exception:
                    detalle = {"intro": "", "introattachments": [], "num_enviados": tarea.get("num_enviados")}

            num_env = detalle.get("num_enviados")
            if num_env is None:
                num_env = tarea.get("num_enviados")
            if num_env == 0:
                print(
                    f"  [SIN ENTREGAS] [{carpeta_mod}] {nombre_tarea} "
                    f"(venció {fecha_prefijo}, 0 alumnos entregados)"
                )
                continue

            clave_estado = f"web_{cmid}"
            prev = estado_tareas.get(clave_estado, {})
            if (
                listar_pendientes
                and not forzar
                and prev.get("completada") is True
                and num_env is not None
                and prev.get("num_entregas") == num_env
            ):
                resumen["tareas_omitidas_ya_evaluadas"] += 1
                print(
                    f"  [OMITIDA] [{carpeta_mod}] {nombre_tarea} "
                    f"(venció {fecha_prefijo}, {num_env} entrega/s ya evaluadas)"
                )
                continue

            if listar_pendientes:
                print(
                    f"\n  [PENDIENTE] [{carpeta_mod}] {nombre_tarea} "
                    f"| venció: {fecha_prefijo} | entregas: {num_env if num_env is not None else '?'}"
                )
                resumen["detalle"].append(
                    {
                        "modulo": carpeta_mod,
                        "assign_id": cmid,
                        "tarea": nombre_tarea,
                        "duedate": fecha_prefijo,
                        "entregas": num_env,
                        "carpeta": str(carpeta_tarea),
                    }
                )
                continue

            carpeta_tarea.mkdir(parents=True, exist_ok=True)
            ruta_zip = carpeta_tarea / "entregas_moodle.zip"
            ruta_zip_tmp = carpeta_tarea / ".entregas_moodle.zip.tmp"
            if not cliente.descargar_zip_entregas(cmid, ruta_zip_tmp):
                ruta_zip_tmp.unlink(missing_ok=True)
                print(
                    f"    [SIN ENTREGAS] Moodle no devolvió entregas descargables para '{nombre_tarea}'."
                )
                continue
            os.replace(ruta_zip_tmp, ruta_zip)

            zip_hash = hashlib.sha256(ruta_zip.read_bytes()).hexdigest()[:16]
            if not forzar and prev.get("completada") is True and prev.get("zip_hash") == zip_hash:
                resumen["tareas_omitidas_ya_evaluadas"] += 1
                print(
                    f"  [OMITIDA] [{carpeta_mod}] {nombre_tarea} "
                    f"(venció {fecha_prefijo}, sin cambios)"
                )
                continue

            print(
                f"\n  [PENDIENTE] [{carpeta_mod}] {nombre_tarea} "
                f"| venció: {fecha_prefijo} | entregas: {num_env if num_env is not None else '?'}"
            )

            # Extraer ZIP oficial en carpeta temporal y reemplazar entregas de forma segura
            carpeta_extraida, tmpdir = preparar_fuente_entregas(ruta_zip)
            tmp_entregas = carpeta_tarea / ".entregas_tmp"
            old_entregas = carpeta_tarea / ".entregas_old"
            try:
                if tmp_entregas.exists():
                    shutil.rmtree(tmp_entregas)
                shutil.copytree(carpeta_extraida, tmp_entregas)
            finally:
                if tmpdir is not None:
                    tmpdir.cleanup()

            prev_firmas_c = (
                prev.get("firmas_carpetas")
                if isinstance(prev.get("firmas_carpetas"), dict)
                else _hash_carpetas_entregas(carpeta_entregas)
            )
            firmas_carpetas = _hash_carpetas_entregas(tmp_entregas)
            carpetas_cambiadas = {
                k for k, h in firmas_carpetas.items() if prev_firmas_c.get(k) != h
            }

            if old_entregas.exists():
                shutil.rmtree(old_entregas)
            if carpeta_entregas.exists():
                carpeta_entregas.rename(old_entregas)
            tmp_entregas.rename(carpeta_entregas)
            if old_entregas.exists():
                shutil.rmtree(old_entregas)

            if not forzar and carpetas_cambiadas:
                inv = _invalidar_pdfs_modificados(carpeta_informes, carpetas_cambiadas)
                if inv:
                    print(f"    -> Reevaluando {inv} entrega(s) modificada(s) o nueva(s).")

            num_carpetas = sum(1 for p in carpeta_entregas.iterdir() if p.is_dir())
            print(f"    -> Descargadas {num_carpetas} entrega(s) en: {carpeta_entregas}")

            # Descargar enunciado (intro + adjuntos PDF/DOCX) y hoja CSV de Moodle (si está disponible)
            tarea_info = {
                "id": cmid,
                "name": nombre_tarea,
                "duedate": duedate,
                "intro": detalle.get("intro", ""),
                "introattachments": detalle.get("introattachments", []),
            }
            ruta_enun = construir_enunciado_tarea(cliente, tarea_info, nombre_mod, carpeta_tarea)

            ruta_csv_moodle = carpeta_tarea / "hoja_calificaciones_moodle.csv"
            tiene_csv_moodle = cliente.descargar_hoja_calificaciones(cmid, ruta_csv_moodle)
            if tiene_csv_moodle:
                print(f"    -> Hoja de calificaciones Moodle descargada: {ruta_csv_moodle.name}")

            if solo_descargar:
                resumen["tareas_procesadas"] += 1
                resumen["detalle"].append(
                    {
                        "modulo": carpeta_mod,
                        "assign_id": cmid,
                        "tarea": nombre_tarea,
                        "carpeta": str(carpeta_tarea),
                        "estado": "descargada",
                    }
                )
                continue

            if not ollama_verificado:
                if not asegurar_ollama_activo(str(cfg.get("ollama_url") or "http://localhost:11434")):
                    print(
                        "    [AVISO] Ollama no respondió al arranque automático; se intentará conectar igualmente.",
                        file=sys.stderr,
                    )
                ollama_verificado = True

            print(f"    -> Evaluando [{carpeta_mod}] '{nombre_tarea}'...")
            proc = _ejecutar_evaluador_tarea(
                cfg=cfg,
                carpeta_base=carpeta_base,
                carpeta_mod=carpeta_mod,
                clave_mod=clave_mod,
                carpeta_tarea=carpeta_tarea,
                carpeta_entregas=carpeta_entregas,
                carpeta_informes=carpeta_informes,
                ruta_enun=ruta_enun,
                nombre_tarea=nombre_tarea,
                forzar=forzar,
                ruta_csv_moodle=ruta_csv_moodle if tiene_csv_moodle else None,
                log_fh=log_fh,
                perfil=perfil,
            )
            exito = proc.returncode == 0
            if exito:
                resumen["tareas_procesadas"] += 1
            else:
                resumen["tareas_con_error"] += 1

            estado_tareas[clave_estado] = {
                "modo": "web",
                "curso_id": cid,
                "modulo": clave_mod,
                "carpeta_modulo": carpeta_mod,
                "nombre_tarea": nombre_tarea,
                "duedate": duedate,
                "carpeta_tarea": str(carpeta_tarea),
                "ultima_ejecucion": datetime.now().isoformat(timespec="seconds"),
                "completada": exito,
                "num_entregas": num_env if num_env is not None else num_carpetas,
                "zip_hash": zip_hash,
                "firmas_carpetas": firmas_carpetas,
            }
            guardar_estado(ruta_estado, estado)
            resumen["detalle"].append(
                {
                    "modulo": carpeta_mod,
                    "assign_id": cmid,
                    "tarea": nombre_tarea,
                    "carpeta": str(carpeta_tarea),
                    "estado": "ok" if exito else f"error (rc={proc.returncode})",
                }
            )

    print("\n" + "=" * 72)
    print(
        f"  Resumen: {resumen['tareas_vencidas_detectadas']} vencida(s) | "
        f"{resumen['tareas_procesadas']} procesada(s) | "
        f"{resumen['tareas_omitidas_ya_evaluadas']} ya al día | "
        f"{resumen['tareas_con_error']} con error"
    )
    print("=" * 72)
    if resumen["tareas_procesadas"] > 0 and not listar_pendientes:
        notificar_windows(
            "Evaluador DAM · Moodle",
            f"Evaluación completada: {resumen['tareas_procesadas']} tarea(s) nueva(s) lista(s) para revisar.",
        )
    return resumen


def sincronizar_y_evaluar(
    cfg: dict[str, Any],
    ruta_estado: Path,
    ahora_ts: int | None = None,
    listar_pendientes: bool = False,
    solo_descargar: bool = False,
    forzar: bool = False,
    incluir_antiguas: bool = False,
    filtro_curso: int | None = None,
    filtro_tarea: int | None = None,
    log_fh: IO[str] | None = None,
    perfil: str | None = None,
) -> dict[str, Any]:
    """Ejecuta un ciclo completo de revisión de plazos, descarga y evaluación."""
    ahora = int(ahora_ts if ahora_ts is not None else time.time())
    minutos_gracia = int(cfg.get("minutos_gracia_tras_cierre", 15))
    dias_atras = int(cfg.get("dias_atras_max", 30))
    carpeta_base = Path(cfg.get("carpeta_base_evaluaciones", str(BASE_DIR / "evaluaciones_moodle")))
    if not carpeta_base.is_absolute():
        carpeta_base = (BASE_DIR / carpeta_base).resolve()

    cursos_cfg: dict[str, dict[str, Any]] = cfg.get("cursos", {})
    cursos_activos = {
        int(cid): info
        for cid, info in cursos_cfg.items()
        if info.get("activo", True) and (filtro_curso is None or int(cid) == filtro_curso)
    }
    if not cursos_activos:
        raise ValueError(
            "No hay cursos activos configurados en config_moodle.json. "
            "Ejecuta 'python moodle_auto.py --configurar' primero."
        )

    token_cfg = _resolver_token_moodle(cfg)

    with _bloqueo_instancia(ruta_estado.with_suffix(".lock")):
        if str(cfg.get("modo", "")).lower() == "web" or (not token_cfg and cfg.get("usuario")):
            return _sincronizar_modo_web(
                cfg=cfg,
                ruta_estado=ruta_estado,
                ahora=ahora,
                minutos_gracia=minutos_gracia,
                dias_atras=dias_atras,
                carpeta_base=carpeta_base,
                cursos_activos=cursos_activos,
                listar_pendientes=listar_pendientes,
                solo_descargar=solo_descargar,
                forzar=forzar,
                incluir_antiguas=incluir_antiguas,
                filtro_tarea=filtro_tarea,
                log_fh=log_fh,
                perfil=perfil,
            )

        cliente = MoodleClient(
            moodle_url=str(cfg["moodle_url"]),
            token=token_cfg,
            timeout=int(cfg.get("timeout_moodle", 45)),
            verificar_ssl=bool(cfg.get("verificar_ssl", True)),
        )

        estado = cargar_estado(ruta_estado)
        estado_tareas: dict[str, Any] = estado.setdefault("tareas", {})

        cursos_moodle = cliente.tareas_de_cursos(sorted(cursos_activos.keys()))
        resumen = {
            "tareas_vencidas_detectadas": 0,
            "tareas_procesadas": 0,
            "tareas_omitidas_ya_evaluadas": 0,
            "tareas_con_error": 0,
            "detalle": [],
        }
        ollama_verificado = False

        print("=" * 72)
        print("  SINCRONIZADOR AUTOMÁTICO MOODLE -> EVALUADOR DAM")
        print("=" * 72)
        print(f"  Moodle:  {cliente.base_url}")
        print(f"  Destino: {carpeta_base}")
        print(f"  Cursos:  {len(cursos_activos)} módulo(s) configurado(s)")
        print("=" * 72)

        for curso in cursos_moodle:
            cid = int(curso["id"])
            info_c = cursos_activos.get(cid)
            if not info_c:
                continue
            clave_mod = str(info_c.get("modulo", "si")).strip().lower()
            carpeta_mod, nombre_mod = MODULOS_DAM.get(clave_mod, (clave_mod.upper(), clave_mod.upper()))
            carpeta_mod = str(info_c.get("carpeta") or carpeta_mod)

            tareas = list(curso.get("assignments", []) or [])
            usuarios_cache: dict[int, dict[str, Any]] | None = None

            for tarea in tareas:
                aid = int(tarea["id"])
                if filtro_tarea is not None and aid != filtro_tarea:
                    continue

                nombre_tarea = str(tarea.get("name", f"Tarea_{aid}")).strip()
                duedate = int(tarea.get("duedate", 0) or 0)
                if duedate <= 0:
                    continue  # Sin fecha de entrega configurada
                if duedate + (minutos_gracia * 60) > ahora:
                    continue  # Aún no ha terminado el plazo de entrega
                if not incluir_antiguas and (ahora - duedate) > (dias_atras * 86400):
                    continue  # Demasiado antigua (fuera de la ventana dias_atras_max)

                resumen["tareas_vencidas_detectadas"] += 1
                fecha_prefijo = datetime.fromtimestamp(duedate).strftime("%Y-%m-%d")
                slug_tarea = f"{fecha_prefijo}_{_carpeta_segura(nombre_tarea)}_id{aid}"
                carpeta_tarea = carpeta_base / carpeta_mod / slug_tarea
                carpeta_entregas = carpeta_tarea / "entregas"
                carpeta_informes = carpeta_tarea / "informes_evaluacion"

                entregas = cliente.entregas_de_tarea(aid)
                firmas_actuales = {
                    str(int(s["userid"])): int(s.get("timemodified", 0) or 0)
                    for s in entregas
                    if str(s.get("status", "")).lower() == "submitted" and s.get("userid")
                }

                prev = estado_tareas.get(str(aid), {})
                prev_firmas = prev.get("firmas_entregas", {})
                ya_al_dia = (
                    not forzar
                    and prev.get("completada") is True
                    and prev_firmas == firmas_actuales
                )

                if ya_al_dia:
                    resumen["tareas_omitidas_ya_evaluadas"] += 1
                    print(
                        f"  [OMITIDA] [{carpeta_mod}] {nombre_tarea} "
                        f"(vencio {fecha_prefijo}, {len(firmas_actuales)} entrega/s ya evaluadas)"
                    )
                    continue

                if not firmas_actuales:
                    print(
                        f"  [SIN ENTREGAS] [{carpeta_mod}] {nombre_tarea} "
                        f"(vencio {fecha_prefijo}, 0 alumnos entregados)"
                    )
                    continue

                print(
                    f"\n  [PENDIENTE] [{carpeta_mod}] {nombre_tarea} "
                    f"| venció: {fecha_prefijo} | entregas: {len(firmas_actuales)}"
                )
                if listar_pendientes:
                    resumen["detalle"].append(
                        {
                            "modulo": carpeta_mod,
                            "assign_id": aid,
                            "tarea": nombre_tarea,
                            "duedate": fecha_prefijo,
                            "entregas": len(firmas_actuales),
                            "carpeta": str(carpeta_tarea),
                        }
                    )
                    continue

                if usuarios_cache is None:
                    usuarios_cache = cliente.usuarios_matriculados(cid)

                prev_firmas_c = (
                    prev.get("firmas_carpetas")
                    if isinstance(prev.get("firmas_carpetas"), dict)
                    else _hash_carpetas_entregas(carpeta_entregas)
                )

                carpeta_tarea.mkdir(parents=True, exist_ok=True)
                ruta_enun = construir_enunciado_tarea(cliente, tarea, nombre_mod, carpeta_tarea)
                num_desc, firmas_desc = descargar_entregas_tarea(
                    cliente, tarea, usuarios_cache, entregas, carpeta_entregas
                )
                print(f"    -> Descargadas {num_desc} entrega(s) en: {carpeta_entregas}")

                if num_desc == 0:
                    continue

                firmas_carpetas = _hash_carpetas_entregas(carpeta_entregas)
                carpetas_cambiadas = {
                    k for k, h in firmas_carpetas.items() if prev_firmas_c.get(k) != h
                }
                uids_cambiados = {
                    uid
                    for uid, ts in firmas_actuales.items()
                    if uid in prev_firmas and prev_firmas[uid] != ts
                }
                if uids_cambiados and carpeta_entregas.is_dir():
                    for uid in uids_cambiados:
                        info_u = usuarios_cache.get(int(uid), {})
                        nom_u = _nombre_alumno_moodle(
                            str(info_u.get("fullname") or f"Usuario {uid}")
                        )
                        for p_sub in carpeta_entregas.iterdir():
                            if p_sub.is_dir() and p_sub.name.startswith(f"{nom_u}_"):
                                carpetas_cambiadas.add(p_sub.name)

                if not forzar and carpetas_cambiadas:
                    inv = _invalidar_pdfs_modificados(carpeta_informes, carpetas_cambiadas)
                    if inv:
                        print(f"    -> Reevaluando {inv} entrega(s) modificada(s) o nueva(s).")

                if solo_descargar:
                    resumen["tareas_procesadas"] += 1
                    resumen["detalle"].append(
                        {
                            "modulo": carpeta_mod,
                            "assign_id": aid,
                            "tarea": nombre_tarea,
                            "carpeta": str(carpeta_tarea),
                            "estado": "descargada",
                        }
                    )
                    continue

                if not ollama_verificado:
                    if not asegurar_ollama_activo(str(cfg.get("ollama_url") or "http://localhost:11434")):
                        print(
                            "    [AVISO] Ollama no respondió al arranque automático; se intentará conectar igualmente.",
                            file=sys.stderr,
                        )
                    ollama_verificado = True

                print(f"    -> Evaluando [{carpeta_mod}] '{nombre_tarea}'...")
                proc = _ejecutar_evaluador_tarea(
                    cfg=cfg,
                    carpeta_base=carpeta_base,
                    carpeta_mod=carpeta_mod,
                    clave_mod=clave_mod,
                    carpeta_tarea=carpeta_tarea,
                    carpeta_entregas=carpeta_entregas,
                    carpeta_informes=carpeta_informes,
                    ruta_enun=ruta_enun,
                    nombre_tarea=nombre_tarea,
                    forzar=forzar,
                    log_fh=log_fh,
                    perfil=perfil,
                )
                exito = proc.returncode == 0
                if exito:
                    resumen["tareas_procesadas"] += 1
                else:
                    resumen["tareas_con_error"] += 1

                estado_tareas[str(aid)] = {
                    "curso_id": cid,
                    "modulo": clave_mod,
                    "carpeta_modulo": carpeta_mod,
                    "nombre_tarea": nombre_tarea,
                    "duedate": duedate,
                    "carpeta_tarea": str(carpeta_tarea),
                    "ultima_ejecucion": datetime.now().isoformat(timespec="seconds"),
                    "completada": exito,
                    "num_entregas": num_desc,
                    "firmas_entregas": firmas_desc,
                    "firmas_carpetas": firmas_carpetas,
                }
                guardar_estado(ruta_estado, estado)
                resumen["detalle"].append(
                    {
                        "modulo": carpeta_mod,
                        "assign_id": aid,
                        "tarea": nombre_tarea,
                        "carpeta": str(carpeta_tarea),
                        "estado": "ok" if exito else f"error (rc={proc.returncode})",
                    }
                )

        print("\n" + "=" * 72)
        print(
            f"  Resumen: {resumen['tareas_vencidas_detectadas']} vencida(s) | "
            f"{resumen['tareas_procesadas']} procesada(s) | "
            f"{resumen['tareas_omitidas_ya_evaluadas']} ya al día | "
            f"{resumen['tareas_con_error']} con error"
        )
        print("=" * 72)
        if resumen["tareas_procesadas"] > 0 and not listar_pendientes:
            notificar_windows(
                "Evaluador DAM · Moodle",
                f"Evaluación completada: {resumen['tareas_procesadas']} tarea(s) nueva(s) lista(s) para revisar.",
            )
        return resumen


def _guardar_secreto_asistente(secreto: str, nombre_env: str) -> str:
    """Protege una credencial en el asistente pidiendo opt-in explícito si no hay DPAPI."""
    try:
        return _codificar_credencial(secreto)
    except RuntimeError:
        print(
            "\n[AVISO de seguridad] Este entorno no dispone de cifrado DPAPI de Windows.\n"
            "  Base64 es solo codificación reversible (NO cifrado).\n"
            f"  Recomendación: deja el campo vacío en config_moodle.json y define {nombre_env}\n"
            "  como variable de entorno (o en un EnvironmentFile con permisos 0600)."
        )
        resp = input(
            f"¿Guardar igualmente en config_moodle.json codificado en Base64 (chmod 0600)? [s/N] "
            f"(N = dejar vacío para usar {nombre_env}): "
        ).strip().lower()
        if resp in ("s", "si", "sí", "y", "yes"):
            return _codificar_credencial(secreto, permitir_b64=True)
        print(f"  -> Campo dejado vacío. Define {nombre_env} antes de ejecutar moodle_auto.py.")
        return ""


def asistente_configuracion(ruta_cfg: Path) -> int:
    """Asistente interactivo para conectar con tu Moodle y mapear los 7 módulos DAM."""
    print("=" * 72)
    print("  CONFIGURACIÓN INICIAL · MOODLE AUTOMÁTICO PARA DAM")
    print("=" * 72)
    url_defecto = os.environ.get("EVALUADOR_MOODLE_URL", "https://moodle.ejemplo.es")
    url_raw = input(f"URL de tu Moodle [{url_defecto}]: ").strip() or url_defecto
    url = normalizar_url_moodle(url_raw)
    if not url:
        print("Cancelado: la URL no puede estar vacía.")
        return 1
    print(f"  -> URL base detectada: {url}")

    print("\n¿Cómo quieres conectar con Moodle?")
    print("  1) Sesión web directa con usuario y contraseña (RECOMENDADO: NO requiere activar API ni tokens)")
    print("  2) Token de servicios web (si tienes API REST / Claves de seguridad activado)")
    modo_sel = input("Elige 1 o 2 [1]: ").strip() or "1"

    modo_guardado = "web"
    token = ""
    usuario = ""
    clave = ""

    if modo_sel == "2":
        modo_guardado = "api"
        token = input("Pega tu token de Moodle: ").strip()
        cliente_api = MoodleClient(url, token)
        try:
            info = cliente_api.site_info()
            userid = int(info["userid"])
            print(f"\nConectado como: {info.get('fullname', '')} ({info.get('sitename', '')})")
            cursos = cliente_api.cursos_usuario(userid)
        except MoodleAPIError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
    else:
        usuario = input("Usuario de Moodle: ").strip()
        clave = getpass.getpass("Contraseña de Moodle: ")
        cliente_web = MoodleWebClient(url, usuario, clave)
        try:
            cliente_web.iniciar_sesion()
            print("  -> Sesión iniciada correctamente en Moodle (sin necesidad de API).")
            cursos = cliente_web.listar_cursos()
        except MoodleAPIError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1

    print("\nCursos detectados en tu cuenta de Moodle:")
    for c in cursos:
        print(f"  ID {c['id']:>5} | {c.get('shortname', ''):18s} | {c.get('fullname', '')}")

    print("\nAsigna cada curso que quieras vigilar a una clave de módulo:")
    print(f"  Claves disponibles: {', '.join(MODULOS_DAM.keys())} (pulsa Enter para ignorar curso)\n")

    cursos_cfg: dict[str, dict[str, Any]] = {}
    for c in cursos:
        resp = input(f"  [{c['id']}] {c.get('fullname', '')} -> módulo [Enter=ignorar]: ").strip().lower()
        if not resp:
            continue
        if resp not in MODULOS_DAM:
            print(f"    Clave '{resp}' no reconocida, se omite.")
            continue
        carpeta_mod, _ = MODULOS_DAM[resp]
        cursos_cfg[str(c["id"])] = {
            "nombre_moodle": c.get("fullname", ""),
            "modulo": resp,
            "carpeta": carpeta_mod,
            "activo": True,
        }

    carpeta_def = str(BASE_DIR.parent / "evaluaciones_moodle")
    carpeta_base = input(f"\nCarpeta donde guardar Módulo/Tarea [{carpeta_def}]: ").strip() or carpeta_def
    modelo = input(f"Modelo local de Ollama [{DEFAULT_OLLAMA_MODEL}]: ").strip() or DEFAULT_OLLAMA_MODEL
    dias_raw = input("Evaluar tareas vencidas de los últimos N días [30]: ").strip() or "30"
    try:
        dias_int = max(1, int(dias_raw))
    except ValueError:
        print("  [AVISO] Valor de días no válido; se usará 30 por defecto.")
        dias_int = 30

    cfg: dict[str, Any] = {
        "modo": modo_guardado,
        "moodle_url": url,
        "verificar_ssl": True,
        "carpeta_base_evaluaciones": carpeta_base,
        "modelo": modelo,
        "ollama_url": "http://localhost:11434",
        "dias_atras_max": dias_int,
        "minutos_gracia_tras_cierre": 15,
        "cursos": cursos_cfg,
    }
    if modo_guardado == "web":
        cfg["usuario"] = usuario
        cfg["password_protegida"] = _guardar_secreto_asistente(clave, "MOODLE_PASSWORD")
    else:
        cfg["token_protegido"] = _guardar_secreto_asistente(token, "MOODLE_TOKEN")
    escribir_json_atomico(ruta_cfg, cfg)
    restringir_permisos_archivo_windows(ruta_cfg)
    print(f"\nConfiguración guardada en: {ruta_cfg}")
    print("Prueba ahora con: Sincronizar_y_Evaluar_Moodle.bat --listar-pendientes")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Descarga y evalúa automáticamente tareas vencidas de Moodle por módulo y tarea."
    )
    parser.add_argument(
        "--config",
        type=str,
        default=str(CONFIG_DEFECTO),
        help=f"Ruta a config_moodle.json (por defecto: {CONFIG_DEFECTO.name}).",
    )
    parser.add_argument(
        "--estado",
        type=str,
        default=str(ESTADO_DEFECTO),
        help=f"Ruta al registro de tareas evaluadas (por defecto: {ESTADO_DEFECTO.name}).",
    )
    parser.add_argument(
        "--configurar",
        action="store_true",
        help="Lanza el asistente interactivo inicial para conectar con Moodle y elegir tus cursos.",
    )
    parser.add_argument(
        "--listar-pendientes",
        action="store_true",
        help="Muestra las tareas vencidas pendientes sin descargar ni llamar a Ollama.",
    )
    parser.add_argument(
        "--solo-descargar",
        action="store_true",
        help="Descarga y organiza enunciados y entregas por Módulo/Tarea sin evaluar aún.",
    )
    parser.add_argument(
        "--forzar",
        action="store_true",
        help="Vuelve a descargar y reevaluar tareas aunque ya figuren como completadas.",
    )
    parser.add_argument(
        "--incluir-antiguas",
        action="store_true",
        help="Ignora el límite dias_atras_max e incluye todas las tareas vencidas.",
    )
    parser.add_argument("--curso", type=int, help="Procesa solo este ID de curso de Moodle.")
    parser.add_argument("--tarea", type=int, help="Procesa solo este ID de tarea de Moodle.")
    parser.add_argument(
        "--perfil",
        choices=["rapido", "profundo"],
        default=None,
        help="Perfil de corrección ('rapido' día o 'profundo' noche con pensamiento y auditoría).",
    )
    parser.add_argument("--log", type=str, help="Archivo de registro donde añadir la salida UTF-8.")
    args = parser.parse_args()

    log_fh: IO[str] | None = None
    orig_stdout = sys.stdout
    orig_stderr = sys.stderr
    try:
        if args.log:
            ruta_log = Path(args.log).resolve()
            ruta_log.parent.mkdir(parents=True, exist_ok=True)
            _rotar_log_si_excede(ruta_log)
            log_fh = ruta_log.open("a", encoding="utf-8", buffering=1)
            log_fh.write(
                f"\n====================================================================\n"
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Inicio sincronización automática Moodle\n"
            )
            sys.stdout = log_fh
            sys.stderr = log_fh

        ruta_cfg = Path(args.config).resolve()
        if args.configurar:
            return asistente_configuracion(ruta_cfg)

        if not ruta_cfg.is_file():
            print(
                f"[ERROR] No existe {ruta_cfg}.\n"
                "Ejecuta primero 'Configurar_Moodle.bat' o 'python moodle_auto.py --configurar'.",
                file=sys.stderr,
            )
            return 1

        cfg = json.loads(ruta_cfg.read_text(encoding="utf-8"))
        perfil_cli = args.perfil
        if not perfil_cli:
            perfil_cli = (
                str(cfg.get("perfil_nocturno") or "profundo")
                if args.log
                else str(cfg.get("perfil_defecto") or "rapido")
            )
        try:
            resumen = sincronizar_y_evaluar(
                cfg=cfg,
                ruta_estado=Path(args.estado).resolve(),
                listar_pendientes=args.listar_pendientes,
                solo_descargar=args.solo_descargar,
                forzar=args.forzar,
                incluir_antiguas=args.incluir_antiguas,
                filtro_curso=args.curso,
                filtro_tarea=args.tarea,
                log_fh=log_fh,
                perfil=perfil_cli,
            )
        except Exception as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1

        return 0 if resumen["tareas_con_error"] == 0 else 2
    finally:
        sys.stdout = orig_stdout
        sys.stderr = orig_stderr
        if log_fh is not None:
            try:
                log_fh.flush()
                log_fh.close()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
