#!/usr/bin/env python3
"""Generador de documentación técnica navegable en HTML sin dependencias externas.

Construye un sitio estático multi-página en ``docs/html/`` listo para abrir
localmente (``file://``) o publicar en GitHub Pages, combinando:
  - Guías Markdown del proyecto (README, instalación, manual, arquitectura, changelog).
  - Referencia de API Python extraída con ``ast`` (módulos, clases, métodos y docstrings).
  - Referencia JSDoc extraída de los bloques ``<script>`` de ``menu_central.html``.
  - Referencia Javadoc extraída de los archivos Java de ejemplo.
  - Buscador instantáneo en cliente por símbolo, módulo o descripción.
"""

from __future__ import annotations

import argparse
import ast
import html
import json
import re
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent

ESTILO_CSS = """\
:root {
  --bg: #f5f7fb;
  --surface: #ffffff;
  --surface-alt: #f8fafc;
  --navy: #162f54;
  --navy-2: #1f4478;
  --accent: #2563eb;
  --text: #1e293b;
  --muted: #475569;
  --border: #dbe3ee;
  --code-bg: #0f172a;
  --code-fg: #e2e8f0;
  --tag-py: #dbeafe;
  --tag-py-fg: #1d4ed8;
  --tag-js: #fef3c7;
  --tag-js-fg: #92400e;
  --tag-java: #dcfce7;
  --tag-java-fg: #166534;
}
* { box-sizing: border-box; }
.skip-link {
  position: absolute;
  left: -9999px;
  top: 0;
  z-index: 1000;
  background: var(--navy);
  color: #fff;
  padding: 10px 16px;
  font-weight: 700;
  text-decoration: none;
  border-radius: 0 0 8px 0;
}
.skip-link:focus { left: 0; }
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    transition: none !important;
    animation: none !important;
    scroll-behavior: auto !important;
  }
}
body {
  margin: 0;
  font-family: "Segoe UI", system-ui, -apple-system, Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.55;
}
.layout {
  display: grid;
  grid-template-columns: 270px minmax(0, 1fr);
  min-height: 100vh;
}
@media (max-width: 900px) {
  .layout { grid-template-columns: 1fr; }
  aside.sidebar { position: static; height: auto; }
}
aside.sidebar {
  background: var(--navy);
  color: #e2e8f0;
  padding: 20px 16px;
  position: sticky;
  top: 0;
  height: 100vh;
  overflow-y: auto;
}
.brand {
  border-bottom: 1px solid rgba(255,255,255,0.14);
  padding-bottom: 12px;
  margin-bottom: 14px;
}
.brand a {
  color: #fff;
  text-decoration: none;
  font-size: 1.12rem;
  font-weight: 700;
  display: block;
}
.brand small { color: #cbd5e1; font-size: 0.78rem; }
.nav-group { margin: 14px 0 6px; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.06em; color: #93c5fd; font-weight: 700; }
.sidebar ul { list-style: none; margin: 0; padding: 0; }
.sidebar li a {
  display: block;
  padding: 6px 10px;
  border-radius: 6px;
  color: #e2e8f0;
  text-decoration: none;
  font-size: 0.86rem;
}
.sidebar li a:hover { background: rgba(255,255,255,0.12); color: #fff; }
.sidebar li a.active { background: var(--accent); color: #fff; font-weight: 600; }
main.content {
  padding: 28px 36px 48px;
  max-width: 1060px;
  width: 100%;
}
.breadcrumbs { font-size: 0.82rem; color: var(--muted); margin-bottom: 10px; }
.breadcrumbs a { color: var(--accent); text-decoration: none; }
.doc-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 26px 32px;
  box-shadow: 0 2px 10px rgba(15,23,42,0.05);
}
h1 { margin-top: 0; color: var(--navy); font-size: 1.7rem; border-bottom: 2px solid var(--border); padding-bottom: 8px; }
h2 { color: var(--navy); margin-top: 28px; font-size: 1.25rem; border-bottom: 1px solid var(--border); padding-bottom: 4px; }
h3 { color: var(--navy-2); margin-top: 20px; font-size: 1.05rem; }
a { color: var(--accent); }
code {
  background: #eef2f7;
  padding: 1px 5px;
  border-radius: 4px;
  font-family: Consolas, "Cascadia Code", monospace;
  font-size: 0.86em;
}
pre {
  background: var(--code-bg);
  color: var(--code-fg);
  padding: 14px 16px;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 0.83rem;
  line-height: 1.48;
}
pre code { background: transparent; padding: 0; color: inherit; }
blockquote {
  margin: 14px 0;
  padding: 10px 14px;
  border-left: 4px solid var(--accent);
  background: #eff6ff;
  border-radius: 0 6px 6px 0;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 14px 0;
  font-size: 0.88rem;
}
th { background: var(--navy); color: #fff; text-align: left; padding: 8px 10px; }
td { border-bottom: 1px solid var(--border); padding: 8px 10px; vertical-align: top; }
tr:nth-child(even) td { background: var(--surface-alt); }
.search-box {
  width: 100%;
  padding: 10px 14px;
  font-size: 0.94rem;
  border: 1px solid var(--border);
  border-radius: 8px;
  margin: 10px 0 16px;
}
.grid-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
  margin: 14px 0;
}
.mini-card {
  display: block;
  text-decoration: none;
  color: inherit;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 13px 15px;
  transition: border-color 0.15s, transform 0.15s;
}
.mini-card:hover { border-color: var(--accent); transform: translateY(-1px); }
.mini-card strong { color: var(--navy); display: block; margin-bottom: 4px; }
.mini-card small { color: var(--muted); font-size: 0.82rem; display: block; }
.badge {
  display: inline-block;
  font-size: 0.72rem;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 999px;
  margin-right: 6px;
  vertical-align: middle;
}
.badge-py { background: var(--tag-py); color: var(--tag-py-fg); }
.badge-js { background: var(--tag-js); color: var(--tag-js-fg); }
.badge-java { background: var(--tag-java); color: var(--tag-java-fg); }
.symbol-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin: 12px 0;
  background: var(--surface-alt);
}
.symbol-sig {
  font-family: Consolas, "Cascadia Code", monospace;
  font-size: 0.87rem;
  font-weight: 700;
  color: var(--navy);
  background: #eaf0f8;
  padding: 6px 10px;
  border-radius: 6px;
  overflow-x: auto;
  margin-bottom: 8px;
}
.symbol-doc { white-space: pre-wrap; font-size: 0.88rem; margin: 0; color: var(--text); }
.meta-line { color: var(--muted); font-size: 0.8rem; margin-top: 6px; }
.search-results { margin-top: 8px; }
.search-item {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  font-size: 0.87rem;
}
.search-item a { font-weight: 600; text-decoration: none; }
.search-item small { color: var(--muted); display: block; }
"""

