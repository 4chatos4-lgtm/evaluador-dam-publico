#!/usr/bin/env python3
"""Auditor automático de accesibilidad web (WCAG 2.1/2.2, WAI-ARIA y usabilidad básica).

Diseñado sin dependencias externas (solo biblioteca estándar de Python >= 3.10) y
compatible con Python 3.10/3.11+. Utiliza ``html.parser.HTMLParser`` en lugar de
expresiones regulares para analizar HTML y evitar falsos positivos de análisis
estático.

Las herramientas automáticas no sustituyen la revisión manual ni las pruebas con
lectores de pantalla (NVDA, VoiceOver, TalkBack).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
import re
import sys

DIRS_EXCLUIDOS = frozenset({
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    "evaluaciones_moodle",
    "informes_evaluacion",
    "entregas_ejemplo",
})

TEXTOS_ENLACE_GENERICOS = frozenset({
    "haz clic aquí",
    "haz clic aqui",
    "clic aquí",
    "clic aqui",
    "pincha aquí",
    "pincha aqui",
    "pulsa aquí",
    "pulsa aqui",
    "click here",
    "here",
    "aquí",
    "aqui",
    "ver más",
    "ver mas",
    "leer más",
    "leer mas",
    "más",
    "mas",
    "more",
})

TAGS_NO_INTERACTIVOS = frozenset({"div", "span", "p", "li", "td", "tr", "section", "article"})
TAGS_INPUT_SIN_LABEL = frozenset({"hidden", "submit", "button", "reset", "image"})
TAGS_VOID = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})

RE_HEX_COLOR = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
RE_CSS_VAR_DEF = re.compile(r"(--[a-zA-Z0-9_-]+)\s*:\s*(#[0-9a-fA-F]{3,6})\s*;")
RE_CSS_VAR_REF = re.compile(r"^var\(\s*(--[a-zA-Z0-9_-]+)\s*\)$", re.IGNORECASE)
RE_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
RE_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
RE_OUTLINE_NONE = re.compile(r"outline\s*:\s*(?:none|0)\b", re.IGNORECASE)
RE_FOCUS_VISIBLE = re.compile(r":focus-visible\b", re.IGNORECASE)
RE_MOTION = re.compile(r"\b(?:transition|animation)\s*:", re.IGNORECASE)
RE_REDUCED_MOTION = re.compile(r"prefers-reduced-motion\s*:\s*reduce", re.IGNORECASE)
RE_ROOT_BLOCK = re.compile(r":root\s*\{([^}]*)\}", re.DOTALL | re.IGNORECASE)


def _resolver_color_css(valor: str, vars_css: dict[str, str]) -> str | None:
    """Resuelve un color CSS sólido (hex, ``var(--...)``, ``white`` o ``black``)."""
    limpio = valor.strip().lower()
    if limpio.endswith("!important"):
        limpio = limpio[: -len("!important")].strip()
    if limpio == "white":
        return "#ffffff"
    if limpio == "black":
        return "#000000"
    m_var = RE_CSS_VAR_REF.match(limpio)
    if m_var:
        ref = vars_css.get(m_var.group(1).lower())
        return ref.lower() if ref and RE_HEX_COLOR.match(ref.strip()) else None
    if RE_HEX_COLOR.match(limpio):
        return limpio
    return None


def _expandir_hex(color: str) -> tuple[int, int, int] | None:
    """Convierte un color hexadecimal ``#RGB`` o ``#RRGGBB`` en tupla RGB ``(0-255)``."""
    m = RE_HEX_COLOR.match(color.strip())
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def calcular_luminancia_relativa(color_hex: str) -> float:
    """Calcula la luminancia relativa WCAG 2.x de un color hexadecimal.

    Args:
        color_hex: Color hexadecimal en formato ``#RGB`` o ``#RRGGBB``.

    Returns:
        Luminancia relativa en el intervalo ``[0.0, 1.0]``.

    Raises:
        ValueError: Si la cadena no es un color hexadecimal válido.
    """
    rgb = _expandir_hex(color_hex)
    if rgb is None:
        raise ValueError(f"Color hexadecimal no válido: {color_hex}")
    canales: list[float] = []
    for valor in rgb:
        srgb = valor / 255.0
        if srgb <= 0.03928:
            canales.append(srgb / 12.92)
        else:
            canales.append(((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * canales[0] + 0.7152 * canales[1] + 0.0722 * canales[2]


def calcular_contraste_wcag(color_fg: str, color_bg: str) -> float:
    """Calcula la relación de contraste WCAG 2.x entre texto y fondo.

    Args:
        color_fg: Color hexadecimal de primer plano (texto/icono).
        color_bg: Color hexadecimal de fondo.

    Returns:
        Relación de contraste (entre ``1.0`` y ``21.0``).
    """
    l1 = calcular_luminancia_relativa(color_fg)
    l2 = calcular_luminancia_relativa(color_bg)
    mas_claro = max(l1, l2)
    mas_oscuro = min(l1, l2)
    return (mas_claro + 0.05) / (mas_oscuro + 0.05)


@dataclass
class _ElementoActivo:
    """Estado temporal de un elemento abierto durante el parseo HTML."""

    tag: str
    attrs: dict[str, str]
    linea: int
    texto: list[str] = field(default_factory=list)
    tiene_img_alt: bool = False


class _InspectorHTMLAccesibilidad(HTMLParser):
    """Analizador HTML basado en ``HTMLParser`` para detectar barreras de accesibilidad."""

    def __init__(self, nombre_archivo: str) -> None:
        super().__init__(convert_charrefs=True)
        self.nombre = nombre_archivo
        self.criticos: list[str] = []
        self.avisos: list[str] = []

        self.tiene_html = False
        self.html_lang = ""
        self.tiene_title = False
        self.texto_title: list[str] = []
        self.en_title = False
        self.tiene_main = False
        self.tiene_header_o_nav = False
        self.tiene_skip_link = False
        self.primeros_enlaces = 0
        self.en_style = False
        self.en_script = False
        self.css_bloques: list[str] = []

        self.niveles_encabezado: list[tuple[int, int]] = []
        self.labels_for: set[str] = set()
        self.controles_form: list[tuple[str, dict[str, str], int, bool]] = []
        self.pila: list[_ElementoActivo] = []

    def _dentro_de_label(self) -> bool:
        return any(el.tag == "label" for el in self.pila)

    def _en_script_o_style(self) -> bool:
        return self.en_script or self.en_style

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        linea, _ = self.getpos()
        mapa = {k.lower(): (v if v is not None else "") for k, v in attrs}

        if t == "script":
            self.en_script = True
            return
        if t == "style":
            self.en_style = True
            return
        if self._en_script_o_style():
            return

        if t == "html":
            self.tiene_html = True
            self.html_lang = mapa.get("lang", "").strip()
        elif t == "title":
            self.tiene_title = True
            self.en_title = True
        elif t == "meta" and mapa.get("name", "").strip().lower() == "viewport":
            contenido = mapa.get("content", "").lower().replace(" ", "")
            if "user-scalable=no" in contenido or "user-scalable=0" in contenido:
                self.criticos.append(
                    f"{self.nombre}:{linea} [WCAG 1.4.4] viewport bloquea el zoom (user-scalable=no)."
                )
            if "maximum-scale=1" in contenido:
                self.criticos.append(
                    f"{self.nombre}:{linea} [WCAG 1.4.4] viewport restringe el zoom (maximum-scale=1)."
                )
        elif t == "main" or mapa.get("role", "").strip().lower() == "main":
            self.tiene_main = True
        elif t in {"header", "nav"}:
            self.tiene_header_o_nav = True

        # tabindex > 0
        tab_raw = mapa.get("tabindex", "").strip()
        if tab_raw:
            try:
                if int(tab_raw) > 0:
                    self.criticos.append(
                        f"{self.nombre}:{linea} [WCAG 2.4.3] tabindex='{tab_raw}' altera el orden lógico de foco."
                    )
            except ValueError:
                pass

        # onclick en elemento no interactivo
        if "onclick" in mapa and t in TAGS_NO_INTERACTIVOS:
            if not mapa.get("role", "").strip() and "tabindex" not in mapa:
                self.criticos.append(
                    f"{self.nombre}:{linea} [WCAG 2.1.1] <{t}> con onclick sin role ni tabindex (usa <button>)."
                )
            elif "onkeydown" not in mapa and "onkeyup" not in mapa:
                self.avisos.append(
                    f"{self.nombre}:{linea} [WCAG 2.1.1 / WAVE] <{t}> con onclick inline "
                    "(manejador dependiente del ratón; usa <button> o addEventListener)."
                )

        # img sin atributo alt
        if t == "img":
            if "alt" not in mapa:
                self.criticos.append(
                    f"{self.nombre}:{linea} [WCAG 1.1.1] <img> sin atributo alt."
                )
            else:
                alt_val = mapa.get("alt", "").strip()
                if alt_val:
                    for el in self.pila:
                        if el.tag in {"a", "button"}:
                            el.tiene_img_alt = True

        # labels y controles de formulario
        if t == "label" and mapa.get("for", "").strip():
            self.labels_for.add(mapa["for"].strip())
        if t in {"input", "select", "textarea"}:
            tipo = mapa.get("type", "text").strip().lower() if t == "input" else t
            if not (t == "input" and tipo in TAGS_INPUT_SIN_LABEL):
                self.controles_form.append((t, mapa, linea, self._dentro_de_label()))

        # th sin scope
        if t == "th" and not mapa.get("scope", "").strip():
            self.avisos.append(
                f"{self.nombre}:{linea} [WCAG 1.3.1] <th> sin atributo scope ('col' o 'row')."
            )

        # skip-link heurístico en primeros enlaces
        if t == "a" and "href" in mapa:
            self.primeros_enlaces += 1
            href = mapa.get("href", "").strip()
            clases = mapa.get("class", "").lower()
            if self.primeros_enlaces <= 2 and href.startswith("#") and len(href) > 1:
                if "skip" in clases or href in {"#main", "#contenido", "#contenido-principal", "#content"}:
                    self.tiene_skip_link = True

        # Modales sin role/aria-modal
        role_val = mapa.get("role", "").strip().lower()
        cls_val = mapa.get("class", "").lower()
        es_modal_cls = any(tok in {"modal", "modal-backdrop", "dialog-backdrop"} for tok in cls_val.split())
        if role_val == "dialog" and mapa.get("aria-modal", "").strip().lower() != "true":
            self.avisos.append(
                f"{self.nombre}:{linea} [ICT 1.3 / ARIA] role='dialog' sin aria-modal='true'."
            )
        elif es_modal_cls and role_val != "dialog" and "backdrop" not in cls_val:
            self.avisos.append(
                f"{self.nombre}:{linea} [ICT 1.3 / ARIA] posible modal sin role='dialog'."
            )

        if t not in TAGS_VOID:
            self.pila.append(_ElementoActivo(tag=t, attrs=mapa, linea=linea))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script":
            self.en_script = False
            return
        if t == "style":
            self.en_style = False
            return
        if self._en_script_o_style():
            return
        if t == "title":
            self.en_title = False

        idx = -1
        for i in range(len(self.pila) - 1, -1, -1):
            if self.pila[i].tag == t:
                idx = i
                break
        if idx == -1:
            return

        elem = self.pila.pop(idx)
        texto = " ".join(" ".join(elem.texto).split())

        if elem.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            nivel = int(elem.tag[1])
            self.niveles_encabezado.append((nivel, elem.linea))
            if not texto and not elem.tiene_img_alt:
                self.criticos.append(
                    f"{self.nombre}:{elem.linea} [WCAG 2.4.6] encabezado <{elem.tag}> vacío."
                )

        if elem.tag == "button" or (elem.tag == "a" and "href" in elem.attrs):
            nombre_acc = (
                texto
                or elem.attrs.get("aria-label", "").strip()
                or elem.attrs.get("aria-labelledby", "").strip()
                or elem.attrs.get("title", "").strip()
                or ("img" if elem.tiene_img_alt else "")
            )
            if not nombre_acc:
                self.criticos.append(
                    f"{self.nombre}:{elem.linea} [WCAG 4.1.2] <{elem.tag}> sin nombre accesible."
                )
            elif elem.tag == "a" and texto.lower() in TEXTOS_ENLACE_GENERICOS:
                if not elem.attrs.get("aria-label", "").strip():
                    self.avisos.append(
                        f"{self.nombre}:{elem.linea} [WCAG 2.4.4 / Krug] enlace poco descriptivo ('{texto}')."
                    )

    def handle_data(self, data: str) -> None:
        if self.en_style:
            self.css_bloques.append(data)
            return
        if self.en_script:
            return
        if self.en_title:
            self.texto_title.append(data)
        for el in self.pila:
            if el.tag in {"h1", "h2", "h3", "h4", "h5", "h6", "button", "a"}:
                el.texto.append(data)

    def finalizar(self) -> tuple[list[str], list[str]]:
        """Ejecuta las comprobaciones globales del documento tras completar el parseo."""
        if not self.tiene_html or not self.html_lang:
            self.criticos.append(
                f"{self.nombre}:1 [WCAG 3.1.1] falta atributo lang en <html>."
            )
        title_txt = " ".join(" ".join(self.texto_title).split())
        if not self.tiene_title or not title_txt:
            self.criticos.append(
                f"{self.nombre}:1 [WCAG 2.4.2] falta <title> o está vacío."
            )
        if not self.tiene_main:
            self.criticos.append(
                f"{self.nombre}:1 [WCAG 1.3.1 / 2.4.1] falta landmark <main>."
            )
        if not any(n == 1 for n, _ in self.niveles_encabezado):
            self.criticos.append(
                f"{self.nombre}:1 [WCAG 1.3.1] falta encabezado principal <h1>."
            )

        # Saltos de nivel de encabezados
        prev_nivel = 0
        for nivel, lin in self.niveles_encabezado:
            if prev_nivel and nivel > prev_nivel + 1:
                self.avisos.append(
                    f"{self.nombre}:{lin} [WCAG 1.3.1] salto de encabezado h{prev_nivel} -> h{nivel}."
                )
            prev_nivel = nivel

        # Controles de formulario sin etiqueta asociada
        for tag, mapa, lin, dentro_lbl in self.controles_form:
            cid = mapa.get("id", "").strip()
            tiene_lbl = (
                dentro_lbl
                or (cid != "" and cid in self.labels_for)
                or bool(mapa.get("aria-label", "").strip())
                or bool(mapa.get("aria-labelledby", "").strip())
                or bool(mapa.get("title", "").strip())
            )
            if not tiene_lbl:
                self.criticos.append(
                    f"{self.nombre}:{lin} [WCAG 1.3.1 / 3.3.2] <{tag}> sin <label for> ni aria-label."
                )

        # Enlace de salto al contenido principal
        if self.tiene_header_o_nav and not self.tiene_skip_link:
            self.avisos.append(
                f"{self.nombre}:1 [WCAG 2.4.1] falta enlace de salto (skip-link) al contenido principal."
            )

        # Comprobaciones básicas sobre CSS embebido
        css_todo = "\n".join(self.css_bloques)
        if css_todo.strip():
            tiene_fv = bool(RE_FOCUS_VISIBLE.search(css_todo))
            if RE_OUTLINE_NONE.search(css_todo) and not tiene_fv:
                self.criticos.append(
                    f"{self.nombre}:1 [WCAG 2.4.7] se usa 'outline: none/0' sin alternativa :focus-visible."
                )
            elif not tiene_fv:
                self.avisos.append(
                    f"{self.nombre}:1 [WCAG 2.4.7] falta regla CSS :focus-visible para foco de teclado."
                )
            if RE_MOTION.search(css_todo) and not RE_REDUCED_MOTION.search(css_todo):
                self.avisos.append(
                    f"{self.nombre}:1 [WCAG 2.3.3] hay transiciones/animaciones sin prefers-reduced-motion."
                )

            # Contraste en variables :root y por bloque/herencia CSS
            vars_css: dict[str, str] = {}
            for bloque in RE_ROOT_BLOCK.findall(css_todo):
                for k, v in RE_CSS_VAR_DEF.findall(bloque):
                    vars_css[k.lower()] = v.lower()

            for fg_key in ("--text", "--muted"):
                fg = vars_css.get(fg_key)
                if not fg:
                    continue
                for bg_key in ("--bg", "--surface"):
                    bg = vars_css.get(bg_key)
                    if not bg:
                        continue
                    try:
                        ratio = calcular_contraste_wcag(fg, bg)
                    except ValueError:
                        continue
                    if ratio < 4.5:
                        self.criticos.append(
                            f"{self.nombre}:1 [WCAG 1.4.3] contraste insuficiente {fg_key} ({fg}) "
                            f"sobre {bg_key} ({bg}): {ratio:.2f}:1 (< 4.5:1)."
                        )

            css_sin_comentarios = RE_CSS_COMMENT.sub("", css_todo)
            reglas_css: list[tuple[str, str | None, str | None]] = []
            fondos_selector: dict[str, str] = {}
            for sel_raw, cuerpo in RE_CSS_RULE.findall(css_sin_comentarios):
                sel_bloque = " ".join(sel_raw.split())
                if not sel_bloque or sel_bloque.startswith("@") or sel_bloque.lower() == ":root":
                    continue
                decls: dict[str, str] = {}
                for parte in cuerpo.split(";"):
                    if ":" not in parte:
                        continue
                    prop, val = parte.split(":", 1)
                    decls[prop.strip().lower()] = val.strip()
                fg = _resolver_color_css(decls["color"], vars_css) if "color" in decls else None
                bg_raw = decls.get("background-color") or decls.get("background")
                bg = _resolver_color_css(bg_raw, vars_css) if bg_raw else None
                for sel_ind in (s.strip() for s in sel_bloque.split(",")):
                    if not sel_ind or sel_ind.startswith("@"):
                        continue
                    reglas_css.append((sel_ind, fg, bg))
                    if bg and not any(p in sel_ind for p in (":hover", ":active", ":focus")):
                        fondos_selector[sel_ind] = bg

            vistos_contraste: set[tuple[str, str, str]] = set()
            for sel_ind, fg, bg in reglas_css:
                if not fg:
                    continue
                bg_efectivo = bg
                if not bg_efectivo and " " in sel_ind:
                    padre = sel_ind.rsplit(" ", 1)[0].strip()
                    bg_efectivo = fondos_selector.get(padre)
                if not bg_efectivo:
                    continue
                clave_c = (sel_ind, fg, bg_efectivo)
                if clave_c in vistos_contraste:
                    continue
                vistos_contraste.add(clave_c)
                try:
                    ratio = calcular_contraste_wcag(fg, bg_efectivo)
                except ValueError:
                    continue
                if ratio < 4.5:
                    self.criticos.append(
                        f"{self.nombre}:1 [WCAG 1.4.3] contraste insuficiente en '{sel_ind}' "
                        f"({fg} sobre {bg_efectivo}): {ratio:.2f}:1 (< 4.5:1)."
                    )

        return self.criticos, self.avisos


def auditar_html_texto(html_texto: str, nombre_archivo: str = "documento.html") -> tuple[list[str], list[str]]:
    """Audita un documento HTML en memoria según reglas WCAG 2.1/2.2, ARIA y Krug.

    Args:
        html_texto: Contenido completo del archivo HTML.
        nombre_archivo: Etiqueta de ruta o nombre para identificar los hallazgos.

    Returns:
        Tupla ``(criticos, avisos)`` con los mensajes encontrados.
    """
    inspector = _InspectorHTMLAccesibilidad(nombre_archivo)
    inspector.feed(html_texto)
    inspector.close()
    return inspector.finalizar()


def _listar_html(raiz: Path) -> list[Path]:
    """Localiza archivos ``.html`` / ``.htm`` ignorando carpetas excluidas."""
    if raiz.is_file():
        return [raiz] if raiz.suffix.lower() in {".html", ".htm"} else []
    encontrados: list[Path] = []
    for ruta in sorted(raiz.rglob("*")):
        if not ruta.is_file() or ruta.suffix.lower() not in {".html", ".htm"}:
            continue
        rel = ruta.relative_to(raiz)
        if any(part in DIRS_EXCLUIDOS for part in rel.parts[:-1]):
            continue
        encontrados.append(ruta)
    return encontrados


def auditar_accesibilidad_ruta(ruta: Path) -> tuple[int, list[str], list[str]]:
    """Audita todos los archivos HTML contenidos en un archivo o directorio.

    Args:
        ruta: Archivo HTML o directorio raíz a inspeccionar.

    Returns:
        Tupla ``(num_archivos, criticos, avisos)``.
    """
    archivos = _listar_html(ruta)
    criticos: list[str] = []
    avisos: list[str] = []
    base = ruta if ruta.is_dir() else ruta.parent
    for arch in archivos:
        rel = arch.relative_to(base).as_posix()
        try:
            texto = arch.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            avisos.append(f"{rel}:1 no se pudo leer el archivo ({exc}).")
            continue
        c, a = auditar_html_texto(texto, nombre_archivo=rel)
        criticos.extend(c)
        avisos.extend(a)
    return len(archivos), criticos, avisos


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI del auditor de accesibilidad.

    Args:
        argv: Lista opcional de argumentos de línea de comandos.

    Returns:
        ``0`` si no hay hallazgos críticos (ni avisos en modo ``--estricto``),
        ``1`` en caso contrario.
    """
    parser = argparse.ArgumentParser(
        description="Audita accesibilidad HTML/CSS (WCAG 2.1/2.2, WAI-ARIA, ICT y Krug)."
    )
    parser.add_argument("--repo", type=str, default=".", help="Directorio raíz del proyecto.")
    parser.add_argument(
        "--ruta",
        type=str,
        default="",
        help="Archivo HTML o subcarpeta específica a auditar.",
    )
    parser.add_argument(
        "--estricto",
        action="store_true",
        help="Devuelve código de salida 1 también si existen avisos.",
    )
    args = parser.parse_args(argv)

    objetivo = Path(args.ruta).resolve() if args.ruta else Path(args.repo).resolve()
    if not objetivo.exists():
        print(f"[ERROR] La ruta no existe: {objetivo}", file=sys.stderr)
        return 1

    num_arch, criticos, avisos = auditar_accesibilidad_ruta(objetivo)
    print(f"Auditoría de accesibilidad · {objetivo} ({num_arch} archivo/s HTML)")
    if avisos:
        print(f"\nAvisos ({len(avisos)}):")
        for av in avisos:
            print(f"  [AVISO] {av}")
    if criticos:
        print(f"\nHallazgos críticos ({len(criticos)}):")
        for cr in criticos:
            print(f"  [CRÍTICO] {cr}")
        return 1
    if args.estricto and avisos:
        print("\n[AVISO] Modo estricto: existen avisos de accesibilidad pendientes.")
        return 1

    print("\n[OK] Auditoría de accesibilidad limpia: 0 hallazgos críticos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
