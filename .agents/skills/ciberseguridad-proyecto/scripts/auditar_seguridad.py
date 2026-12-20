#!/usr/bin/env python3
"""Auditor de ciberseguridad, secretos, análisis estático Python y RGPD.

Comprueba sin dependencias externas (solo biblioteca estándar):
  1. Presencia de ``.gitignore`` con reglas de secretos y archivo ``LICENSE``.
  2. Permisos POSIX ``0600`` si existe ``config_moodle.json`` en local.
  3. Secretos, tokens y claves privadas en el árbol actual y opcionalmente en
     el historial completo de Git (``--auditar-historial``).
  4. Análisis AST/regex de seguridad en código Python: ``shell=True``,
     ``eval``/``exec``, ``pickle.loads``, ``yaml.load`` inseguro, ``python -c``
     con interpolación, comparaciones ``==``/``!=`` sobre credenciales sin
     ``hmac.compare_digest``, binds ``0.0.0.0`` sin autenticación evidente y
     ``verify=False`` sin opt-in.
  5. Comprobación opcional de posibles datos personales (``--estricto-pii``).

Código de salida:
  0 -> Sin hallazgos críticos (pueden emitirse avisos).
  1 -> Se detectaron hallazgos críticos.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import stat
import subprocess
import sys
import urllib.parse
from pathlib import Path

EXTENSIONES_TEXTO = {
    ".py", ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".html", ".css", ".js", ".ts", ".sh", ".bat", ".ps1", ".xml", ".csv",
}

REGLAS_GITIGNORE_REQUERIDAS = (
    "config_moodle.json",
    "estado_moodle.json",
    ".env",
    "*.key",
    "*.pem",
)

PATRONES_SECRETOS: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub PAT clásico", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("GitHub PAT fine-grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Token Slack", re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b")),
    ("Clave privada PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    (
        "Credencial DPAPI/B64 real",
        re.compile(r'"(?:password_protegida|token_protegido)"\s*:\s*"[^"]{16,}"'),
    ),
    ("URL con credenciales embebidas", re.compile(r"https?://[^/\s:@]+:[^/\s:@]{6,}@")),
]

NOMBRES_SECRETO_COMPARACION = frozenset({
    "token",
    "csrf",
    "csrf_token",
    "x_panel_token",
    "password",
    "passwd",
    "pwd",
    "secret",
    "secreto",
    "api_key",
    "apikey",
    "auth_token",
    "auth_password",
    "moodle_token",
    "moodle_password",
    "wstoken",
})

RE_PII_EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
DOMINIOS_EMAIL_EJEMPLO = (
    "ejemplo.es",
    "ejemplo.com",
    "example.com",
    "example.org",
    "example.net",
    "centro.es",
    "test.local",
    "localhost",
)
RE_PII_DNI_NIE = re.compile(r"\b(?:[XYZ]\d{7}|\d{8})[A-HJ-NP-TV-Z]\b")
RE_PII_RUTA_USUARIO = re.compile(r"(?:/home/[a-zA-Z0-9._\-]+/|C:\\\\Users\\\\[^\\/\s\"']+[\\/])")

RE_PYTHON_C_INTERP = re.compile(
    r"""(?:\bpython3?\b|['"]-c['"]).*(?:f["']|\.format\(|%\s*\()""",
    re.IGNORECASE,
)

ARCHIVOS_AUTOEXCLUIDOS_REGEX = frozenset({
    "auditar_seguridad.py",
    "auditar_repo.py",
})


def _tiene_nosec(lineas: list[str], num_linea: int) -> bool:
    """Indica si una línea contiene el marcador explícito ``# nosec``."""
    if 1 <= num_linea <= len(lineas):
        return "# nosec" in lineas[num_linea - 1].lower()
    return False


def _listar_archivos_candidatos(repo: Path) -> list[Path]:
    """Lista archivos rastreados o no ignorados por Git (o recorrido local).

    Args:
        repo: Directorio raíz del repositorio.

    Returns:
        Lista ordenada de rutas a archivos existentes.
    """
    if (repo / ".git").exists():
        try:
            out = subprocess.check_output(
                ["git", "-C", str(repo), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                stderr=subprocess.DEVNULL,
            )
            archivos: list[Path] = []
            for raw in out.split(b"\x00"):
                if not raw:
                    continue
                p = repo / raw.decode("utf-8", errors="replace")
                if p.is_file():
                    archivos.append(p)
            return sorted(archivos)
        except Exception:
            pass

    archivos = []
    for p in sorted(repo.rglob("*")):
        if not p.is_file():
            continue
        if ".git" in p.relative_to(repo).parts:
            continue
        archivos.append(p)
    return archivos


def _es_nombre_secreto(node: ast.AST) -> bool:
    """Determina heurísticamente si un nodo AST representa un token o clave."""
    if isinstance(node, ast.Name):
        n = node.id.lower()
        return n in NOMBRES_SECRETO_COMPARACION or any(
            k in n for k in ("token", "password", "passwd", "api_key", "apikey", "secret", "csrf")
        )
    if isinstance(node, ast.Attribute):
        attr = node.attr.lower()
        return attr in NOMBRES_SECRETO_COMPARACION or any(
            k in attr for k in ("token", "password", "passwd", "api_key", "apikey", "secret", "csrf")
        )
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
            arg0 = node.args[0]
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                low = arg0.value.lower()
                return any(
                    k in low for k in ("x-panel-token", "authorization", "token", "password", "secret", "csrf")
                )
    return False


def _es_comparacion_literal_vacia_o_none(node: ast.AST) -> bool:
    """Indica si el lado comparado es una cadena vacía, ``None`` o booleano."""
    if isinstance(node, ast.Constant):
        if node.value is None or isinstance(node.value, bool):
            return True
        if isinstance(node.value, str) and (node.value == "" or len(node.value) < 4):
            return True
    return False


def _analizar_ast_python(
    src: str,
    rel: Path,
    es_test: bool,
) -> tuple[list[str], list[str]]:
    """Ejecuta análisis AST de seguridad sobre un fichero Python.

    Args:
        src: Contenido textual del fichero Python.
        rel: Ruta relativa para informar los hallazgos.
        es_test: ``True`` si el archivo es un módulo de pruebas.

    Returns:
        Tupla ``(criticos, avisos)``.
    """
    criticos: list[str] = []
    avisos: list[str] = []
    lineas = src.splitlines()
    if rel.name in ARCHIVOS_AUTOEXCLUIDOS_REGEX:
        return criticos, avisos

    try:
        tree = ast.parse(src, filename=rel.as_posix())
    except SyntaxError as exc:
        avisos.append(f"No se pudo parsear AST en {rel.as_posix()}: {exc.msg}")
        return criticos, avisos

    menciona_auth = any(
        k in src.lower() for k in ("auth_password", "basic auth", "hmac.compare_digest", "x-panel-token")
    )

    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", 0)
        if _tiene_nosec(lineas, lineno):
            continue

        if isinstance(node, ast.Call):
            func = node.func
            nombre_func = ""
            modulo_func = ""
            if isinstance(func, ast.Name):
                nombre_func = func.id
            elif isinstance(func, ast.Attribute):
                nombre_func = func.attr
                if isinstance(func.value, ast.Name):
                    modulo_func = func.value.id

            # 1) eval / exec
            if nombre_func in ("eval", "exec") and isinstance(func, ast.Name):
                if not es_test:
                    criticos.append(f"Uso peligroso de {nombre_func}() en {rel.as_posix()}:{lineno}")

            # 2) pickle.load / pickle.loads
            if modulo_func == "pickle" and nombre_func in ("load", "loads"):
                criticos.append(f"Deserialización insegura pickle.{nombre_func}() en {rel.as_posix()}:{lineno}")

            # 3) yaml.load sin SafeLoader
            if modulo_func == "yaml" and nombre_func == "load":
                loader_seguro = False
                for kw in node.keywords:
                    if kw.arg == "Loader":
                        loader_txt = ast.unparse(kw.value)
                        if "SafeLoader" in loader_txt or "BaseLoader" in loader_txt:
                            loader_seguro = True
                if not loader_seguro:
                    criticos.append(f"Uso inseguro de yaml.load() sin SafeLoader en {rel.as_posix()}:{lineno}")

            # 4) subprocess.* con shell=True
            if nombre_func in ("run", "Popen", "call", "check_call", "check_output"):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        criticos.append(f"Subproceso con shell=True en {rel.as_posix()}:{lineno}")

            # 5) verify=False literal sin opt-in
            for kw in node.keywords:
                if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                    if not es_test:
                        criticos.append(f"Desactivación fija de TLS (verify=False) en {rel.as_posix()}:{lineno}")

            # 6) python -c con interpolación de código en listas de subproceso
            if node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
                elems = node.args[0].elts
                for idx, el in enumerate(elems[:-1]):
                    if isinstance(el, ast.Constant) and el.value == "-c":
                        siguiente = elems[idx + 1]
                        if not isinstance(siguiente, ast.Constant):
                            if not es_test:
                                criticos.append(
                                    f"Invocación 'python -c' con código dinámico en {rel.as_posix()}:{lineno}"
                                )
                        elif isinstance(siguiente.value, str) and RE_PYTHON_C_INTERP.search(
                            lineas[lineno - 1] if 1 <= lineno <= len(lineas) else ""
                        ):
                            if not es_test:
                                criticos.append(
                                    f"Invocación 'python -c' con interpolación en {rel.as_posix()}:{lineno}"
                                )

        # 7) Comparaciones == / != sobre tokens/passwords sin hmac.compare_digest
        if isinstance(node, ast.Compare) and not es_test:
            if len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
                izq = node.left
                der = node.comparators[0]
                if (
                    (_es_nombre_secreto(izq) or _es_nombre_secreto(der))
                    and not _es_comparacion_literal_vacia_o_none(izq)
                    and not _es_comparacion_literal_vacia_o_none(der)
                ):
                    # Ignorar comprobaciones de tipos/bool/longitudes/atributos de dict JSON
                    if not isinstance(izq, ast.Subscript) and not isinstance(der, ast.Subscript):
                        # Ignorar si uno es una constante corta tipo "web"/"api"/"header" o referencia a env
                        if not (
                            (isinstance(izq, ast.Constant) and isinstance(izq.value, str))
                            or (isinstance(der, ast.Constant) and isinstance(der.value, str))
                        ):
                            criticos.append(
                                f"Comparación directa de secreto/token sin hmac.compare_digest en "
                                f"{rel.as_posix()}:{lineno}"
                            )

        # 8) Binds 0.0.0.0 sin autenticación aparente
        if isinstance(node, ast.Constant) and node.value == "0.0.0.0" and not es_test:
            linea_txt = lineas[lineno - 1] if 1 <= lineno <= len(lineas) else ""
            if "broadcast" not in linea_txt.lower() and not menciona_auth:
                avisos.append(
                    f"Referencia a bind 0.0.0.0 sin autenticación explícita en {rel.as_posix()}:{lineno}"
                )

    return criticos, avisos


def _buscar_secretos_en_texto(
    texto: str,
    origen: str,
    ignorar_nombre: str = "",
) -> list[str]:
    """Busca patrones de secretos/tokens en texto plano."""
    if ignorar_nombre in ARCHIVOS_AUTOEXCLUIDOS_REGEX:
        return []
    hallazgos: list[str] = []
    for num_linea, linea in enumerate(texto.splitlines(), start=1):
        if "# nosec" in linea.lower():
            continue
        for etiqueta, patron in PATRONES_SECRETOS:
            if patron.search(linea):
                hallazgos.append(f"Posible secreto ({etiqueta}) en {origen}:{num_linea}")
    return hallazgos


def _buscar_pii_en_texto(texto: str, rel: Path, estricto: bool) -> tuple[list[str], list[str]]:
    """Detecta posibles datos personales (correos, DNI/NIE, rutas de usuario)."""
    criticos: list[str] = []
    avisos: list[str] = []
    if rel.name in ARCHIVOS_AUTOEXCLUIDOS_REGEX:
        return criticos, avisos
    es_doc_o_test = rel.suffix.lower() in (".md", ".html") or rel.name.startswith("test_")
    for num_linea, linea in enumerate(texto.splitlines(), start=1):
        if "# nosec" in linea.lower():
            continue
        for m in RE_PII_EMAIL.finditer(linea):
            email = m.group(0).lower()
            dominio = email.split("@", 1)[1]
            if any(dominio == d or dominio.endswith("." + d) for d in DOMINIOS_EMAIL_EJEMPLO):
                continue
            msg = f"Posible correo real ({email}) en {rel.as_posix()}:{num_linea}"
            if estricto and not es_doc_o_test:
                criticos.append(msg)
            else:
                avisos.append(msg)
        for m in RE_PII_DNI_NIE.finditer(linea):
            msg = f"Posible DNI/NIE ({m.group(0)}) en {rel.as_posix()}:{num_linea}"
            if estricto:
                criticos.append(msg)
            else:
                avisos.append(msg)
        if estricto:
            for m in RE_PII_RUTA_USUARIO.finditer(linea):
                ruta = m.group(0)
                if "usuario" in ruta.lower() or "user" in ruta.lower():
                    continue
                avisos.append(f"Ruta local con nombre de usuario ({ruta}) en {rel.as_posix()}:{num_linea}")
    return criticos, avisos


def _auditar_historial_git(repo: Path) -> list[str]:
    """Inspecciona todos los commits en ``git log --all`` buscando secretos."""
    if not (repo / ".git").exists():
        return []
    hallazgos: list[str] = []
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo), "log", "--all", "-p", "--no-color", "--unified=0"],
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return hallazgos

    commit_actual = "desconocido"
    archivo_actual = ""
    for raw_linea in out.decode("utf-8", errors="replace").splitlines():
        if raw_linea.startswith("commit "):
            commit_actual = raw_linea.split()[1][:10]
            continue
        if raw_linea.startswith("+++ b/"):
            archivo_actual = raw_linea[6:].strip()
            continue
        if raw_linea.startswith("+") and not raw_linea.startswith("+++"):
            nombre_base = Path(archivo_actual).name
            if nombre_base in ARCHIVOS_AUTOEXCLUIDOS_REGEX:
                continue
            contenido = raw_linea[1:]
            if "# nosec" in contenido.lower():
                continue
            for etiqueta, patron in PATRONES_SECRETOS:
                if patron.search(contenido):
                    hallazgos.append(
                        f"Posible secreto en historial ({etiqueta}) commit {commit_actual} ({archivo_actual})"
                    )
    return hallazgos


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