PAGINAS_MD: list[tuple[str, str, str]] = [
    ("README.md", "index.html", "Inicio · Visión general"),
    ("docs/INSTALACION.md", "instalacion.html", "Guía de instalación"),
    ("docs/MANUAL_USUARIO.md", "manual_usuario.html", "Manual de usuario"),
    ("docs/ARQUITECTURA.md", "arquitectura.html", "Arquitectura y módulos"),
    ("GUIA_SERVIDOR_OPTIPLEX_7050.md", "guia_optiplex.html", "Servidor OptiPlex 7050"),
    ("CHANGELOG.md", "changelog.html", "Historial de cambios"),
    ("CONTRIBUTING.md", "contributing.html", "Guía de contribución"),
]

MAPA_ENLACES_MD: dict[str, str] = {
    "README.md": "index.html",
    "docs/html/index.html": "index.html",
    "html/index.html": "index.html",
    "docs/INSTALACION.md": "instalacion.html",
    "INSTALACION.md": "instalacion.html",
    "docs/MANUAL_USUARIO.md": "manual_usuario.html",
    "MANUAL_USUARIO.md": "manual_usuario.html",
    "docs/ARQUITECTURA.md": "arquitectura.html",
    "ARQUITECTURA.md": "arquitectura.html",
    "GUIA_SERVIDOR_OPTIPLEX_7050.md": "guia_optiplex.html",
    "../GUIA_SERVIDOR_OPTIPLEX_7050.md": "guia_optiplex.html",
    "CHANGELOG.md": "changelog.html",
    "CONTRIBUTING.md": "contributing.html",
}


