#!/usr/bin/env python3
"""Auditor previo a commit/push en GitHub para el skill publicar-github-docs.

Comprueba sin dependencias externas:
  1. Presencia de .gitignore y reglas mínimas de exclusión.
  2. Ausencia de archivos prohibidos (credenciales, logs, entregas o datos de alumnos).
  3. Ausencia de secretos/tokens codificados dentro de archivos de texto.
  4. Validez de enlaces relativos en archivos Markdown (README.md, CHANGELOG.md, docs/*.md).

Código de salida:
  0 -> Auditoría limpia (o solo avisos informativos).
  1 -> Se detectaron errores bloqueantes que deben corregirse antes de hacer push.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

NOMBRES_PROHIBIDOS = {
    "config_moodle.json",
    "estado_moodle.json",
    "moodle_auto.log",
    ".estado_drive_sync.json",
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "token.json",
}

EXTENSIONES_PROHIBIDAS = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".kdbx",
}

SUFIJOS_PROHIBIDOS = (
    "_evaluacion.pdf",
    "_retroalimentacion.txt",
)

DIRECTORIOS_PROHIBIDOS = {
    "evaluaciones_moodle",
    "informes_evaluacion",
    "SdAs_Repaso_Ampliacion",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
}

PATRONES_SECRETOS: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub PAT clásico", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("GitHub PAT fine-grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("Clave privada PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("Credencial DPAPI/B64 real", re.compile(r'"(?:password_protegida|token_protegido)"\s*:\s*"[^"]{16,}"')),
    ("URL con credenciales embebidas", re.compile(r"https?://[^/\s:@]+:[^/\s:@]{6,}@")),
]

PATRONES_GITIGNORE_RECOMENDADOS = [
    "config_moodle.json",
    "estado_moodle.json",
    "*.log",
    "__pycache__/",
    ".env",
]

EXTENSIONES_TEXTO = {
    ".py", ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".html", ".css", ".js", ".ts", ".sh", ".bat", ".ps1", ".xml", ".csv",
}

RE_LINK_MD = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


def _listar_archivos_candidatos(repo: Path) -> list[Path]:
    """Devuelve archivos rastreados o no ignorados por git (si hay .git) o recorrido filtrado."""
    if (repo / ".git").exists():
        try:
            out = subprocess.check_output(
                ["git", "-C", str(repo), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                stderr=subprocess.DEVNULL,
            )
            archivos = []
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
        rel_parts = p.relative_to(repo).parts
        if ".git" in rel_parts:
            continue
        archivos.append(p)
    return archivos


def _es_archivo_prohibido(rel: Path) -> str | None:
    nombre = rel.name
    nombre_low = nombre.lower()
    if nombre in NOMBRES_PROHIBIDOS or nombre_low in NOMBRES_PROHIBIDOS:
        return f"Archivo sensible prohibido: {rel.as_posix()}"
    if rel.suffix.lower() in EXTENSIONES_PROHIBIDAS:
        return f"Extensión de clave/certificado prohibida: {rel.as_posix()}"
    if any(nombre_low.endswith(s) for s in SUFIJOS_PROHIBIDOS):
        return f"Informe de alumno no debe subirse al repositorio: {rel.as_posix()}"
    if nombre_low.startswith("cuaderno_lomloe_") and rel.suffix.lower() == ".csv":
        return f"Cuaderno de notas LOMLOE con datos reales: {rel.as_posix()}"
    for parte in rel.parts[:-1]:
        if parte in DIRECTORIOS_PROHIBIDOS:
            return f"Archivo dentro de directorio excluido ({parte}): {rel.as_posix()}"
    return None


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
        Lista de errores bloqueantes detectados.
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

    errores: list[str] = []
    for clave in sorted(CLAVES_CONFIG_SENSIBLES):
        if clave in datos:
            val = datos[clave]
            if isinstance(val, str) and val.strip():
                errores.append(
                    f"Configuración sensible '{clave}' con valor real en {rel.as_posix()}"
                )
            elif val not in (None, "", False, [], {}):
                errores.append(
                    f"Configuración sensible '{clave}' presente en {rel.as_posix()}"
                )
    moodle_url = str(datos.get("moodle_url", "") or "").strip()
    if moodle_url:
        host = (urllib.parse.urlparse(moodle_url).hostname or "").lower()
        if host and host not in HOSTS_MOODLE_EJEMPLO and not host.endswith((".ejemplo.es", ".ejemplo.com", ".example.com")):
            errores.append(
                f"URL de despliegue real 'moodle_url' ({host}) en {rel.as_posix()}"
            )
    return errores


def _buscar_secretos(ruta: Path, rel: Path) -> list[str]:
    if ruta.suffix.lower() not in EXTENSIONES_TEXTO and ruta.name not in {"Dockerfile", "Makefile", ".gitignore"}:
        return []
    # Evitar falsos positivos sobre el propio auditor
    if ruta.name == "auditar_repo.py":
        return []
    try:
        raw = ruta.read_bytes()
    except OSError:
        return []
    if len(raw) > 2 * 1024 * 1024 or b"\x00" in raw[:4096]:
        return []
    texto = raw.decode("utf-8", errors="replace")
    hallazgos: list[str] = []
    for num_linea, linea in enumerate(texto.splitlines(), start=1):
        for etiqueta, patron in PATRONES_SECRETOS:
            if patron.search(linea):
                hallazgos.append(f"Posible secreto ({etiqueta}) en {rel.as_posix()}:{num_linea}")
    return hallazgos


def _verificar_enlaces_markdown(repo: Path, archivos: list[Path]) -> list[str]:
    rotos: list[str] = []
    for ruta in archivos:
        if ruta.suffix.lower() != ".md":
            continue
        try:
            texto = ruta.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Ignorar bloques de código cercados
        sin_codigo = re.sub(r"```.*?```", "", texto, flags=re.DOTALL)
        for m in RE_LINK_MD.finditer(sin_codigo):
            destino = m.group(1).strip().split()[0].strip("<>")
            if not destino or destino.startswith(("#", "http://", "https://", "mailto:", "file://")):
                continue
            ruta_sin_ancla = destino.split("#", 1)[0].split("?", 1)[0]
            if not ruta_sin_ancla:
                continue
            objetivo = (ruta.parent / ruta_sin_ancla).resolve()
            if not objetivo.exists():
                rel = ruta.relative_to(repo).as_posix()
                rotos.append(f"Enlace relativo roto en {rel}: '{destino}'")
    return rotos


def _auditar_doc_codigo(repo: Path, archivos: list[Path]) -> tuple[int, int, list[str]]:
    """Comprueba cobertura de docstrings (Python), JSDoc (JS/TS/HTML) y Javadoc (Java).

    Devuelve (total_publicos, documentados, lista_faltantes).
    """
    total = 0
    docs = 0
    faltantes: list[str] = []

    re_js_fn = re.compile(
        r"^[ \t]*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s+([A-Za-z_$][\w$]*)\s*\(|class\s+([A-Za-z_$][\w$]*)\b)",
        re.MULTILINE,
    )
    re_java_decl = re.compile(
        r"^[ \t]*public\s+(?:static\s+)?(?:final\s+)?(?:abstract\s+)?(?:synchronized\s+)?"
        r"(?:class|interface|enum|record|[A-Za-z0-9_<>\[\], ?]+\s+)([A-Za-z_]\w*)\s*(?:\(|\{|extends|implements)",
        re.MULTILINE,
    )
    re_script_html = re.compile(r"<script\b[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)

    def _tiene_docblock_antes(texto: str, pos: int) -> bool:
        prev = texto[:pos].rstrip()
        # Permitir anotaciones Java (@Override) o decoradores encima de la firma
        while prev:
            ultima = prev.splitlines()[-1].strip()
            if ultima.startswith("@"):
                prev = prev[: prev.rfind("\n")].rstrip() if "\n" in prev else ""
                continue
            break
        return prev.endswith("*/") and "/**" in prev.rsplit("*/", 1)[0][-1500:]

    for ruta in archivos:
        rel = ruta.relative_to(repo).as_posix()
        ext = ruta.suffix.lower()
        if ruta.name.startswith("test_") or ruta.name == "auditar_repo.py":
            continue

        if ext == ".py":
            try:
                src = ruta.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(src, filename=rel)
            except Exception:
                continue
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if node.name.startswith("_") or node.name == "main":
                        continue
                    total += 1
                    if ast.get_docstring(node):
                        docs += 1
                    else:
                        faltantes.append(f"{rel}:{node.lineno} (Python {node.name})")

        elif ext in (".js", ".ts"):
            try:
                src = ruta.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in re_js_fn.finditer(src):
                nombre = m.group(1) or m.group(2) or ""
                if not nombre or nombre.startswith("_"):
                    continue
                total += 1
                if _tiene_docblock_antes(src, m.start()):
                    docs += 1
                else:
                    linea = src.count("\n", 0, m.start()) + 1
                    faltantes.append(f"{rel}:{linea} (JSDoc {nombre})")

        elif ext == ".html":
            try:
                src = ruta.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for sm in re_script_html.finditer(src):
                bloque = sm.group(1)
                offset_base = src.count("\n", 0, sm.start(1))
                for m in re_js_fn.finditer(bloque):
                    nombre = m.group(1) or m.group(2) or ""
                    if not nombre or nombre.startswith("_"):
                        continue
                    total += 1
                    if _tiene_docblock_antes(bloque, m.start()):
                        docs += 1
                    else:
                        linea = offset_base + bloque.count("\n", 0, m.start()) + 1
                        faltantes.append(f"{rel}:{linea} (JSDoc <script> {nombre})")

        elif ext == ".java":
            try:
                src = ruta.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in re_java_decl.finditer(src):
                nombre = m.group(1) or ""
                if not nombre:
                    continue
                total += 1
                if _tiene_docblock_antes(src, m.start()):
                    docs += 1
                else:
                    linea = src.count("\n", 0, m.start()) + 1
                    faltantes.append(f"{rel}:{linea} (Javadoc {nombre})")

    return total, docs, faltantes


def _auditar_historial_git(repo: Path) -> list[str]:
    """Inspecciona todos los commits en ``git log --all`` buscando archivos prohibidos y secretos.

    Args:
        repo: Directorio raíz del repositorio Git.

    Returns:
        Lista de errores bloqueantes detectados en el historial.
    """
    if not (repo / ".git").exists():
        return []
    errores: list[str] = []
    vistos_archivos: set[str] = set()

    # 1) Archivos prohibidos en cualquier commit del historial
    try:
        out_files = subprocess.check_output(
            ["git", "-C", str(repo), "log", "--all", "--name-only", "--pretty=format:COMMIT:%H"],
            stderr=subprocess.DEVNULL,
        )
        commit_actual = "desconocido"
        for linea in out_files.decode("utf-8", errors="replace").splitlines():
            linea = linea.strip()
            if not linea:
                continue
            if linea.startswith("COMMIT:"):
                commit_actual = linea[7:17]
                continue
            prob = _es_archivo_prohibido(Path(linea))
            if prob and linea not in vistos_archivos:
                vistos_archivos.add(linea)
                errores.append(f"Historial commit {commit_actual}: {prob}")
    except Exception:
        pass

    # 2) Secretos en líneas añadidas en cualquier commit del historial
    try:
        out_diff = subprocess.check_output(
            ["git", "-C", str(repo), "log", "--all", "-p", "--no-color", "--unified=0"],
            stderr=subprocess.DEVNULL,
        )
        commit_actual = "desconocido"
        archivo_actual = ""
        for raw_linea in out_diff.decode("utf-8", errors="replace").splitlines():
            if raw_linea.startswith("commit "):
                commit_actual = raw_linea.split()[1][:10]
                continue
            if raw_linea.startswith("+++ b/"):
                archivo_actual = raw_linea[6:].strip()
                continue
            if raw_linea.startswith("+") and not raw_linea.startswith("+++"):
                nombre_base = Path(archivo_actual).name
                if nombre_base in ("auditar_repo.py", "auditar_seguridad.py"):
                    continue
                contenido = raw_linea[1:]
                for etiqueta, patron in PATRONES_SECRETOS:
                    if patron.search(contenido):
                        errores.append(
                            f"Posible secreto en historial ({etiqueta}) commit {commit_actual} ({archivo_actual})"
                        )
    except Exception:
        pass

    return errores


def auditar_repositorio(
    repo: Path,
    exigir_docs: bool = False,
    comprobar_doc_codigo: bool = False,
    auditar_historial: bool = False,
) -> tuple[list[str], list[str]]:
    """Audita el repositorio antes de hacer commit o push a GitHub.

    Args:
        repo: Ruta raíz del repositorio a auditar.
        exigir_docs: Si es ``True``, falla si faltan los documentos principales.
        comprobar_doc_codigo: Si es ``True``, informa la cobertura de docstrings/JSDoc/Javadoc.
        auditar_historial: Si es ``True``, analiza todos los commits en ``git log --all``.

    Returns:
        Tupla ``(errores, avisos)``.
    """
    errores: list[str] = []
    avisos: list[str] = []

    gitignore = repo / ".gitignore"
    if not gitignore.is_file():
        errores.append("Falta archivo .gitignore en la raíz del repositorio.")
    else:
        gi_txt = gitignore.read_text(encoding="utf-8", errors="replace")
        for pat in PATRONES_GITIGNORE_RECOMENDADOS:
            if pat not in gi_txt:
                avisos.append(f".gitignore no incluye explícitamente el patrón recomendado '{pat}'.")

    if exigir_docs:
        for req in ("README.md", "CHANGELOG.md", "docs/INSTALACION.md", "docs/MANUAL_USUARIO.md"):
            if not (repo / req).is_file():
                errores.append(f"Falta documento requerido: {req}")

    archivos = _listar_archivos_candidatos(repo)
    for ruta in archivos:
        rel = ruta.relative_to(repo)
        prob = _es_archivo_prohibido(rel)
        if prob:
            errores.append(prob)
            continue
        errores.extend(_buscar_secretos(ruta, rel))
        if ruta.suffix.lower() == ".json":
            errores.extend(_auditar_config_json(ruta, rel))

    errores.extend(_verificar_enlaces_markdown(repo, archivos))

    if auditar_historial:
        errores.extend(_auditar_historial_git(repo))

    if comprobar_doc_codigo:
        total, docs, faltantes = _auditar_doc_codigo(repo, archivos)
        if total > 0:
            pct = (docs / total) * 100.0
            avisos.append(f"Cobertura doc de código (Javadoc/JSDoc/docstrings): {docs}/{total} ({pct:.0f}%).")
            for item in faltantes[:25]:
                avisos.append(f"Sin doc de código: {item}")
            if len(faltantes) > 25:
                avisos.append(f"... y {len(faltantes) - 25} elemento(s) públicos más sin documentar.")

    return errores, avisos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audita un repositorio antes de publicarlo en GitHub.")
    parser.add_argument("--repo", type=str, default=".", help="Ruta raíz del repositorio a auditar.")
    parser.add_argument(
        "--exigir-docs",
        action="store_true",
        help="Falla si falta README.md, CHANGELOG.md, docs/INSTALACION.md o docs/MANUAL_USUARIO.md.",
    )
    parser.add_argument(
        "--comprobar-doc-codigo",
        action="store_true",
        help="Informa de la cobertura de Javadoc, JSDoc y docstrings Python en elementos públicos.",
    )
    parser.add_argument(
        "--auditar-historial",
        action="store_true",
        help="Inspecciona todos los commits en git log --all buscando archivos prohibidos y secretos.",
    )
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"[ERROR] El directorio no existe: {repo}", file=sys.stderr)
        return 1

    errores, avisos = auditar_repositorio(
        repo,
        exigir_docs=args.exigir_docs,
        comprobar_doc_codigo=args.comprobar_doc_codigo,
        auditar_historial=args.auditar_historial,
    )
    print(f"Auditoría GitHub · {repo}")
    if avisos:
        print(f"\nAvisos ({len(avisos)}):")
        for av in avisos:
            print(f"  [AVISO] {av}")
    if errores:
        print(f"\nErrores bloqueantes ({len(errores)}):")
        for er in errores:
            print(f"  [ERROR] {er}")
        return 1

    print("\n[OK] Auditoría limpia: 0 secretos, 0 archivos prohibidos, 0 enlaces rotos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