def _auditar_config_json(ruta: Path, rel: Path) -> list[str]:
    """Comprueba archivos ``config_*.json`` reales en busca de credenciales o datos de despliegue.

    Excluye plantillas ``*.ejemplo.json`` y ``config_ejemplo.json``.

    Args:
        ruta: Ruta absoluta del archivo JSON.
        rel: Ruta relativa respecto a la raíz del repositorio.

    Returns:
        Lista de hallazgos críticos detectados.
    """
    nombre = rel.name.lower()
    if not (nombre.startswith("config_") and nombre.endswith(".json")):
        return []
    if nombre.endswith(".ejemplo.json") or nombre == "config_ejemplo.json":
        return []
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    if not isinstance(datos, dict):
        return []

    hallazgos: list[str] = []
    for clave in sorted(CLAVES_CONFIG_SENSIBLES):
        if clave in datos:
            val = datos[clave]
            if isinstance(val, str) and val.strip():
                hallazgos.append(
                    f"Configuración sensible '{clave}' con valor real en {rel.as_posix()}"
                )
            elif val not in (None, "", False, [], {}):
                hallazgos.append(
                    f"Configuración sensible '{clave}' presente en {rel.as_posix()}"
                )
    moodle_url = str(datos.get("moodle_url", "") or "").strip()
    if moodle_url:
        host = (urllib.parse.urlparse(moodle_url).hostname or "").lower()
        if host and host not in HOSTS_MOODLE_EJEMPLO and not host.endswith((".ejemplo.es", ".ejemplo.com", ".example.com")):
            hallazgos.append(
                f"URL de despliegue real 'moodle_url' ({host}) en {rel.as_posix()}"
            )
    return hallazgos