def _formatear_inline_md(texto: str) -> str:
    """Convierte formato inline Markdown (código, enlaces, negrita, cursiva) a HTML seguro."""
    placeholders: list[str] = []

    def _guardar_codigo(m: re.Match[str]) -> str:
        placeholders.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00CODE{len(placeholders) - 1}\x00"

    s = re.sub(r"`([^`]+)`", _guardar_codigo, texto)
    s = html.escape(s)

    def _reemp_link(m: re.Match[str]) -> str:
        etq = m.group(1)
        url = html.unescape(m.group(2)).strip()
        destino = MAPA_ENLACES_MD.get(url, url)
        if destino.startswith(("http://", "https://")):
            return f'<a href="{html.escape(destino)}" target="_blank" rel="noopener">{etq}</a>'
        if destino.startswith("../") and not destino.endswith(".html"):
            return f"<code>{etq}</code>"
        return f'<a href="{html.escape(destino)}">{etq}</a>'

    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _reemp_link, s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", s)
    for idx, bloque in enumerate(placeholders):
        s = s.replace(f"\x00CODE{idx}\x00", bloque)
    return s


def markdown_a_html(md_texto: str) -> str:
    """Convierte Markdown estándar (títulos, listas, tablas, citas y bloques de código) a HTML.

    Args:
        md_texto: Contenido en formato Markdown.

    Returns:
        Fragmento HTML listo para incrustar dentro de la plantilla.
    """
    lineas = md_texto.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lineas)

    while i < n:
        ln = lineas[i]
        stripped = ln.strip()

        if not stripped:
            i += 1
            continue

        # Bloque de código cercado
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            i += 1
            codigo: list[str] = []
            while i < n and not lineas[i].strip().startswith("```"):
                codigo.append(lineas[i])
                i += 1
            i += 1
            cls = f' class="language-{html.escape(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{html.escape(chr(10).join(codigo))}</code></pre>")
            continue

        # Encabezados
        m_h = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m_h:
            nivel = len(m_h.group(1))
            titulo = m_h.group(2).strip()
            slug = re.sub(r"[^a-z0-9]+", "-", titulo.lower()).strip("-")
            out.append(f'<h{nivel} id="{slug}">{_formatear_inline_md(titulo)}</h{nivel}>')
            i += 1
            continue

        # Regla horizontal
        if stripped in ("---", "***", "___"):
            out.append("<hr>")
            i += 1
            continue

        # Cita
        if stripped.startswith("> "):
            citas: list[str] = []
            while i < n and lineas[i].strip().startswith("> "):
                citas.append(_formatear_inline_md(lineas[i].strip()[2:]))
                i += 1
            out.append(f"<blockquote>{'<br>'.join(citas)}</blockquote>")
            continue

        # Tabla GFM
        if "|" in stripped and i + 1 < n and re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", lineas[i + 1].strip()):
            cab = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            filas: list[list[str]] = []
            while i < n and "|" in lineas[i].strip() and lineas[i].strip():
                filas.append([c.strip() for c in lineas[i].strip().strip("|").split("|")])
                i += 1
            ths = "".join(f'<th scope="col">{_formatear_inline_md(c)}</th>' for c in cab)
            trs = "".join(
                "<tr>" + "".join(f"<td>{_formatear_inline_md(c)}</td>" for c in fila) + "</tr>"
                for fila in filas
            )
            out.append(f"<table><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>")
            continue

        # Lista no ordenada
        if re.match(r"^[-*]\s+", stripped):
            items: list[str] = []
            while i < n and re.match(r"^\s*[-*]\s+", lineas[i]):
                item_txt = re.sub(r"^\s*[-*]\s+", "", lineas[i]).strip()
                items.append(f"<li>{_formatear_inline_md(item_txt)}</li>")
                i += 1
            out.append(f"<ul>{''.join(items)}</ul>")
            continue

        # Lista ordenada
        if re.match(r"^\d+\.\s+", stripped):
            items_ol: list[str] = []
            while i < n and re.match(r"^\s*\d+\.\s+", lineas[i]):
                item_txt = re.sub(r"^\s*\d+\.\s+", "", lineas[i]).strip()
                items_ol.append(f"<li>{_formatear_inline_md(item_txt)}</li>")
                i += 1
            out.append(f"<ol>{''.join(items_ol)}</ol>")
            continue

        # Párrafo
        par: list[str] = []
        while i < n and lineas[i].strip() and not lineas[i].strip().startswith(("#", "```", "> ", "- ", "* ", "---")):
            if re.match(r"^\d+\.\s+", lineas[i].strip()):
                break
            par.append(_formatear_inline_md(lineas[i].strip()))
            i += 1
        out.append(f"<p>{' '.join(par)}</p>")

    return "\n".join(out)


