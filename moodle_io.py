"""Utilidades de integración bidireccional con Moodle (offline ZIP + CSV).

Permite:
  1. Leer directamente el archivo .zip descargado desde Moodle
     ("Descargar todas las entregas"), tanto si viene organizado por carpetas
     como si viene plano con prefijo "Nombre_ID_assignsubmission_file_...".
  2. Generar "retroalimentacion_moodle.zip" con la estructura exacta que espera
     Moodle en "Subir múltiples archivos de retroalimentación en un zip".
  3. Rellenar la "Hoja de calificaciones" (.csv) descargada desde Moodle con
     las notas y comentarios generados, lista para "Subir hoja de calificaciones".
  4. Extraer texto de enunciados en .pdf, .docx, .odt, .md o .txt.
"""

from __future__ import annotations

import csv
import html
import re
import stat
import tempfile
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from constantes_dam import sanear_celda_csv
from lector_entregas import (
    _extraer_docx,
    _extraer_odt,
    limpiar_nombre_alumno,
)
from pdf_extractor import extraer_contenido_pdf

MAX_ZIP_ENTRADAS = 2000
MAX_BYTES_ARCHIVO_ZIP = 50 * 1024 * 1024
MAX_BYTES_TOTAL_ZIP = 300 * 1024 * 1024
MAX_RATIO_COMPRESION = 100
UMBRAL_MIN_RATIO_BYTES = 4 * 1024 * 1024

_RE_MOODLE_ID_CARPETA = re.compile(r"_(\d+)_assignsubmission_", re.IGNORECASE)
_RE_MOODLE_ID_FILA = re.compile(r"(\d+)")
_RE_MOODLE_ARCHIVO_PLANO = re.compile(
    r"^(.+?_\d+_assignsubmission_[^_/\\]+?)_(.+)$", re.IGNORECASE
)


def _normalizar_clave(texto: str) -> str:
    """Normaliza nombres y cabeceras (sin tildes, minúsculas, espacios colapsados)."""
    nfd = unicodedata.normalize("NFD", texto or "")
    sin_tildes = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", sin_tildes).strip().lower()


def extraer_id_moodle_carpeta(nombre_carpeta: str) -> str | None:
    """Extrae el ID numérico de entrega de Moodle desde el nombre de carpeta."""
    m = _RE_MOODLE_ID_CARPETA.search(nombre_carpeta)
    return m.group(1) if m else None


