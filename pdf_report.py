"""Generador de informes de evaluación en PDF (100% biblioteca estándar Python).

Genera documentos PDF 1.4 válidos con compresión FlateDecode, codificación
WinAnsiEncoding (soporte nativo de tildes, eñes, signos de apertura y euro),
diseño académico limpio, tabla de rúbrica y paginación automática.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ollama_client import ResultadoEvaluacion

# Tamaño A4 en puntos (72 pt = 1 pulgada)
PAGE_W = 595.28
PAGE_H = 841.89
MARGIN_L = 46.0
MARGIN_R = 46.0
MARGIN_T = 46.0
MARGIN_B = 54.0
CONTENT_W = PAGE_W - MARGIN_L - MARGIN_R

# Paleta de colores RGB (0.0 a 1.0)
COLOR_NAVY = (0.11, 0.22, 0.39)
COLOR_BLUE = (0.16, 0.42, 0.72)
COLOR_TEXT = (0.13, 0.16, 0.21)
COLOR_MUTED = (0.42, 0.47, 0.54)
COLOR_LIGHT_BG = (0.96, 0.97, 0.99)
COLOR_ZEBRA = (0.975, 0.982, 0.994)
COLOR_BORDER = (0.83, 0.87, 0.92)
COLOR_WHITE = (1.0, 1.0, 1.0)
COLOR_GREEN = (0.09, 0.50, 0.28)
COLOR_GREEN_BG = (0.91, 0.97, 0.93)
COLOR_TEAL = (0.08, 0.46, 0.48)
COLOR_TEAL_BG = (0.91, 0.97, 0.97)
COLOR_BLUE_BG = (0.91, 0.95, 0.99)
COLOR_AMBER = (0.72, 0.43, 0.04)
COLOR_AMBER_BG = (0.99, 0.96, 0.89)
COLOR_RED = (0.72, 0.16, 0.16)
COLOR_RED_BG = (0.99, 0.92, 0.92)

# Reemplazos de caracteres Unicode frecuentes fuera de cp1252
_UNICODE_FALLBACKS = {
    "\u2192": "->",
    "\u2190": "<-",
    "\u21d2": "=>",
    "\u2264": "<=",
    "\u2265": ">=",
    "\u2260": "!=",
    "\u2713": "[OK]",
    "\u2714": "[OK]",
    "\u2717": "[X]",
    "\u2718": "[X]",
    "\u2022": "-",
    "\u25aa": "-",
    "\u25cf": "-",
    "\u00a0": " ",
    "\u200b": "",
    "\ufeff": "",
}


def _sanear_texto(texto: str) -> str:
    """Normaliza saltos de línea y caracteres fuera de WinAnsi (cp1252)."""
    limpio = texto.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    for orig, rep in _UNICODE_FALLBACKS.items():
        if orig in limpio:
            limpio = limpio.replace(orig, rep)
    # Asegurar que cualquier carácter no representable en cp1252 se degrade limpiamente
    return limpio.encode("cp1252", errors="replace").decode("cp1252")


def _pdf_escape(texto: str) -> bytes:
    """Codifica texto a WinAnsi (cp1252) y escapa caracteres especiales de PDF."""
    raw = _sanear_texto(texto).encode("cp1252", errors="replace")
    out = bytearray()
    for b in raw:
        if b in (0x28, 0x29, 0x5C):  # '(', ')', '\'
            out.append(0x5C)
        out.append(b)
    return bytes(out)


def _ancho_char_relativo(ch: str, bold: bool = False, mono: bool = False) -> float:
    """Devuelve el ancho relativo (fracción del tamaño de fuente) de un carácter."""
    if mono:
        return 0.60
    if ch == " ":
        return 0.28
    if ch in "ilIjtf.,:;!'|()[]¡":
        return 0.28 if not bold else 0.31
    if ch in "r-/`\"":
        return 0.35 if not bold else 0.38
    if ch in "mwMW@%":
        return 0.85 if not bold else 0.90
    if ch.isupper() or ch in "ÁÉÍÓÚÜÑ":
        return 0.69 if not bold else 0.73
    if ch.isdigit():
        return 0.56 if not bold else 0.58
    return 0.53 if not bold else 0.57


def medir_texto(texto: str, font_size: float, font: str = "F1") -> float:
    """Estima el ancho en puntos de una cadena con un pequeño margen de seguridad."""
    bold = font == "F2"
    mono = font == "F4"
    # Margen de seguridad del 4% para evitar desbordamientos en visores estrictos
    return sum(_ancho_char_relativo(c, bold=bold, mono=mono) for c in texto) * font_size * 1.04


def ajustar_lineas(
    texto: str,
    max_width: float,
    font_size: float,
    font: str = "F1",
) -> list[str]:
    """Divide un texto en líneas que caben dentro de max_width."""
    texto = _sanear_texto(texto)
    resultado: list[str] = []
    for parrafo in texto.split("\n"):
        parrafo_strip = parrafo.strip()
        if not parrafo_strip:
            resultado.append("")
            continue

        palabras = parrafo_strip.split(" ")
        linea_actual = ""
        for palabra in palabras:
            if not palabra:
                continue
            candidata = f"{linea_actual} {palabra}".strip() if linea_actual else palabra
            if medir_texto(candidata, font_size, font) <= max_width:
                linea_actual = candidata
            else:
                if linea_actual:
                    resultado.append(linea_actual)
                    linea_actual = ""
                # Si una sola palabra (ej. una ruta o URL larga) excede max_width, trocearla
                if medir_texto(palabra, font_size, font) > max_width:
                    trozo = ""
                    for ch in palabra:
                        if medir_texto(trozo + ch, font_size, font) <= max_width:
                            trozo += ch
                        else:
                            if trozo:
                                resultado.append(trozo)
                            trozo = ch
                    linea_actual = trozo
                else:
                    linea_actual = palabra
        if linea_actual:
            resultado.append(linea_actual)

    return resultado if resultado else [""]


def etiqueta_calificacion(
    nota: float, nota_maxima: float
) -> tuple[str, tuple[float, float, float], tuple[float, float, float]]:
    """Devuelve (etiqueta, color_texto, color_fondo) según la escala sobre 10."""
    sobre_10 = (nota / nota_maxima * 10.0) if nota_maxima > 0 else 0.0
    if sobre_10 >= 9.0:
        return "SOBRESALIENTE", COLOR_GREEN, COLOR_GREEN_BG
    if sobre_10 >= 7.0:
        return "NOTABLE", COLOR_BLUE, COLOR_BLUE_BG
    if sobre_10 >= 6.0:
        return "BIEN", COLOR_TEAL, COLOR_TEAL_BG
    if sobre_10 >= 5.0:
        return "SUFICIENTE", COLOR_AMBER, COLOR_AMBER_BG
    return "INSUFICIENTE", COLOR_RED, COLOR_RED_BG


def _fmt_nota(valor: float) -> str:
    """Formatea una calificación al estilo español (ej. 8,50 o 10)."""
    if abs(valor - round(valor)) < 0.005:
        return str(int(round(valor)))
    return f"{valor:.2f}".replace(".", ",")


@dataclass
class _PdfCanvas:
    """Constructor multipágina de instrucciones PDF."""

    paginas: list[list[bytes]]
    pagina_actual: list[bytes]
    y: float

    @classmethod
    def crear(cls) -> "_PdfCanvas":
        primera: list[bytes] = []
        return cls(paginas=[primera], pagina_actual=primera, y=PAGE_H - MARGIN_T)

    def nueva_pagina(self) -> None:
        nueva: list[bytes] = []
        self.paginas.append(nueva)
        self.pagina_actual = nueva
        self.y = PAGE_H - MARGIN_T

    def asegurar_espacio(self, altura_necesaria: float) -> bool:
        """Crea nueva página si no queda suficiente espacio vertical. Devuelve True si saltó."""
        if self.y - altura_necesaria < MARGIN_B:
            self.nueva_pagina()
            return True
        return False

    def cmd(self, instruccion: str | bytes) -> None:
        if isinstance(instruccion, str):
            self.pagina_actual.append(instruccion.encode("ascii"))
        else:
            self.pagina_actual.append(instruccion)

    def rect(
        self,
        x: float,
        y_bottom: float,
        w: float,
        h: float,
        fill: tuple[float, float, float] | None = None,
        stroke: tuple[float, float, float] | None = None,
        line_width: float = 0.6,
    ) -> None:
        self.cmd("q")
        if fill is not None:
            self.cmd(f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg")
        if stroke is not None:
            self.cmd(f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG {line_width:.2f} w")
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.cmd(f"{x:.2f} {y_bottom:.2f} {w:.2f} {h:.2f} re {op}")
        self.cmd("Q")

    def linea(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: tuple[float, float, float] = COLOR_BORDER,
        line_width: float = 0.7,
    ) -> None:
        self.cmd(
            f"q {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG {line_width:.2f} w "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S Q"
        )

    def texto(
        self,
        x: float,
        y: float,
        cadena: str,
        font: str = "F1",
        size: float = 10.0,
        color: tuple[float, float, float] = COLOR_TEXT,
    ) -> None:
        esc = _pdf_escape(cadena)
        self.cmd(
            b"q "
            + f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg ".encode("ascii")
            + f"BT /{font} {size:.2f} Tf {x:.2f} {y:.2f} Td (".encode("ascii")
            + esc
            + b") Tj ET Q"
        )

    def texto_centrado(
        self,
        cx: float,
        y: float,
        cadena: str,
        font: str = "F1",
        size: float = 10.0,
        color: tuple[float, float, float] = COLOR_TEXT,
    ) -> None:
        w = medir_texto(cadena, size, font)
        self.texto(cx - w / 2.0, y, cadena, font=font, size=size, color=color)

    def texto_derecha(
        self,
        x_right: float,
        y: float,
        cadena: str,
        font: str = "F1",
        size: float = 10.0,
        color: tuple[float, float, float] = COLOR_TEXT,
    ) -> None:
        w = medir_texto(cadena, size, font)
        self.texto(x_right - w, y, cadena, font=font, size=size, color=color)

    def compilar_pdf(self, pie_izquierdo: str) -> bytes:
        """Añade pies de página y serializa el documento PDF completo."""
        total_paginas = len(self.paginas)
        for idx, pagina in enumerate(self.paginas, start=1):
            y_linea = MARGIN_B - 14.0
            y_texto = MARGIN_B - 28.0
            pie_cmds = [
                f"q {COLOR_BORDER[0]:.3f} {COLOR_BORDER[1]:.3f} {COLOR_BORDER[2]:.3f} RG 0.60 w "
                f"{MARGIN_L:.2f} {y_linea:.2f} m {PAGE_W - MARGIN_R:.2f} {y_linea:.2f} l S Q".encode(
                    "ascii"
                ),
                b"q "
                + f"{COLOR_MUTED[0]:.3f} {COLOR_MUTED[1]:.3f} {COLOR_MUTED[2]:.3f} rg ".encode(
                    "ascii"
                )
                + f"BT /F1 8.50 Tf {MARGIN_L:.2f} {y_texto:.2f} Td (".encode("ascii")
                + _pdf_escape(pie_izquierdo)
                + b") Tj ET Q",
            ]
            der = f"Página {idx} de {total_paginas}"
            x_der = (PAGE_W - MARGIN_R) - medir_texto(der, 8.5, "F1")
            pie_cmds.append(
                b"q "
                + f"{COLOR_MUTED[0]:.3f} {COLOR_MUTED[1]:.3f} {COLOR_MUTED[2]:.3f} rg ".encode(
                    "ascii"
                )
                + f"BT /F1 8.50 Tf {x_der:.2f} {y_texto:.2f} Td (".encode("ascii")
                + _pdf_escape(der)
                + b") Tj ET Q"
            )
            pagina.extend(pie_cmds)

        # Objetos PDF:
        # 1: Catalog
        # 2: Pages
        # 3..6: Fuentes (F1..F4)
        # 7..: Pares (Page, ContentStream)
        objetos: list[bytes] = []
        font_defs = [
            ("F1", "Helvetica"),
            ("F2", "Helvetica-Bold"),
            ("F3", "Helvetica-Oblique"),
            ("F4", "Courier"),
        ]
        first_page_obj = 3 + len(font_defs)
        page_ids = [first_page_obj + i * 2 for i in range(total_paginas)]

        # 1: Catalog
        objetos.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        # 2: Pages
        kids = " ".join(f"{pid} 0 R" for pid in page_ids)
        objetos.append(
            f"<< /Type /Pages /Kids [ {kids} ] /Count {total_paginas} >>".encode("ascii")
        )
        # 3..6: Fonts con WinAnsiEncoding para soporte completo de español
        for _, basefont in font_defs:
            objetos.append(
                f"<< /Type /Font /Subtype /Type1 /BaseFont /{basefont} /Encoding /WinAnsiEncoding >>".encode(
                    "ascii"
                )
            )

        font_resources = " ".join(
            f"/{alias} {3 + i} 0 R" for i, (alias, _) in enumerate(font_defs)
        )

        # Páginas y streams comprimidos
        for idx, pagina in enumerate(self.paginas):
            content_id = first_page_obj + idx * 2 + 1
            raw_stream = b"\n".join(pagina)
            compressed = zlib.compress(raw_stream, level=6)

            page_dict = (
                f"<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [ 0 0 {PAGE_W:.2f} {PAGE_H:.2f} ] "
                f"/Resources << /Font << {font_resources} >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
            objetos.append(page_dict)

            stream_obj = (
                f"<< /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode(
                    "ascii"
                )
                + compressed
                + b"\nendstream"
            )
            objetos.append(stream_obj)

        # Metadatos PDF neutros (sin autor personal ni rutas locales)
        info_id = len(objetos) + 1
        info_obj = b"<< /Author () /Creator (Evaluador DAM) /Producer (Evaluador DAM) >>"
        objetos.append(info_obj)

        # Serialización PDF 1.4 con tabla xref exacta
        out = bytearray()
        out.extend(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for obj_num, obj_bytes in enumerate(objetos, start=1):
            offsets.append(len(out))
            out.extend(f"{obj_num} 0 obj\n".encode("ascii"))
            out.extend(obj_bytes)
            out.extend(b"\nendobj\n")

        xref_offset = len(out)
        out.extend(f"xref\n0 {len(objetos) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

        out.extend(
            (
                f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R /Info {info_id} 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(out)


def _dibujar_titulo_seccion(pdf: _PdfCanvas, titulo: str) -> None:
    pdf.asegurar_espacio(36.0)
    pdf.y -= 8.0
    pdf.rect(MARGIN_L, pdf.y - 2.0, 4.0, 14.0, fill=COLOR_BLUE)
    pdf.texto(MARGIN_L + 10.0, pdf.y, titulo, font="F2", size=12.0, color=COLOR_NAVY)
    pdf.y -= 8.0
    pdf.linea(MARGIN_L, pdf.y, PAGE_W - MARGIN_R, pdf.y, color=COLOR_BORDER, line_width=0.6)
    pdf.y -= 12.0


def _dibujar_lista_vinetas(
    pdf: _PdfCanvas,
    items: list[str],
    color_punto: tuple[float, float, float],
    texto_vacio: str,
) -> None:
    if not items:
        pdf.asegurar_espacio(18.0)
        pdf.texto(MARGIN_L + 8.0, pdf.y, texto_vacio, font="F3", size=9.5, color=COLOR_MUTED)
        pdf.y -= 16.0
        return

    line_h = 13.5
    max_w = CONTENT_W - 22.0
    for item in items:
        lineas = ajustar_lineas(item, max_w, 9.8, "F1")
        pdf.asegurar_espacio(line_h * min(2, len(lineas)) + 6.0)
        # Cuadradito indicador de viñeta
        pdf.rect(MARGIN_L + 6.0, pdf.y + 1.8, 4.5, 4.5, fill=color_punto)
        for linea in lineas:
            pdf.asegurar_espacio(line_h + 2.0)
            pdf.texto(MARGIN_L + 18.0, pdf.y, linea, font="F1", size=9.8, color=COLOR_TEXT)
            pdf.y -= line_h
        pdf.y -= 3.5


def _filtrar_avisos_alumno(avisos: list[str] | None) -> list[str]:
    """Descarta avisos técnicos internos que no deben mostrarse al alumno."""
    return [
        av.strip()
        for av in (avisos or [])
        if av
        and av.strip()
        and not any(
            k in av.lower()
            for k in (
                "instala '7zip'",
                "extractor .rar/.7z",
                "ollama",
                "ejecuta el script desde windows",
                "[interno]",
                "pdftoppm",
                "pypdfium2",
                "pymupdf",
                "revísalo manualmente",
                "revisalo manualmente",
            )
        )
    ]


def limpiar_texto_plano_alumno(texto: str) -> str:
    """Normaliza un texto de retroalimentación a prosa humana limpia sin Markdown ni signos artificiales."""
    if not texto:
        return ""
    s = str(texto).replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\u2014", " - ").replace("\u2013", "-")
    s = s.replace("\u00ab", '"').replace("\u00bb", '"')
    s = s.replace("\u00b7", ",")
    s = re.sub(r"^\s*#{1,6}\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"^\s*[-*•]\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def formatear_retroalimentacion_texto_plano(
    nombre_alumno: str,
    modulo: str,
    titulo_ejercicio: str,
    evaluacion: ResultadoEvaluacion,
    avisos: list[str] | None = None,
    fecha: datetime | None = None,
    incluir_cabecera: bool = True,
) -> str:
    """Construye la retroalimentación del alumno en texto plano natural, sin estructura de informe."""
    comentario = limpiar_texto_plano_alumno(getattr(evaluacion, "comentario_alumno", "") or "")
    parrafos: list[str] = []

    if comentario:
        parrafos.extend([p.strip() for p in re.split(r"\n\s*\n", comentario) if p.strip()])
    else:
        resumen = limpiar_texto_plano_alumno(evaluacion.resumen_general or "")
        if resumen:
            parrafos.append(resumen)

        detalles_crit: list[str] = []
        for crit in evaluacion.criterios:
            com_c = limpiar_texto_plano_alumno(crit.comentario or "")
            if com_c and com_c not in ("-", "Ok", "OK", "Correcto"):
                if not any(com_c.lower() in p.lower() for p in parrafos):
                    detalles_crit.append(com_c)
        if detalles_crit:
            parrafos.append(" ".join(detalles_crit))

        mejoras = [
            limpiar_texto_plano_alumno(x)
            for x in (evaluacion.aspectos_a_mejorar or [])
            if x and x.strip()
        ]
        mejoras_filtradas = [
            m
            for m in mejoras
            if not any(
                frase in m.lower()
                for frase in (
                    "no se observan aspectos",
                    "no hay aspectos significativos",
                    "no se han detectado errores",
                )
            )
            and not any(m.lower() in p.lower() for p in parrafos)
        ]
        if mejoras_filtradas:
            parrafos.append(" ".join(mejoras_filtradas))

        recoms = [
            limpiar_texto_plano_alumno(x)
            for x in (evaluacion.recomendaciones or [])
            if x and x.strip()
            and not any(x.strip().lower() in p.lower() for p in parrafos)
        ]
        if recoms:
            parrafos.append(" ".join(recoms[:2]))

    if not parrafos:
        parrafos.append("Entrega revisada.")

    avisos_limpios = _filtrar_avisos_alumno(avisos)
    if avisos_limpios:
        parrafos.append("Nota sobre los archivos entregados: " + " ".join(avisos_limpios))

    cuerpo = "\n\n".join(parrafos)
    if not incluir_cabecera:
        return cuerpo

    etiqueta, _, _ = etiqueta_calificacion(evaluacion.calificacion_final, evaluacion.calificacion_maxima)
    nota_str = f"{_fmt_nota(evaluacion.calificacion_final)} / {_fmt_nota(evaluacion.calificacion_maxima)}"
    fecha_txt = (fecha or datetime.now()).strftime("%d/%m/%Y")
    cabecera = "\n".join(
        [
            f"{titulo_ejercicio} ({modulo})",
            f"Alumno: {nombre_alumno} | Fecha: {fecha_txt}",
            f"Calificación: {nota_str} ({etiqueta})",
        ]
    )
    return f"{cabecera}\n\n{cuerpo}\n"


def guardar_retroalimentacion_txt(ruta_pdf: Path, texto_plano: str) -> Path:
    """Guarda junto al PDF un archivo .txt en texto plano listo para copiar/pegar en Moodle."""
    nombre_txt = re.sub(r"_evaluacion\.pdf$", "_retroalimentacion.txt", ruta_pdf.name, flags=re.IGNORECASE)
    if nombre_txt == ruta_pdf.name:
        nombre_txt = f"{ruta_pdf.stem}_retroalimentacion.txt"
    ruta_txt = ruta_pdf.with_name(nombre_txt)
    ruta_txt.parent.mkdir(parents=True, exist_ok=True)
    ruta_txt.write_text(texto_plano.rstrip() + "\n", encoding="utf-8")
    return ruta_txt


def _generar_pdf_texto_plano(
    ruta_salida: Path,
    nombre_alumno: str,
    modulo: str,
    titulo_ejercicio: str,
    evaluacion: ResultadoEvaluacion,
    avisos: list[str] | None = None,
    fecha: datetime | None = None,
) -> Path:
    """Genera un PDF sobrio de solo texto plano en párrafos, sin banners, tablas ni secciones numeradas."""
    fecha = fecha or datetime.now()
    texto_completo = formatear_retroalimentacion_texto_plano(
        nombre_alumno=nombre_alumno,
        modulo=modulo,
        titulo_ejercicio=titulo_ejercicio,
        evaluacion=evaluacion,
        avisos=avisos,
        fecha=fecha,
        incluir_cabecera=True,
    )

    pdf = _PdfCanvas.crear()
    pdf.y = PAGE_H - MARGIN_T - 8.0
    line_h = 15.0
    color_negro = (0.10, 0.10, 0.10)

    bloques = texto_completo.strip().split("\n\n")
    for idx_b, bloque in enumerate(bloques):
        for linea_orig in bloque.split("\n"):
            linea_orig = linea_orig.strip()
            if not linea_orig:
                continue
            font = "F2" if idx_b == 0 and linea_orig.startswith("Calificación:") else "F1"
            size = 10.5
            for ln in ajustar_lineas(linea_orig, CONTENT_W, size, font):
                pdf.asegurar_espacio(line_h + 2.0)
                pdf.texto(MARGIN_L, pdf.y, ln, font=font, size=size, color=color_negro)
                pdf.y -= line_h
        pdf.y -= 8.0

    pdf_bytes = pdf.compilar_pdf(pie_izquierdo="")
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)
    ruta_salida.write_bytes(pdf_bytes)
    return ruta_salida


def generar_informe_pdf(
    ruta_salida: Path,
    nombre_alumno: str,
    modulo: str,
    titulo_ejercicio: str,
    evaluacion: ResultadoEvaluacion,
    archivos_evaluados: list[str],
    avisos: list[str] | None = None,
    modelo_ollama: str = "",
    fecha: datetime | None = None,
    ras_evaluados: str = "",
    estilo: str = "texto_plano",
) -> Path:
    """Genera y guarda la retroalimentación en PDF para un alumno.

    Por defecto usa `estilo="texto_plano"` (texto corrido natural sin estructura de informe).
    Si se solicita `estilo="informe"`, genera el formato clásico con cabecera y tabla de rúbrica.
    """
    fecha = fecha or datetime.now()
    if estilo != "informe":
        return _generar_pdf_texto_plano(
            ruta_salida=ruta_salida,
            nombre_alumno=nombre_alumno,
            modulo=modulo,
            titulo_ejercicio=titulo_ejercicio,
            evaluacion=evaluacion,
            avisos=avisos,
            fecha=fecha,
        )

    fecha_str = fecha.strftime("%d/%m/%Y %H:%M")

    pdf = _PdfCanvas.crear()

    # 1. Banda superior corporativa
    banner_h = 74.0
    banner_y = PAGE_H - banner_h
    pdf.rect(0, banner_y, PAGE_W, banner_h, fill=COLOR_NAVY)
    pdf.rect(0, banner_y, PAGE_W, 4.0, fill=COLOR_BLUE)

    pdf.texto(
        MARGIN_L,
        PAGE_H - 29.0,
        "INFORME DE EVALUACIÓN Y RETROALIMENTACIÓN",
        font="F2",
        size=15.0,
        color=COLOR_WHITE,
    )
    prefijo_curso = "" if "dam" in modulo.lower() else "1º DAM · "
    subtitulo = f"{prefijo_curso}{modulo} · {titulo_ejercicio}"
    sub_lineas = ajustar_lineas(subtitulo, CONTENT_W, 10.0, "F1")
    pdf.texto(
        MARGIN_L,
        PAGE_H - 48.0,
        sub_lineas[0],
        font="F1",
        size=10.0,
        color=(0.82, 0.89, 0.98),
    )
    if len(sub_lineas) > 1:
        pdf.texto(
            MARGIN_L,
            PAGE_H - 61.0,
            sub_lineas[1],
            font="F1",
            size=9.5,
            color=(0.82, 0.89, 0.98),
        )

    pdf.y = banner_y - 18.0

    # 2. Bloque de datos del alumno (izquierda) + tarjeta de calificación (derecha)
    card_h = 76.0
    card_y = pdf.y - card_h
    grade_w = 148.0
    info_w = CONTENT_W - grade_w - 12.0

    # Caja datos alumno
    pdf.rect(MARGIN_L, card_y, info_w, card_h, fill=COLOR_LIGHT_BG, stroke=COLOR_BORDER)
    pdf.texto(MARGIN_L + 12.0, card_y + card_h - 17.0, "ALUMNO/A", font="F2", size=8.0, color=COLOR_MUTED)
    nombre_lineas = ajustar_lineas(nombre_alumno, info_w - 24.0, 13.0, "F2")
    if len(nombre_lineas) == 1:
        pdf.texto(MARGIN_L + 12.0, card_y + card_h - 34.0, nombre_lineas[0], font="F2", size=13.0, color=COLOR_NAVY)
    else:
        nombre_lineas_sm = ajustar_lineas(nombre_alumno, info_w - 24.0, 10.5, "F2")
        pdf.texto(MARGIN_L + 12.0, card_y + card_h - 30.0, nombre_lineas_sm[0], font="F2", size=10.5, color=COLOR_NAVY)
        pdf.texto(MARGIN_L + 12.0, card_y + card_h - 42.0, nombre_lineas_sm[1], font="F2", size=10.5, color=COLOR_NAVY)
    pdf.texto(
        MARGIN_L + 12.0,
        card_y + 24.0,
        f"Fecha de corrección: {fecha_str}",
        font="F1",
        size=9.0,
        color=COLOR_TEXT,
    )
    archivos_visibles = [
        a for a in archivos_evaluados if not a.startswith("[+")
    ]
    num_archivos_mostrar = len(archivos_visibles) if archivos_visibles else len(archivos_evaluados)
    info_extra = f"Archivos revisados: {num_archivos_mostrar}"
    if ras_evaluados:
        ras_txt = ras_evaluados if len(ras_evaluados) <= 44 else ras_evaluados[:41] + "..."
        info_extra += f"   ·   {ras_txt}"
    pdf.texto(
        MARGIN_L + 12.0,
        card_y + 10.0,
        info_extra,
        font="F1",
        size=8.5,
        color=COLOR_MUTED,
    )

    # Caja calificación destacada
    etiqueta, color_nota, fondo_nota = etiqueta_calificacion(
        evaluacion.calificacion_final, evaluacion.calificacion_maxima
    )
    grade_x = MARGIN_L + info_w + 12.0
    pdf.rect(grade_x, card_y, grade_w, card_h, fill=fondo_nota, stroke=color_nota, line_width=1.0)
    pdf.texto_centrado(
        grade_x + grade_w / 2.0,
        card_y + card_h - 16.0,
        "CALIFICACIÓN FINAL",
        font="F2",
        size=8.0,
        color=color_nota,
    )
    nota_str = f"{_fmt_nota(evaluacion.calificacion_final)} / {_fmt_nota(evaluacion.calificacion_maxima)}"
    pdf.texto_centrado(
        grade_x + grade_w / 2.0,
        card_y + 32.0,
        nota_str,
        font="F2",
        size=21.0,
        color=color_nota,
    )
    # Insignia cualitativa
    badge_w = grade_w - 24.0
    pdf.rect(grade_x + 12.0, card_y + 8.0, badge_w, 16.0, fill=color_nota)
    pdf.texto_centrado(
        grade_x + grade_w / 2.0,
        card_y + 12.5,
        etiqueta,
        font="F2",
        size=8.5,
        color=COLOR_WHITE,
    )

    pdf.y = card_y - 16.0

    # 3. Valoración general (paginable en fragmentos si el texto es muy extenso)
    _dibujar_titulo_seccion(pdf, "1. Valoración general")
    resumen = evaluacion.resumen_general or "Sin valoración general registrada."
    lineas_resumen = ajustar_lineas(resumen, CONTENT_W - 24.0, 10.0, "F1")
    line_h = 14.0
    idx_res = 0
    while idx_res < len(lineas_resumen):
        pdf.asegurar_espacio(36.0)
        disponible = max(32.0, pdf.y - MARGIN_B - 6.0)
        max_lineas_bloque = max(1, int((disponible - 16.0) // line_h))
        trozo = lineas_resumen[idx_res : idx_res + max_lineas_bloque]
        box_h = max(32.0, len(trozo) * line_h + 16.0)
        box_y = pdf.y - box_h
        pdf.rect(MARGIN_L, box_y, CONTENT_W, box_h, fill=COLOR_LIGHT_BG, stroke=COLOR_BORDER)
        pdf.rect(MARGIN_L, box_y, 3.5, box_h, fill=COLOR_BLUE)
        ty = pdf.y - 17.0
        for linea in trozo:
            pdf.texto(MARGIN_L + 13.0, ty, linea, font="F1", size=10.0, color=COLOR_TEXT)
            ty -= line_h
        pdf.y = box_y - (6.0 if idx_res + len(trozo) < len(lineas_resumen) else 12.0)
        idx_res += len(trozo)

    # 4. Tabla de desglose por criterios de la rúbrica
    _dibujar_titulo_seccion(pdf, "2. Desglose por criterios de la rúbrica")

    col_crit_w = 145.0
    col_nota_w = 64.0
    col_com_w = CONTENT_W - col_crit_w - col_nota_w

    def dibujar_cabecera_tabla() -> None:
        hdr_h = 22.0
        pdf.asegurar_espacio(hdr_h + 24.0)
        y_bot = pdf.y - hdr_h
        pdf.rect(MARGIN_L, y_bot, CONTENT_W, hdr_h, fill=COLOR_NAVY)
        pdf.texto(MARGIN_L + 8.0, y_bot + 7.0, "Criterio", font="F2", size=9.0, color=COLOR_WHITE)
        pdf.texto_centrado(
            MARGIN_L + col_crit_w + col_nota_w / 2.0,
            y_bot + 7.0,
            "Nota",
            font="F2",
            size=9.0,
            color=COLOR_WHITE,
        )
        pdf.texto(
            MARGIN_L + col_crit_w + col_nota_w + 8.0,
            y_bot + 7.0,
            "Observaciones",
            font="F2",
            size=9.0,
            color=COLOR_WHITE,
        )
        pdf.y = y_bot

    dibujar_cabecera_tabla()

    if evaluacion.criterios:
        row_line_h = 12.2
        for idx, crit in enumerate(evaluacion.criterios):
            l_nombre = ajustar_lineas(crit.nombre, col_crit_w - 14.0, 9.0, "F2")
            l_com = ajustar_lineas(crit.comentario or "-", col_com_w - 14.0, 8.8, "F1")
            total_lines = max(len(l_nombre), len(l_com), 1)
            pos_ln = 0
            primera_parte = True
            while pos_ln < total_lines:
                if pdf.asegurar_espacio(row_line_h * 2 + 16.0):
                    dibujar_cabecera_tabla()
                disponible = max(row_line_h + 14.0, pdf.y - MARGIN_B - 4.0)
                cap_lines = max(1, int((disponible - 12.0) // row_line_h))
                sub_n = l_nombre[pos_ln : pos_ln + cap_lines]
                sub_c = l_com[pos_ln : pos_ln + cap_lines]
                chunk_lines = max(len(sub_n), len(sub_c), 1)
                row_h = chunk_lines * row_line_h + 12.0

                y_bot = pdf.y - row_h
                bg = COLOR_WHITE if idx % 2 == 0 else COLOR_ZEBRA
                pdf.rect(MARGIN_L, y_bot, CONTENT_W, row_h, fill=bg, stroke=COLOR_BORDER, line_width=0.45)

                x_c2 = MARGIN_L + col_crit_w
                x_c3 = x_c2 + col_nota_w
                pdf.linea(x_c2, y_bot, x_c2, pdf.y, color=COLOR_BORDER, line_width=0.45)
                pdf.linea(x_c3, y_bot, x_c3, pdf.y, color=COLOR_BORDER, line_width=0.45)

                ty = pdf.y - 14.0
                for ln in sub_n:
                    pdf.texto(MARGIN_L + 7.0, ty, ln, font="F2", size=9.0, color=COLOR_NAVY)
                    ty -= row_line_h

                if primera_parte:
                    nota_crit = f"{_fmt_nota(crit.puntuacion)} / {_fmt_nota(crit.puntuacion_maxima)}"
                    _, col_c, _ = etiqueta_calificacion(crit.puntuacion, crit.puntuacion_maxima)
                    pdf.texto_centrado(
                        x_c2 + col_nota_w / 2.0,
                        pdf.y - 14.0,
                        nota_crit,
                        font="F2",
                        size=9.2,
                        color=col_c,
                    )

                ty = pdf.y - 14.0
                for ln in sub_c:
                    pdf.texto(x_c3 + 7.0, ty, ln, font="F1", size=8.8, color=COLOR_TEXT)
                    ty -= row_line_h

                pdf.y = y_bot
                pos_ln += chunk_lines
                primera_parte = False

        # Fila TOTAL
        tot_h = 22.0
        pdf.asegurar_espacio(tot_h + 6.0)
        y_bot = pdf.y - tot_h
        pdf.rect(MARGIN_L, y_bot, CONTENT_W, tot_h, fill=COLOR_LIGHT_BG, stroke=COLOR_BORDER, line_width=0.6)
        pdf.texto(MARGIN_L + 8.0, y_bot + 7.0, "TOTAL", font="F2", size=9.5, color=COLOR_NAVY)
        pdf.texto_centrado(
            MARGIN_L + col_crit_w + col_nota_w / 2.0,
            y_bot + 7.0,
            nota_str,
            font="F2",
            size=9.5,
            color=color_nota,
        )
        pdf.texto(
            MARGIN_L + col_crit_w + col_nota_w + 8.0,
            y_bot + 7.0,
            f"Calificación cualitativa: {etiqueta.title()}",
            font="F2",
            size=9.0,
            color=COLOR_TEXT,
        )
        pdf.y = y_bot - 10.0
    else:
        pdf.asegurar_espacio(20.0)
        pdf.texto(
            MARGIN_L + 8.0,
            pdf.y - 12.0,
            "No se registró desglose por criterios.",
            font="F3",
            size=9.5,
            color=COLOR_MUTED,
        )
        pdf.y -= 24.0

    # 5. Puntos fuertes
    _dibujar_titulo_seccion(pdf, "3. Puntos fuertes")
    _dibujar_lista_vinetas(
        pdf,
        evaluacion.puntos_fuertes,
        color_punto=COLOR_GREEN,
        texto_vacio="No se han destacado puntos fuertes específicos.",
    )

    # 6. Aspectos a mejorar
    _dibujar_titulo_seccion(pdf, "4. Aspectos a mejorar y errores detectados")
    _dibujar_lista_vinetas(
        pdf,
        evaluacion.aspectos_a_mejorar,
        color_punto=COLOR_AMBER,
        texto_vacio="No se han detectado errores ni aspectos críticos a mejorar.",
    )

    # 7. Recomendaciones para el alumno
    _dibujar_titulo_seccion(pdf, "5. Recomendaciones para próximas entregas")
    _dibujar_lista_vinetas(
        pdf,
        evaluacion.recomendaciones,
        color_punto=COLOR_BLUE,
        texto_vacio="Sigue manteniendo el mismo nivel de calidad y orden en tus entregas.",
    )

    # 8. Archivos evaluados
    _dibujar_titulo_seccion(pdf, "6. Archivos entregados")
    lista_final = archivos_visibles or (
        ["Capturas de pantalla adjuntas"] if archivos_evaluados else []
    )
    if lista_final:
        for archivo in lista_final:
            lineas_a = ajustar_lineas(f"- {archivo}", CONTENT_W - 14.0, 8.6, "F4")
            pdf.asegurar_espacio(len(lineas_a) * 11.5 + 2.0)
            for ln in lineas_a:
                pdf.texto(MARGIN_L + 8.0, pdf.y, ln, font="F4", size=8.6, color=COLOR_MUTED)
                pdf.y -= 11.5
    else:
        pdf.asegurar_espacio(16.0)
        pdf.texto(
            MARGIN_L + 8.0,
            pdf.y,
            "No se encontraron archivos legibles en la entrega.",
            font="F3",
            size=9.2,
            color=COLOR_RED,
        )
        pdf.y -= 14.0

    # Filtrar posibles avisos técnicos internos del sistema para que no aparezcan en el PDF del alumno
    avisos_limpios = _filtrar_avisos_alumno(avisos)
    if avisos_limpios:
        pdf.y -= 6.0
        pdf.asegurar_espacio(20.0)
        pdf.texto(MARGIN_L + 8.0, pdf.y, "Observaciones sobre la entrega:", font="F2", size=8.8, color=COLOR_AMBER)
        pdf.y -= 12.0
        for aviso in avisos_limpios:
            for ln in ajustar_lineas(f"* {aviso}", CONTENT_W - 16.0, 8.5, "F1"):
                pdf.asegurar_espacio(12.0)
                pdf.texto(MARGIN_L + 12.0, pdf.y, ln, font="F1", size=8.5, color=COLOR_AMBER)
                pdf.y -= 11.5

    pie_izq = f"{prefijo_curso}{modulo} · {nombre_alumno}"
    if len(pie_izq) > 78:
        pie_izq = pie_izq[:75] + "..."

    pdf_bytes = pdf.compilar_pdf(pie_izquierdo=pie_izq)
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)
    ruta_salida.write_bytes(pdf_bytes)
    return ruta_salida