def _firma_python(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Construye la firma legible de una función o método Python a partir de su AST."""
    pref = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    try:
        args_txt = ast.unparse(node.args)
    except Exception:
        args_txt = "..."
    ret_txt = ""
    if node.returns is not None:
        try:
            ret_txt = f" -> {ast.unparse(node.returns)}"
        except Exception:
            pass
    return f"{pref}{node.name}({args_txt}){ret_txt}"


def extraer_api_python(ruta_py: Path) -> dict[str, Any]:
    """Extrae docstring de módulo, clases y funciones públicas de un archivo Python.

    Args:
        ruta_py: Ruta al módulo ``.py`` a analizar.

    Returns:
        Diccionario con nombre del módulo, docstring, clases y funciones públicas.
    """
    src = ruta_py.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(src, filename=ruta_py.name)
    mod_doc = ast.get_docstring(tree) or ""
    clases: list[dict[str, Any]] = []
    funciones: list[dict[str, Any]] = []

    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            metodos: list[dict[str, Any]] = []
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and not sub.name.startswith("_"):
                    metodos.append(
                        {
                            "nombre": sub.name,
                            "firma": _firma_python(sub),
                            "doc": ast.get_docstring(sub) or "",
                            "linea": sub.lineno,
                        }
                    )
            clases.append(
                {
                    "nombre": node.name,
                    "doc": ast.get_docstring(node) or "",
                    "linea": node.lineno,
                    "metodos": metodos,
                }
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            funciones.append(
                {
                    "nombre": node.name,
                    "firma": _firma_python(node),
                    "doc": ast.get_docstring(node) or "",
                    "linea": node.lineno,
                }
            )

    return {
        "nombre": ruta_py.stem,
        "archivo": ruta_py.name,
        "doc": mod_doc,
        "clases": clases,
        "funciones": funciones,
    }


def _limpiar_docblock(raw: str) -> str:
    """Limpia asteriscos y sangría de un bloque Javadoc o JSDoc ``/** ... */``."""
    lineas = []
    for ln in raw.splitlines():
        l = re.sub(r"^\s*\*\s?", "", ln.strip())
        lineas.append(l)
    return "\n".join(lineas).strip()


def extraer_api_jsdoc_html(ruta_html: Path) -> list[dict[str, Any]]:
    """Extrae funciones y comentarios JSDoc de los bloques ``<script>`` de un archivo HTML.

    Args:
        ruta_html: Ruta al archivo HTML (p. ej. ``menu_central.html``).

    Returns:
        Lista de funciones documentadas con firma, bloque JSDoc y número de línea.
    """
    src = ruta_html.read_text(encoding="utf-8", errors="replace")
    resultados: list[dict[str, Any]] = []
    re_script = re.compile(r"<script\b[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)
    re_jsdoc_fn = re.compile(
        r"/\*\*(.*?)\*/\s*((?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\([^)]*\))",
        re.DOTALL,
    )
    for sm in re_script.finditer(src):
        bloque = sm.group(1)
        offset = src.count("\n", 0, sm.start(1))
        for m in re_jsdoc_fn.finditer(bloque):
            linea = offset + bloque.count("\n", 0, m.start(2)) + 1
            resultados.append(
                {
                    "nombre": m.group(3),
                    "firma": m.group(2).strip(),
                    "doc": _limpiar_docblock(m.group(1)),
                    "linea": linea,
                }
            )
    return resultados


def extraer_api_javadoc(carpeta_java: Path) -> list[dict[str, Any]]:
    """Extrae clases, constructores y métodos con Javadoc de los archivos ``.java`` de una carpeta.

    Args:
        carpeta_java: Directorio que contiene archivos ``.java``.

    Returns:
        Lista de diccionarios por archivo con sus bloques Javadoc.
    """
    archivos_doc: list[dict[str, Any]] = []
    if not carpeta_java.is_dir():
        return archivos_doc
    re_jdoc = re.compile(
        r"/\*\*(.*?)\*/\s*(?:@\w+\s*)*(public\s+[^{\n;]+)",
        re.DOTALL,
    )
    for ruta in sorted(carpeta_java.glob("*.java")):
        src = ruta.read_text(encoding="utf-8", errors="replace")
        entradas: list[dict[str, Any]] = []
        for m in re_jdoc.finditer(src):
            firma = " ".join(m.group(2).strip().split())
            linea = src.count("\n", 0, m.start(2)) + 1
            entradas.append(
                {
                    "firma": firma,
                    "doc": _limpiar_docblock(m.group(1)),
                    "linea": linea,
                }
            )
        if entradas:
            archivos_doc.append({"archivo": ruta.name, "entradas": entradas})
    return archivos_doc


def _render_pagina(
    titulo: str,
    cuerpo_html: str,
    nav_activo: str,
    prefijo_raiz: str,
    modulos_py: list[dict[str, Any]],
    breadcrumbs: str = "",
) -> str:
    """Envuelve un fragmento HTML en el layout común con barra lateral y estilos."""
    enlaces_guias = []
    for _, dest, etq in PAGINAS_MD:
        cls = ' class="active" aria-current="page"' if nav_activo == dest else ""
        enlaces_guias.append(f'<li><a href="{prefijo_raiz}{dest}"{cls}>{html.escape(etq)}</a></li>')

    enlaces_api = []
    for dest, etq in (
        ("api/index.html", "Índice general de API"),
        ("api/menu_central_js.html", "Panel HTML (JSDoc)"),
        ("api/ejemplo_java.html", "Ejemplos Java (Javadoc)"),
    ):
        cls = ' class="active" aria-current="page"' if nav_activo == dest else ""
        enlaces_api.append(f'<li><a href="{prefijo_raiz}{dest}"{cls}>{etq}</a></li>')
    for mod in modulos_py:
        clave = f"api/{mod['nombre']}.html"
        cls = ' class="active" aria-current="page"' if nav_activo == clave else ""
        enlaces_api.append(
            f'<li><a href="{prefijo_raiz}{clave}"{cls}>{html.escape(mod["nombre"])}.py</a></li>'
        )

    bc_html = f'<nav class="breadcrumbs" aria-label="Ruta de navegación">{breadcrumbs}</nav>' if breadcrumbs else ""
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(titulo)} · Documentación Evaluador DAM</title>
  <link rel="stylesheet" href="{prefijo_raiz}assets/style.css">
</head>
<body>
<a class="skip-link" href="#contenido-principal">Ir al contenido principal</a>
<div class="layout">
  <aside class="sidebar">
    <div class="brand">
      <a href="{prefijo_raiz}index.html">Evaluador DAM</a>
      <small>Documentación navegable · v1.2.3</small>
    </div>
    <nav aria-label="Documentación del proyecto">
      <div class="nav-group">Guías del proyecto</div>
      <ul>
        {''.join(enlaces_guias)}
      </ul>
      <div class="nav-group">Referencia API (Código)</div>
      <ul>
        {''.join(enlaces_api)}
      </ul>
    </nav>
  </aside>
  <main id="contenido-principal" class="content">
    {bc_html}
    <article class="doc-card">
      {cuerpo_html}
    </article>
  </main>
</div>
</body>
</html>
"""


def generar_documentacion_html(
    repo_dir: Path = BASE_DIR,
    salida_dir: Path | None = None,
) -> dict[str, Any]:
    """Genera el sitio HTML completo de documentación en ``docs/html/``.

    Args:
        repo_dir: Ruta raíz del repositorio ``evaluador-dam``.
        salida_dir: Carpeta destino; por defecto ``<repo_dir>/docs/html``.

    Returns:
        Resumen con ruta de entrada ``index``, número de páginas generadas y símbolos indexados.
    """
    out = (salida_dir or (repo_dir / "docs" / "html")).resolve()
    api_dir = out / "api"
    assets_dir = out / "assets"
    api_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "style.css").write_text(ESTILO_CSS, encoding="utf-8")

    # 1) Extraer APIs de código (Python, JSDoc, Javadoc)
    modulos_py: list[dict[str, Any]] = []
    for py_file in sorted(repo_dir.glob("*.py")):
        if py_file.name.startswith("test_"):
            continue
        modulos_py.append(extraer_api_python(py_file))

    jsdoc_fns = (
        extraer_api_jsdoc_html(repo_dir / "menu_central.html")
        if (repo_dir / "menu_central.html").is_file()
        else []
    )
    javadoc_files = extraer_api_javadoc(repo_dir / "entregas_ejemplo" / "Ana_Garcia_Lopez")

    indice_busqueda: list[dict[str, str]] = []
    paginas_creadas = 0

    # 2) Renderizar guías Markdown
    for rel_md, dest_html, etq in PAGINAS_MD:
        ruta_md = repo_dir / rel_md
        if not ruta_md.is_file():
            continue
        cuerpo = markdown_a_html(ruta_md.read_text(encoding="utf-8", errors="replace"))
        if dest_html == "index.html":
            accesos = (
                '<h2>Acceso rápido a la documentación técnica</h2>'
                '<div class="grid-cards">'
                '<a class="mini-card" href="instalacion.html"><strong>Guía de instalación</strong><small>Requisitos, Ollama, PyMuPDF, Moodle y tarea programada.</small></a>'
                '<a class="mini-card" href="manual_usuario.html"><strong>Manual de usuario</strong><small>Panel HTML, perfiles día/noche, rubrica_tarea.json y SdAs.</small></a>'
                '<a class="mini-card" href="arquitectura.html"><strong>Arquitectura y módulos</strong><small>Flujo de datos, contratos JSON/CSV y seguridad.</small></a>'
                '<a class="mini-card" href="api/index.html"><strong>Referencia de API (Código)</strong><small>Buscador en vivo de módulos Python, JSDoc y Javadoc.</small></a>'
                '</div>'
            )
            cuerpo = accesos + cuerpo
        html_final = _render_pagina(
            titulo=etq,
            cuerpo_html=cuerpo,
            nav_activo=dest_html,
            prefijo_raiz="",
            modulos_py=modulos_py,
            breadcrumbs=f'<a href="index.html">Inicio</a> / {html.escape(etq)}' if dest_html != "index.html" else "",
        )
        (out / dest_html).write_text(html_final, encoding="utf-8")
        paginas_creadas += 1

    # 3) Páginas de API Python
    for mod in modulos_py:
        primera_linea = (mod["doc"].splitlines()[0] if mod["doc"] else "Módulo Python del proyecto.").strip()
        indice_busqueda.append(
            {
                "tipo": "Python",
                "nombre": f"{mod['nombre']}.py",
                "resumen": primera_linea,
                "url": f"{mod['nombre']}.html",
            }
        )
        bloques: list[str] = [
            f'<h1><span class="badge badge-py">Python</span>{html.escape(mod["archivo"])}</h1>',
            f'<pre class="symbol-doc" style="background:#eff6ff;color:#1e293b;border-left:4px solid #2563eb;">{html.escape(mod["doc"] or "Sin docstring de módulo.")}</pre>',
        ]
        if mod["clases"]:
            bloques.append("<h2>Clases</h2>")
            for cl in mod["clases"]:
                anchor = f"class-{cl['nombre']}"
                indice_busqueda.append(
                    {
                        "tipo": "Python",
                        "nombre": f"{mod['nombre']}.{cl['nombre']}",
                        "resumen": (cl["doc"].splitlines()[0] if cl["doc"] else "Clase pública").strip(),
                        "url": f"{mod['nombre']}.html#{anchor}",
                    }
                )
                bloques.append(
                    f'<div class="symbol-card" id="{anchor}">'
                    f'<div class="symbol-sig">class {html.escape(cl["nombre"])}</div>'
                    f'<p class="symbol-doc">{html.escape(cl["doc"] or "Sin descripción.")}</p>'
                    f'<div class="meta-line">{html.escape(mod["archivo"])}:{cl["linea"]}</div>'
                )
                for met in cl["metodos"]:
                    m_anchor = f"{cl['nombre']}-{met['nombre']}"
                    indice_busqueda.append(
                        {
                            "tipo": "Python",
                            "nombre": f"{mod['nombre']}.{cl['nombre']}.{met['nombre']}()",
                            "resumen": (met["doc"].splitlines()[0] if met["doc"] else "Método público").strip(),
                            "url": f"{mod['nombre']}.html#{m_anchor}",
                        }
                    )
                    bloques.append(
                        f'<div style="margin-top:10px;padding-left:12px;border-left:3px solid #cbd5e1;" id="{m_anchor}">'
                        f'<div class="symbol-sig">{html.escape(met["firma"])}</div>'
                        f'<p class="symbol-doc">{html.escape(met["doc"] or "Sin descripción.")}</p>'
                        f'</div>'
                    )
                bloques.append("</div>")

        if mod["funciones"]:
            bloques.append("<h2>Funciones públicas</h2>")
            for fn in mod["funciones"]:
                anchor = f"fn-{fn['nombre']}"
                indice_busqueda.append(
                    {
                        "tipo": "Python",
                        "nombre": f"{mod['nombre']}.{fn['nombre']}()",
                        "resumen": (fn["doc"].splitlines()[0] if fn["doc"] else "Función pública").strip(),
                        "url": f"{mod['nombre']}.html#{anchor}",
                    }
                )
                bloques.append(
                    f'<div class="symbol-card" id="{anchor}">'
                    f'<div class="symbol-sig">{html.escape(fn["firma"])}</div>'
                    f'<p class="symbol-doc">{html.escape(fn["doc"] or "Sin descripción.")}</p>'
                    f'<div class="meta-line">{html.escape(mod["archivo"])}:{fn["linea"]}</div>'
                    f'</div>'
                )

        html_mod = _render_pagina(
            titulo=f"API · {mod['archivo']}",
            cuerpo_html="\n".join(bloques),
            nav_activo=f"api/{mod['nombre']}.html",
            prefijo_raiz="../",
            modulos_py=modulos_py,
            breadcrumbs=f'<a href="../index.html">Inicio</a> / <a href="index.html">API</a> / {html.escape(mod["archivo"])}',
        )
        (api_dir / f"{mod['nombre']}.html").write_text(html_mod, encoding="utf-8")
        paginas_creadas += 1

    # 4) Página JSDoc (menu_central.html)
    bloques_js = [
        '<h1><span class="badge badge-js">JSDoc</span>Panel Central · menu_central.html</h1>',
        '<p>Funciones JavaScript del cliente web del Panel Central extraídas automáticamente desde sus bloques JSDoc.</p>',
    ]
    for fn in jsdoc_fns:
        anchor = f"js-{fn['nombre']}"
        indice_busqueda.append(
            {
                "tipo": "JSDoc",
                "nombre": f"menu_central.html · {fn['nombre']}()",
                "resumen": (fn["doc"].splitlines()[0] if fn["doc"] else "Función JS").strip(),
                "url": f"menu_central_js.html#{anchor}",
            }
        )
        bloques_js.append(
            f'<div class="symbol-card" id="{anchor}">'
            f'<div class="symbol-sig">{html.escape(fn["firma"])}</div>'
            f'<p class="symbol-doc">{html.escape(fn["doc"])}</p>'
            f'<div class="meta-line">menu_central.html:{fn["linea"]}</div>'
            f'</div>'
        )
    (api_dir / "menu_central_js.html").write_text(
        _render_pagina(
            titulo="API JSDoc · menu_central.html",
            cuerpo_html="\n".join(bloques_js),
            nav_activo="api/menu_central_js.html",
            prefijo_raiz="../",
            modulos_py=modulos_py,
            breadcrumbs='<a href="../index.html">Inicio</a> / <a href="index.html">API</a> / menu_central.html (JSDoc)',
        ),
        encoding="utf-8",
    )
    paginas_creadas += 1

    # 5) Página Javadoc (ejemplos Java)
    bloques_java = [
        '<h1><span class="badge badge-java">Javadoc</span>Ejemplos Java de referencia</h1>',
        '<p>Clases y métodos Java documentados con Javadoc en <code>entregas_ejemplo/Ana_Garcia_Lopez/</code>.</p>',
    ]
    for jfile in javadoc_files:
        bloques_java.append(f'<h2>{html.escape(jfile["archivo"])}</h2>')
        for ent in jfile["entradas"]:
            anchor = re.sub(r"[^a-zA-Z0-9]+", "-", f"{jfile['archivo']}-{ent['linea']}").strip("-")
            indice_busqueda.append(
                {
                    "tipo": "Javadoc",
                    "nombre": f"{jfile['archivo']} · {ent['firma']}",
                    "resumen": (ent["doc"].splitlines()[0] if ent["doc"] else "Javadoc").strip(),
                    "url": f"ejemplo_java.html#{anchor}",
                }
            )
            bloques_java.append(
                f'<div class="symbol-card" id="{anchor}">'
                f'<div class="symbol-sig">{html.escape(ent["firma"])}</div>'
                f'<p class="symbol-doc">{html.escape(ent["doc"])}</p>'
                f'<div class="meta-line">entregas_ejemplo/Ana_Garcia_Lopez/{html.escape(jfile["archivo"])}:{ent["linea"]}</div>'
                f'</div>'
            )
    (api_dir / "ejemplo_java.html").write_text(
        _render_pagina(
            titulo="API Javadoc · Ejemplos Java",
            cuerpo_html="\n".join(bloques_java),
            nav_activo="api/ejemplo_java.html",
            prefijo_raiz="../",
            modulos_py=modulos_py,
            breadcrumbs='<a href="../index.html">Inicio</a> / <a href="index.html">API</a> / Ejemplos Java (Javadoc)',
        ),
        encoding="utf-8",
    )
    paginas_creadas += 1

    # 6) Índice general de API con buscador interactivo offline
    tarjetas_mods = "".join(
        f'<a class="mini-card" href="{html.escape(m["nombre"])}.html">'
        f'<strong><span class="badge badge-py">Python</span>{html.escape(m["archivo"])}</strong>'
        f'<small>{html.escape((m["doc"].splitlines()[0] if m["doc"] else "Módulo Python").strip())}</small>'
        f'</a>'
        for m in modulos_py
    )
    idx_json = json.dumps(indice_busqueda, ensure_ascii=False).replace("</", "<\\/")
    cuerpo_api_index = f"""
<h1>Referencia de API (Python · JSDoc · Javadoc)</h1>
<p>Se han indexado <strong>{len(indice_busqueda)} símbolos públicos</strong> repartidos en {len(modulos_py)} módulos Python, {len(jsdoc_fns)} funciones JSDoc y {len(javadoc_files)} archivos Javadoc.</p>
<label for="apiSearch" class="sr-only">Buscar función, clase o módulo en la API</label>
<input type="search" id="apiSearch" class="search-box" placeholder="Buscar función, clase o módulo (p. ej. extraer_contenido_pdf, evaluar, cargarEstado, Biblioteca)..." oninput="filtrarApi()">
<div id="searchResults" class="search-results" role="status" aria-live="polite"></div>
<h2>Frontend y ejemplos</h2>
<div class="grid-cards">
  <a class="mini-card" href="menu_central_js.html"><strong><span class="badge badge-js">JSDoc</span>menu_central.html</strong><small>{len(jsdoc_fns)} funciones JavaScript del Panel Central HTML.</small></a>
  <a class="mini-card" href="ejemplo_java.html"><strong><span class="badge badge-java">Javadoc</span>Ejemplos Java (1º DAM)</strong><small>Biblioteca.java, Libro.java y Main.java con Javadoc completo.</small></a>
</div>
<h2>Módulos Python</h2>
<div class="grid-cards">{tarjetas_mods}</div>
<script>
const API_INDEX = {idx_json};
/**
 * Filtra en tiempo real los símbolos de la API según el texto introducido en el buscador.
 *
 * @returns {{void}}
 */
function filtrarApi() {{
  const q = (document.getElementById("apiSearch").value || "").trim().toLowerCase();
  const box = document.getElementById("searchResults");
  if (!q) {{ box.innerHTML = ""; return; }}
  const hits = API_INDEX.filter(it =>
    it.nombre.toLowerCase().includes(q) || it.resumen.toLowerCase().includes(q) || it.tipo.toLowerCase().includes(q)
  ).slice(0, 30);
  if (!hits.length) {{
    box.innerHTML = "<p style='color:#475569;'>Sin coincidencias para esa búsqueda.</p>";
    return;
  }}
  box.innerHTML = hits.map(it => {{
    const cls = it.tipo === "JSDoc" ? "badge-js" : (it.tipo === "Javadoc" ? "badge-java" : "badge-py");
    return `<div class="search-item"><span class="badge ${{cls}}">${{it.tipo}}</span><a href="${{it.url}}">${{it.nombre}}</a><small>${{it.resumen}}</small></div>`;
  }}).join("");
}}
</script>
"""
    (api_dir / "index.html").write_text(
        _render_pagina(
            titulo="Índice general de API",
            cuerpo_html=cuerpo_api_index,
            nav_activo="api/index.html",
            prefijo_raiz="../",
            modulos_py=modulos_py,
            breadcrumbs='<a href="../index.html">Inicio</a> / Referencia de API',
        ),
        encoding="utf-8",
    )
    paginas_creadas += 1

    return {
        "index": str(out / "index.html"),
        "paginas": paginas_creadas,
        "simbolos": len(indice_busqueda),
        "modulos_py": len(modulos_py),
        "funciones_jsdoc": len(jsdoc_fns),
        "archivos_javadoc": len(javadoc_files),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera documentación HTML navegable en docs/html/.")
    parser.add_argument("--repo", type=str, default=str(BASE_DIR), help="Ruta raíz del repositorio.")
    parser.add_argument("--salida", type=str, default="", help="Carpeta de salida (por defecto <repo>/docs/html).")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    salida = Path(args.salida).resolve() if args.salida else None
    res = generar_documentacion_html(repo, salida)
    print(
        f"[OK] Documentación HTML generada en {res['index']} "
        f"({res['paginas']} páginas, {res['simbolos']} símbolos: "
        f"{res['modulos_py']} módulos Python, {res['funciones_jsdoc']} JSDoc, {res['archivos_javadoc']} Javadoc)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