def preparar_fuente_entregas(
    ruta_entregas: Path,
) -> tuple[Path, tempfile.TemporaryDirectory[str] | None]:
    """Acepta una carpeta o un .zip descargado de Moodle y devuelve la carpeta raíz lista."""
    ruta = ruta_entregas.resolve()
    if ruta.is_dir():
        return ruta, None

    if not ruta.is_file() or ruta.suffix.lower() != ".zip":
        raise FileNotFoundError(
            f"La ruta de entregas debe ser una carpeta o un .zip de Moodle: {ruta}"
        )

    tmpdir = tempfile.TemporaryDirectory(prefix="moodle_entregas_")
    destino = Path(tmpdir.name)
    destino_res = destino.resolve()
    try:
        with zipfile.ZipFile(ruta, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRADAS:
                raise ValueError(
                    f"El archivo ZIP supera el máximo permitido de {MAX_ZIP_ENTRADAS} entradas."
                )

            tam_comprimido = ruta.stat().st_size or 1
            total_bytes = 0
            for info in infos:
                if info.is_dir():
                    continue
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError(f"Entrada ZIP rechazada por ser enlace simbólico: {info.filename}")

                raw_name = info.filename.replace("\\", "/")
                if re.search(r"[\x00-\x1f]", raw_name):
                    raise ValueError(f"Ruta ZIP inválida con caracteres de control: {info.filename!r}")
                partes = [p for p in raw_name.split("/") if p not in ("", ".")]
                if not partes:
                    continue
                if any(p == ".." or ":" in p for p in partes):
                    raise ValueError(f"Ruta ZIP insegura fuera de destino: {info.filename}")
                if any(p == "__MACOSX" for p in partes):
                    continue

                # Si Moodle exportó en modo plano ("Nombre_12345_assignsubmission_file_archivo.pdf")
                if len(partes) == 1:
                    m_plano = _RE_MOODLE_ARCHIVO_PLANO.match(partes[0])
                    if m_plano:
                        carpeta_virtual = m_plano.group(1)
                        nombre_real = m_plano.group(2)
                        if ".." in carpeta_virtual or ".." in nombre_real or "/" in nombre_real or "\\" in nombre_real:
                            raise ValueError(f"Ruta ZIP plana insegura: {info.filename}")
                        out_path = destino / carpeta_virtual / nombre_real
                    else:
                        out_path = destino / partes[0]
                else:
                    out_path = destino.joinpath(*partes)

                if not out_path.resolve().is_relative_to(destino_res):
                    raise ValueError(f"Ruta ZIP fuera del directorio destino: {info.filename}")
                if info.file_size > MAX_BYTES_ARCHIVO_ZIP:
                    raise ValueError(
                        f"El archivo '{info.filename}' excede el límite de {MAX_BYTES_ARCHIVO_ZIP // (1024 * 1024)} MB."
                    )

                out_path.parent.mkdir(parents=True, exist_ok=True)
                leidos_archivo = 0
                with zf.open(info, "r") as src, out_path.open("wb") as dst:
                    while True:
                        bloque = src.read(65536)
                        if not bloque:
                            break
                        leidos_archivo += len(bloque)
                        total_bytes += len(bloque)
                        if leidos_archivo > MAX_BYTES_ARCHIVO_ZIP:
                            raise ValueError(
                                f"El archivo '{info.filename}' excede el tamaño máximo al descomprimir."
                            )
                        if total_bytes > MAX_BYTES_TOTAL_ZIP:
                            raise ValueError(
                                f"El ZIP excede el límite total de {MAX_BYTES_TOTAL_ZIP // (1024 * 1024)} MB al descomprimir."
                            )
                        if total_bytes > max(tam_comprimido * MAX_RATIO_COMPRESION, UMBRAL_MIN_RATIO_BYTES):
                            raise ValueError("Ratio de compresión sospechoso (posible zip bomb).")
                        dst.write(bloque)

        # Si el ZIP envolvía todo dentro de una única carpeta contenedora, bajar un nivel
        hijos = [p for p in destino.iterdir() if not p.name.startswith(".")]
        if len(hijos) == 1 and hijos[0].is_dir():
            sub_hijos = [p for p in hijos[0].iterdir() if p.is_dir() and not p.name.startswith(".")]
            if sub_hijos:
                return hijos[0], tmpdir

        return destino, tmpdir
    except Exception:
        tmpdir.cleanup()
        raise


def generar_zip_retroalimentacion_moodle(
    carpeta_salida: Path,
    registros: list[dict[str, Any]],
    nombre_zip: str = "retroalimentacion_moodle.zip",
) -> tuple[Path, int]:
    """Crea un ZIP con los PDFs dentro de cada carpeta exacta de Moodle.

    En Moodle: Tarea -> Ver todas las entregas -> Acción de calificación ->
    "Subir múltiples archivos de retroalimentación en un zip".
    """
    carpeta_salida.mkdir(parents=True, exist_ok=True)
    ruta_zip = carpeta_salida / nombre_zip
    incluidos = 0

    vistos_arc: set[str] = set()
    with zipfile.ZipFile(ruta_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for reg in registros:
            carpeta_alumno = str(reg.get("carpeta_alumno", "")).strip()
            ruta_pdf_raw = str(reg.get("ruta_pdf", "")).strip()
            if not carpeta_alumno or not ruta_pdf_raw:
                continue
            if ".." in carpeta_alumno or "\\" in carpeta_alumno or ":" in carpeta_alumno or carpeta_alumno.startswith("/"):
                continue
            ruta_pdf = Path(ruta_pdf_raw)
            if not ruta_pdf.is_file():
                # Buscar también por nombre de archivo dentro de carpeta_salida (p. ej. Windows vs Linux)
                candidato = carpeta_salida / Path(ruta_pdf_raw.replace("\\", "/")).name
                if candidato.is_file():
                    ruta_pdf = candidato
                else:
                    continue

            arcname = f"{carpeta_alumno.strip('/')}/{ruta_pdf.name}"
            if arcname in vistos_arc:
                continue
            vistos_arc.add(arcname)
            zf.write(ruta_pdf, arcname=arcname)
            incluidos += 1

    return ruta_zip, incluidos


def _detectar_encoding_y_dialecto(ruta_csv: Path) -> tuple[str, str]:
    raw = ruta_csv.read_bytes()
    encoding = "utf-8-sig"
    try:
        texto = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = "cp1252"
        texto = raw.decode("cp1252", errors="replace")

    primera_linea = texto.splitlines()[0] if texto else ""
    delimitador = ";" if primera_linea.count(";") > primera_linea.count(",") else ","
    return encoding, delimitador


def rellenar_csv_moodle(
    ruta_csv_moodle: Path,
    carpeta_salida: Path,
    registros: list[dict[str, Any]],
    incluir_comentario: bool = True,
    nombre_salida: str = "calificaciones_moodle_relleno.csv",
) -> tuple[Path, int, int]:
    """Rellena la Hoja de calificaciones (.csv) exportada de Moodle con notas y comentarios."""
    if not ruta_csv_moodle.is_file():
        raise FileNotFoundError(f"No se encontró la hoja CSV de Moodle: {ruta_csv_moodle}")

    # Indexar registros por ID de Moodle y por nombre normalizado
    por_id: dict[str, dict[str, Any]] = {}
    por_nombre: dict[str, dict[str, Any]] = {}
    for reg in registros:
        carpeta = str(reg.get("carpeta_alumno", ""))
        mid = extraer_id_moodle_carpeta(carpeta)
        if mid:
            por_id[mid] = reg
        nombre_norm = _normalizar_clave(
            str(reg.get("nombre_alumno") or limpiar_nombre_alumno(carpeta))
        )
        if nombre_norm:
            por_nombre[nombre_norm] = reg

    encoding, delimitador = _detectar_encoding_y_dialecto(ruta_csv_moodle)
    with ruta_csv_moodle.open("r", encoding=encoding, newline="") as f:
        filas = list(csv.reader(f, delimiter=delimitador))

    if not filas:
        raise ValueError(f"La hoja CSV de Moodle está vacía: {ruta_csv_moodle}")

    cabecera = filas[0]
    cab_norm = [_normalizar_clave(c) for c in cabecera]

    def _buscar_col(candidatos: tuple[str, ...], excluir: tuple[str, ...] = ()) -> int | None:
        for idx, col in enumerate(cab_norm):
            if any(ex in col for ex in excluir):
                continue
            if any(col == c for c in candidatos):
                return idx
        for idx, col in enumerate(cab_norm):
            if any(ex in col for ex in excluir):
                continue
            if any(re.search(rf"\b{re.escape(c)}\b", col) for c in candidatos):
                return idx
        return None

    col_id = _buscar_col(("identificador", "identifier", "id"))
    col_nombre = _buscar_col(("nombre completo", "full name", "alumno", "estudiante"))
    col_nota = _buscar_col(
        ("calificacion", "grade"),
        excluir=("maxima", "maximum", "estado", "status", "escala", "scale"),
    )
    col_com = _buscar_col(("comentarios de retroalimentacion", "feedback comments", "comentarios"))

    if col_nota is None:
        raise ValueError(
            f"No se encontró la columna de calificación ('Calificación'/'Grade') en {ruta_csv_moodle.name}. "
            f"Columnas detectadas: {cabecera}"
        )

    es_espanol = any("calificacion" in c or "identificador" in c for c in cab_norm)
    emparejados = 0
    total_alumnos = 0

    filas_salida: list[list[str]] = [cabecera]
    for fila in filas[1:]:
        if not any(cell.strip() for cell in fila):
            continue
        total_alumnos += 1
        while len(fila) < len(cabecera):
            fila.append("")

        reg_match: dict[str, Any] | None = None
        if col_id is not None:
            m_id = _RE_MOODLE_ID_FILA.search(fila[col_id])
            if m_id and m_id.group(1) in por_id:
                reg_match = por_id[m_id.group(1)]

        if reg_match is None and col_nombre is not None:
            nombre_fila = _normalizar_clave(fila[col_nombre])
            reg_match = por_nombre.get(nombre_fila)

        if reg_match is not None:
            nota = float(reg_match["calificacion_final"])
            nota_txt = f"{nota:.2f}"
            if es_espanol:
                nota_txt = nota_txt.replace(".", ",")
            fila[col_nota] = nota_txt

            if incluir_comentario and col_com is not None:
                ev_dict = reg_match.get("evaluacion", {}) or {}
                comentario_txt = str(ev_dict.get("comentario_alumno") or "").strip()
                if not comentario_txt:
                    comentario_txt = str(ev_dict.get("resumen_general", "")).strip()
                comentario_txt = comentario_txt.replace("\r\n", "\n").replace("\r", "\n").strip()
                if comentario_txt:
                    fila[col_com] = sanear_celda_csv(comentario_txt)
            emparejados += 1

        filas_salida.append(fila)

    carpeta_salida.mkdir(parents=True, exist_ok=True)
    ruta_out = carpeta_salida / nombre_salida
    with ruta_out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimitador)
        writer.writerows(filas_salida)

    return ruta_out, emparejados, total_alumnos


class _HtmlEnunciadoATexto(HTMLParser):
    """Convierte HTML a texto limpio omitiendo estilos, scripts y metadatos."""

    _IGNORAR = frozenset({"script", "style", "noscript", "svg", "head", "template"})
    _BLOQUE = frozenset({"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "header", "footer"})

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
        if t in self._BLOQUE:
            self._partes.append("\n")
        elif t == "li":
            self._partes.append("\n- ")
        elif t in ("td", "th"):
            self._partes.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._IGNORAR:
            self._ignorar_prof = max(0, self._ignorar_prof - 1)
            return
        if self._ignorar_prof > 0:
            return
        if t in self._BLOQUE or t in ("ul", "ol", "table"):
            self._partes.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignorar_prof == 0:
            self._partes.append(data)

    def texto(self) -> str:
        bruto = html.unescape("".join(self._partes))
        lineas = [re.sub(r"[ \t]+", " ", ln).strip() for ln in bruto.splitlines()]
        limpio = "\n".join(lineas)
        return re.sub(r"\n{3,}", "\n\n", limpio).strip()


def html_a_texto_limpio(contenido_html: str) -> str:
    """Convierte HTML (enunciados o adjuntos .html) a texto plano sin CSS ni JS."""
    if not contenido_html:
        return ""
    parser = _HtmlEnunciadoATexto()
    parser.feed(contenido_html)
    parser.close()
    return parser.texto()


def extraer_texto_enunciado(ruta: Path) -> str:
    """Extrae texto limpio de un enunciado en .md, .txt, .pdf, .docx, .odt o .html."""
    ext = ruta.suffix.lower()
    if ext == ".pdf":
        cont = extraer_contenido_pdf(ruta_pdf=ruta, extraer_imagenes=False)
        return cont.texto.strip()
    if ext == ".docx":
        texto, _ = _extraer_docx(ruta.read_bytes(), ruta.name, extraer_imagenes=False)
        return texto.strip()
    if ext == ".odt":
        texto, _ = _extraer_odt(ruta.read_bytes(), ruta.name, extraer_imagenes=False)
        return texto.strip()
    if ext in (".html", ".htm"):
        return html_a_texto_limpio(ruta.read_text(encoding="utf-8", errors="replace"))
    return ruta.read_text(encoding="utf-8", errors="replace").strip()