def _comprobar_permisos_config(repo: Path) -> list[str]:
    """Verifica permisos POSIX 0600 en ``config_moodle.json`` si existe."""
    if os.name == "nt":
        return []
    cfg = repo / "config_moodle.json"
    if not cfg.is_file():
        return []
    try:
        modo = stat.S_IMODE(cfg.stat().st_mode)
    except OSError:
        return []
    if modo & 0o077:
        return [
            f"Permisos inseguros en config_moodle.json ({oct(modo)}); usa 'chmod 600 config_moodle.json'."
        ]
    return []


def auditar_seguridad(
    repo: Path,
    auditar_historial: bool = False,
    estricto_pii: bool = False,
) -> tuple[list[str], list[str]]:
    """Ejecuta la auditoría completa de seguridad sobre un repositorio.

    Args:
        repo: Directorio raíz del repositorio.
        auditar_historial: Si es ``True``, recorre ``git log --all``.
        estricto_pii: Si es ``True``, escala correos/DNI/NIE detectados a críticos.

    Returns:
        Tupla ``(criticos, avisos)``.
    """
    criticos: list[str] = []
    avisos: list[str] = []

    gitignore = repo / ".gitignore"
    if not gitignore.is_file():
        criticos.append("Falta archivo .gitignore en la raíz del repositorio.")
    else:
        gi_txt = gitignore.read_text(encoding="utf-8", errors="replace")
        for pat in REGLAS_GITIGNORE_REQUERIDAS:
            if pat not in gi_txt:
                avisos.append(f".gitignore no incluye la regla de secretos '{pat}'.")

    if not (repo / "LICENSE").is_file():
        avisos.append("No se encontró archivo LICENSE en la raíz del repositorio.")

    criticos.extend(_comprobar_permisos_config(repo))

    archivos = _listar_archivos_candidatos(repo)
    for ruta in archivos:
        rel = ruta.relative_to(repo)
        es_test = rel.name.startswith("test_")
        if ruta.suffix.lower() not in EXTENSIONES_TEXTO and ruta.name not in {
            ".gitignore",
            "Dockerfile",
            "Makefile",
        }:
            continue
        try:
            raw = ruta.read_bytes()
        except OSError:
            continue
        if len(raw) > 2 * 1024 * 1024 or b"\x00" in raw[:4096]:
            continue
        texto = raw.decode("utf-8", errors="replace")

        criticos.extend(_buscar_secretos_en_texto(texto, rel.as_posix(), ignorar_nombre=rel.name))
        if ruta.suffix.lower() == ".json":
            criticos.extend(_auditar_config_json(ruta, rel))

        if ruta.suffix.lower() == ".py":
            c_ast, a_ast = _analizar_ast_python(texto, rel, es_test=es_test)
            criticos.extend(c_ast)
            avisos.extend(a_ast)

        if estricto_pii:
            c_pii, a_pii = _buscar_pii_en_texto(texto, rel, estricto=True)
            criticos.extend(c_pii)
            avisos.extend(a_pii)

    if auditar_historial:
        criticos.extend(_auditar_historial_git(repo))

    return criticos, avisos


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI del auditor de ciberseguridad.

    Args:
        argv: Lista opcional de argumentos CLI.

    Returns:
        ``0`` si no hay hallazgos críticos, ``1`` en caso contrario.
    """
    parser = argparse.ArgumentParser(
        description="Audita secretos, seguridad estática Python, permisos e historial Git."
    )
    parser.add_argument("--repo", type=str, default=".", help="Ruta raíz del repositorio.")
    parser.add_argument(
        "--auditar-historial",
        action="store_true",
        help="Analiza todos los commits en git log --all en busca de secretos.",
    )
    parser.add_argument(
        "--estricto-pii",
        action="store_true",
        help="Activa detección estricta de posibles datos personales (correos, DNI/NIE, rutas).",
    )
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"[ERROR] El directorio no existe: {repo}", file=sys.stderr)
        return 1

    criticos, avisos = auditar_seguridad(
        repo=repo,
        auditar_historial=args.auditar_historial,
        estricto_pii=args.estricto_pii,
    )
    print(f"Auditoría de seguridad · {repo}")
    if avisos:
        print(f"\nAvisos ({len(avisos)}):")
        for av in avisos:
            print(f"  [AVISO] {av}")
    if criticos:
        print(f"\nHallazgos críticos ({len(criticos)}):")
        for cr in criticos:
            print(f"  [CRÍTICO] {cr}")
        return 1

    print("\n[OK] Auditoría de seguridad limpia: 0 hallazgos críticos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
