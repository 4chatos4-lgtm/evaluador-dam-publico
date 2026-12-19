"""Extractor ligero de texto e imágenes de archivos PDF en Python puro.

Funciona sin dependencias externas (solo biblioteca estándar de Python) para que
el evaluador pueda leer entregas de alumnos en PDF tanto con texto como con
capturas de pantalla embebidas (FlateDecode, ASCII85Decode, DCTDecode/JPEG).

Si 'pdftotext' o 'pypdf' están instalados en el sistema, se utilizan como primera
opción para la extracción de texto y se usa el parser integrado como respaldo.
"""

from __future__ import annotations

import base64
import binascii
import re
import shutil
import struct
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

MAX_STREAM_BYTES = 50 * 1024 * 1024
MAX_IMG_PIXELS = 25_000_000


@dataclass
class ImagenExtraida:
    """Imagen extraída de un PDF o archivo de entrega."""

    nombre: str
    mime: str  # "image/png" o "image/jpeg"
    datos: bytes
    ancho: int = 0
    alto: int = 0

    def a_base64(self) -> str:
        return base64.b64encode(self.datos).decode("ascii")


@dataclass
class ContenidoPDF:
    """Resultado de la extracción de texto, imágenes y metadatos de un documento PDF."""

    texto: str = ""
    imagenes: list[ImagenExtraida] = field(default_factory=list)
    num_paginas: int = 0
    num_imagenes_brutas: int = 0
    avisos: list[str] = field(default_factory=list)
    motor_extraccion: str = "puro"


def pymupdf_disponible() -> bool:
    """Indica si PyMuPDF (fitz) está instalado y utilizable en este entorno."""
    try:
        import fitz  # type: ignore  # noqa: F401

        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Utilidades de codificación PNG en Python puro (sin Pillow)
# ---------------------------------------------------------------------------


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = binascii.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _rgb_o_gris_a_png(pixels: bytes, width: int, height: int, channels: int) -> bytes:
    """Codifica un buffer crudo RGB (3 canales) o Gray (1 canal) de 8 bits a PNG."""
    if channels not in (1, 3):
        raise ValueError(f"Canales no soportados para PNG: {channels}")
    color_type = 2 if channels == 3 else 0
    row_bytes = width * channels
    expected = row_bytes * height
    if len(pixels) < expected:
        pixels = pixels + bytes(expected - len(pixels))

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # Filter type 0 (None)
        start = y * row_bytes
        raw_rows.extend(pixels[start : start + row_bytes])

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _redimensionar_rgb(
    pixels: bytes, width: int, height: int, max_width: int
) -> tuple[bytes, int, int]:
    """Reduce proporcionalmente una imagen RGB si supera max_width (vecino cercano rápido)."""
    if width <= max_width or width <= 0 or height <= 0:
        return pixels, width, height

    new_w = max_width
    new_h = max(1, int(round(height * (new_w / width))))
    out = bytearray(new_w * new_h * 3)
    x_map = [min(width - 1, (x * width) // new_w) * 3 for x in range(new_w)]

    dst_idx = 0
    for ny in range(new_h):
        sy = min(height - 1, (ny * height) // new_h)
        row_off = sy * width * 3
        for sx3 in x_map:
            pos = row_off + sx3
            out[dst_idx] = pixels[pos]
            out[dst_idx + 1] = pixels[pos + 1]
            out[dst_idx + 2] = pixels[pos + 2]
            dst_idx += 3

    return bytes(out), new_w, new_h


def _convertir_a_rgb(pixels: bytes, width: int, height: int, channels: int) -> bytes:
    """Normaliza Grayscale (1 canal) a RGB (3 canales)."""
    if channels == 3:
        expected = width * height * 3
        return pixels[:expected].ljust(expected, b"\xff")
    expected_g = width * height
    g = pixels[:expected_g].ljust(expected_g, b"\xff")
    out = bytearray(expected_g * 3)
    out[0::3] = g
    out[1::3] = g
    out[2::3] = g
    return bytes(out)


def _agrupar_rgb_en_hojas_png(
    imagenes_rgb: list[tuple[bytes, int, int]],
    nombre_base: str,
    max_ancho: int = 1280,
    max_alto_hoja: int = 1800,
    max_hojas: int = 10,
) -> list[ImagenExtraida]:
    """Apila varias capturas RGB verticalmente en hojas PNG legibles para modelos de visión.

    Esto permite que una entrega con 30-50 capturas pequeñas de terminal quepa
    íntegramente en 3-8 imágenes nítidas sin perder evidencias por límite de imágenes.
    """
    if not imagenes_rgb:
        return []

    # Redimensionar cada captura individual si es demasiado ancha
    normalizadas: list[tuple[bytes, int, int]] = []
    for pix, w, h in imagenes_rgb:
        pix_r, wr, hr = _redimensionar_rgb(pix, w, h, max_ancho)
        normalizadas.append((pix_r, wr, hr))

    # Agrupar en lotes cuya altura acumulada no supere max_alto_hoja
    separador_h = 14
    lotes: list[list[tuple[bytes, int, int]]] = []
    lote_actual: list[tuple[bytes, int, int]] = []
    alto_actual = 0

    for item in normalizadas:
        _, _, h = item
        extra = h + (separador_h if lote_actual else 0)
        if lote_actual and alto_actual + extra > max_alto_hoja:
            lotes.append(lote_actual)
            lote_actual = [item]
            alto_actual = h
        else:
            lote_actual.append(item)
            alto_actual += extra
    if lote_actual:
        lotes.append(lote_actual)

    # Si hay más lotes que max_hojas, muestrear equitativamente de principio a fin
    if len(lotes) > max_hojas:
        if max_hojas <= 1:
            lotes = [lotes[0]]
        else:
            indices = sorted(
                {int(round(i * (len(lotes) - 1) / (max_hojas - 1))) for i in range(max_hojas)}
            )
            lotes = [lotes[i] for i in indices]

    hojas: list[ImagenExtraida] = []
    for idx, lote in enumerate(lotes, start=1):
        canvas_w = max(w for _, w, _ in lote)
        canvas_h = sum(h for _, _, h in lote) + separador_h * (len(lote) - 1)
        # Fondo blanco con barra separadora gris azulado oscuro
        canvas = bytearray(b"\xff" * (canvas_w * canvas_h * 3))
        linea_sep = bytes([210, 218, 226] * canvas_w)
        linea_oscura = bytes([90, 108, 128] * canvas_w)

        y_cursor = 0
        for pos_img, (pix, w, h) in enumerate(lote):
            src_stride = w * 3
            dst_stride = canvas_w * 3
            for row in range(h):
                s0 = row * src_stride
                d0 = (y_cursor + row) * dst_stride
                canvas[d0 : d0 + src_stride] = pix[s0 : s0 + src_stride]
            y_cursor += h

            if pos_img < len(lote) - 1:
                for sy in range(separador_h):
                    d0 = (y_cursor + sy) * dst_stride
                    barra = linea_oscura if sy in (6, 7) else linea_sep
                    canvas[d0 : d0 + dst_stride] = barra
                y_cursor += separador_h

        png_bytes = _rgb_o_gris_a_png(bytes(canvas), canvas_w, canvas_h, 3)
        hojas.append(
            ImagenExtraida(
                nombre=f"{nombre_base}#hoja_{idx:02d}.png",
                mime="image/png",
                datos=png_bytes,
                ancho=canvas_w,
                alto=canvas_h,
            )
        )

    return hojas


# ---------------------------------------------------------------------------
# Parser ligero de objetos y streams PDF
# ---------------------------------------------------------------------------


_RE_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", re.DOTALL)
_RE_INT_FIELD = lambda name: re.compile(rb"/" + name + rb"\s+(\d+)\b")


def _extraer_diccionario_y_stream(body: bytes) -> tuple[bytes, bytes] | None:
    """Extrae (diccionario, bytes_stream) soportando diccionarios PDF anidados (<< ... >>)."""
    m_st = re.search(rb"\bstream\r?\n", body)
    if not m_st:
        return None
    end_pos = body.find(b"endstream", m_st.end())
    if end_pos == -1:
        return None

    raw = body[m_st.end() : end_pos]
    if raw.endswith(b"\r\n"):
        raw = raw[:-2]
    elif raw.endswith((b"\n", b"\r")):
        raw = raw[:-1]

    # Buscar el cierre '>>' del diccionario justo antes de 'stream' y balancear hacia atrás
    pos = m_st.start() - 1
    while pos >= 0 and body[pos] in b" \t\r\n\f\x00":
        pos -= 1
    if pos < 1 or body[pos - 1 : pos + 1] != b">>":
        return None

    cierre = pos + 1
    depth = 1
    i = pos - 2
    inicio = -1
    while i >= 0:
        par = body[i : i + 2]
        if par == b">>":
            depth += 1
            i -= 2
            continue
        if par == b"<<":
            depth -= 1
            if depth == 0:
                inicio = i
                break
            i -= 2
            continue
        i -= 1

    if inicio == -1:
        return None
    return body[inicio:cierre], raw


def _descomprimir_flate_acotado(data: bytes, max_bytes: int = MAX_STREAM_BYTES) -> bytes:
    """Descomprime un stream zlib acotando el tamaño máximo en memoria.

    NOTA: nunca pasar (max_bytes - len(out)) a d.flush(length), porque en CPython
    el argumento de flush() es el tamaño inicial del buffer a reservar (malloc),
    lo que dispararía reservas de ~50 MB por cada stream pequeño y MemoryError en Windows.
    """
    def _run(wbits: int) -> bytes:
        d = zlib.decompressobj(wbits)
        out = d.decompress(data, max_bytes)
        if d.unconsumed_tail:
            raise ValueError("Stream PDF FlateDecode excede el tamaño máximo permitido.")
        cola = d.flush()
        if cola:
            out += cola
        if len(out) > max_bytes:
            raise ValueError("Stream PDF FlateDecode excede el tamaño máximo permitido.")
        return out

    try:
        return _run(zlib.MAX_WBITS)
    except zlib.error:
        try:
            return _run(-zlib.MAX_WBITS)
        except zlib.error:
            d = zlib.decompressobj()
            out = d.decompress(data, max_bytes)
            if d.unconsumed_tail:
                raise ValueError("Stream PDF FlateDecode excede el tamaño máximo permitido.")
            cola = d.flush()
            if cola:
                out += cola
            if len(out) > max_bytes:
                raise ValueError("Stream PDF FlateDecode excede el tamaño máximo permitido.")
            return out


def _parsear_filtros(diccionario: bytes) -> list[str]:
    m_arr = re.search(rb"/Filter\s*\[(.*?)\]", diccionario, re.DOTALL)
    if m_arr:
        return [f.decode("ascii", "ignore") for f in re.findall(rb"/([A-Za-z0-9]+)", m_arr.group(1))]
    m_single = re.search(rb"/Filter\s*/([A-Za-z0-9]+)", diccionario)
    if m_single:
        return [m_single.group(1).decode("ascii", "ignore")]
    return []


def _deshacer_predictor_png(
    data: bytes, columns: int, colors: int = 1, bpc: int = 8
) -> bytes:
    """Deshace los filtros PNG (Predictor 10..15) en streams FlateDecode de PDF."""
    bpp = max(1, (colors * bpc + 7) // 8)
    row_bytes = (columns * colors * bpc + 7) // 8
    stride = row_bytes + 1
    if stride <= 1 or len(data) < stride:
        return data

    out = bytearray()
    prev = bytearray(row_bytes)
    for offset in range(0, len(data) - row_bytes, stride):
        ftype = data[offset]
        row = bytearray(data[offset + 1 : offset + 1 + row_bytes])
        if len(row) < row_bytes:
            break
        if ftype == 1:  # Sub
            for i in range(bpp, row_bytes):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(row_bytes):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(row_bytes):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                row[i] = (row[i] + ((left + up) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(row_bytes):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out.extend(row)
        prev = row
    return bytes(out)


def _decodificar_stream(diccionario: bytes, raw: bytes) -> tuple[bytes, bool]:
    """Aplica la cadena de filtros PDF. Devuelve (bytes_decodificados, es_jpeg)."""
    filtros = _parsear_filtros(diccionario)
    data = raw
    for flt in filtros:
        if flt in ("ASCII85Decode", "A85"):
            limpio = re.sub(rb"\s+", b"", data)
            try:
                if limpio.endswith(b"~>"):
                    data = base64.a85decode(limpio, adobe=True)
                else:
                    data = base64.a85decode(limpio, adobe=False)
            except Exception:
                # Reintento truncando hasta '~>'
                idx = limpio.find(b"~>")
                if idx != -1:
                    data = base64.a85decode(limpio[: idx + 2], adobe=True)
                else:
                    raise
        elif flt in ("ASCIIHexDecode", "AHx"):
            limpio = re.sub(rb"[^0-9A-Fa-f]", b"", data)
            if len(limpio) % 2 == 1:
                limpio += b"0"
            data = bytes.fromhex(limpio.decode("ascii"))
        elif flt in ("FlateDecode", "Fl"):
            data = _descomprimir_flate_acotado(data, MAX_STREAM_BYTES)
            m_pred = re.search(rb"/Predictor\s+(\d+)", diccionario)
            if m_pred:
                pred = int(m_pred.group(1))
                if pred >= 10:
                    m_col = re.search(rb"/Columns\s+(\d+)", diccionario)
                    m_clr = re.search(rb"/Colors\s+(\d+)", diccionario)
                    m_bpc = re.search(rb"/BitsPerComponent\s+(\d+)", diccionario)
                    cols = int(m_col.group(1)) if m_col else 1
                    clrs = int(m_clr.group(1)) if m_clr else 1
                    bpc = int(m_bpc.group(1)) if m_bpc else 8
                    data = _deshacer_predictor_png(data, cols, clrs, bpc)
        elif flt in ("DCTDecode", "DCT"):
            return data, True
        else:
            raise ValueError(f"Filtro PDF no soportado: {flt}")
    return data, False


def _extraer_objetos_pdf(pdf_bytes: bytes) -> dict[int, bytes]:
    """Devuelve un mapa obj_num -> cuerpo de objeto, expandiendo también /ObjStm."""
    objetos: dict[int, bytes] = {}
    for m in _RE_OBJ.finditer(pdf_bytes):
        num = int(m.group(1))
        objetos[num] = m.group(3).strip()

    # Expandir Object Streams (/Type /ObjStm) para no perder diccionarios de fuentes/páginas
    for body in list(objetos.values()):
        if b"/ObjStm" not in body:
            continue
        sm = _extraer_diccionario_y_stream(body)
        if not sm:
            continue
        dic, raw = sm
        m_n = re.search(rb"/N\s+(\d+)", dic)
        m_first = re.search(rb"/First\s+(\d+)", dic)
        if not m_n or not m_first:
            continue
        try:
            dec, _ = _decodificar_stream(dic, raw)
            n = int(m_n.group(1))
            first = int(m_first.group(1))
            header = dec[:first].decode("latin-1", errors="ignore").split()
            pares = [(int(header[2 * i]), int(header[2 * i + 1])) for i in range(n)]
            for i, (obj_id, rel_off) in enumerate(pares):
                start = first + rel_off
                end = first + pares[i + 1][1] if i + 1 < len(pares) else len(dec)
                objetos.setdefault(obj_id, dec[start:end].strip())
        except Exception:
            continue

    return objetos


# ---------------------------------------------------------------------------
# Extracción de texto (CMaps ToUnicode + operadores BT/ET)
# ---------------------------------------------------------------------------


def _hex_a_unicode(hex_bytes: bytes) -> str:
    raw = bytes.fromhex(hex_bytes.decode("ascii"))
    if len(raw) >= 2 and len(raw) % 2 == 0:
        return raw.decode("utf-16-be", errors="replace")
    return raw.decode("cp1252", errors="replace")


def _parsear_cmap_tounicode(cmap_bytes: bytes) -> tuple[dict[int, str], int]:
    """Parsea tablas beginbfchar y beginbfrange de un stream ToUnicode.

    Devuelve (mapa_codigo_a_unicode, bytes_por_codigo) donde bytes_por_codigo es 1 o 2.
    """
    mapa: dict[int, str] = {}
    max_hex_len = 2

    for bloque in re.findall(rb"beginbfchar(.*?)endbfchar", cmap_bytes, re.DOTALL):
        for src_h, dst_h in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", bloque):
            try:
                max_hex_len = max(max_hex_len, len(src_h))
                mapa[int(src_h, 16)] = _hex_a_unicode(dst_h)
            except Exception:
                continue

    for bloque in re.findall(rb"beginbfrange(.*?)endbfrange", cmap_bytes, re.DOTALL):
        # Forma 1: <start> <end> <dstStart>
        for s_h, e_h, d_h in re.findall(
            rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", bloque
        ):
            try:
                max_hex_len = max(max_hex_len, len(s_h), len(e_h))
                s_i, e_i = int(s_h, 16), int(e_h, 16)
                dst_base = int(d_h, 16)
                nbytes = max(2, len(d_h) // 2)
                for offset in range(min(e_i - s_i + 1, 2048)):
                    val = (dst_base + offset).to_bytes(nbytes, "big", signed=False)
                    mapa[s_i + offset] = val.decode("utf-16-be", errors="replace")
            except Exception:
                continue

        # Forma 2: <start> <end> [ <dst1> <dst2> ... ]
        for s_h, e_h, arr in re.findall(
            rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]", bloque, re.DOTALL
        ):
            try:
                max_hex_len = max(max_hex_len, len(s_h), len(e_h))
                s_i = int(s_h, 16)
                destinos = re.findall(rb"<([0-9A-Fa-f]+)>", arr)
                for offset, d_h in enumerate(destinos):
                    mapa[s_i + offset] = _hex_a_unicode(d_h)
            except Exception:
                continue

    bytes_por_codigo = 2 if max_hex_len >= 4 else 1
    return mapa, bytes_por_codigo


def _extraer_subdiccionario(
    body: bytes,
    clave: bytes,
    objetos: dict[int, bytes],
) -> bytes | None:
    """Extrae el valor diccionario (inline <<...>> o referencia N 0 R) de una clave PDF."""
    patron = re.escape(clave) + rb"(?:\s+(\d+)\s+\d+\s+R|\s*(<<))"
    m = re.search(patron, body)
    if not m:
        return None
    if m.group(1) is not None:
        return objetos.get(int(m.group(1)))

    inicio = m.start(2)
    n = len(body)
    depth = 0
    i = inicio
    while i < n - 1:
        par = body[i : i + 2]
        if par == b"<<":
            depth += 1
            i += 2
            continue
        if par == b">>":
            depth -= 1
            i += 2
            if depth == 0:
                return body[inicio:i]
            continue
        i += 1
    return None


def _mapear_font_objs_a_cmap(
    objetos: dict[int, bytes],
) -> tuple[dict[int, tuple[dict[int, str], int]], tuple[dict[int, str], int] | None]:
    """Construye el mapa obj_id_fuente -> (cmap, bpc) y un CMap combinado de respaldo."""
    font_obj_to_cmap: dict[int, tuple[dict[int, str], int]] = {}
    cmap_combinado: dict[int, str] = {}
    combinado_bpc = 1

    for obj_id, body in objetos.items():
        m_tu = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", body)
        if not m_tu:
            continue
        tu_id = int(m_tu.group(1))
        tu_body = objetos.get(tu_id)
        if not tu_body:
            continue
        sm = _extraer_diccionario_y_stream(tu_body)
        if not sm:
            continue
        try:
            dec, _ = _decodificar_stream(sm[0], sm[1])
            cmap, bpc = _parsear_cmap_tounicode(dec)
            if cmap:
                font_obj_to_cmap[obj_id] = (cmap, bpc)
                cmap_combinado.update(cmap)
                combinado_bpc = max(combinado_bpc, bpc)
        except Exception:
            continue

    defecto = (cmap_combinado, combinado_bpc) if cmap_combinado else None
    return font_obj_to_cmap, defecto


def _construir_mapas_fuentes(
    objetos: dict[int, bytes],
) -> tuple[dict[bytes, tuple[dict[int, str], int]], tuple[dict[int, str], int] | None]:
    """Asocia nombres de fuente (/F1, /TT0...) con sus CMaps ToUnicode (mapa global de respaldo)."""
    font_obj_to_cmap, defecto = _mapear_font_objs_a_cmap(objetos)

    # Mapear /NombreFuente -> (cmap, bpc) recorriendo TODOS los objetos
    # (incluyendo diccionarios /Font indirectos como '414 0 obj <</F1 408 0 R>>')
    nombre_a_cmap: dict[bytes, tuple[dict[int, str], int]] = {}
    if font_obj_to_cmap:
        for body in objetos.values():
            if b" R" not in body:
                continue
            for fname, ref_id in re.findall(rb"(/[A-Za-z0-9_+.-]+)\s+(\d+)\s+\d+\s+R", body):
                oid = int(ref_id)
                if oid in font_obj_to_cmap:
                    nombre_a_cmap[fname] = font_obj_to_cmap[oid]

    return nombre_a_cmap, defecto


def _fuentes_de_pagina(
    page_id: int,
    objetos: dict[int, bytes],
    font_obj_to_cmap: dict[int, tuple[dict[int, str], int]],
) -> dict[bytes, tuple[dict[int, str], int] | None] | None:
    """Resuelve /Resources -> /Font propio de una página (con herencia por /Parent).

    Mapea cada /NombreFuente declarado en la página a su CMap específico (o None si esa
    fuente no usa /ToUnicode, evitando contaminarla con el CMap de otra página).
    Devuelve None si la página no declara ningún diccionario /Font.
    """
    curr_id: int | None = page_id
    visitados: set[int] = set()
    for _ in range(16):
        if curr_id is None or curr_id in visitados:
            break
        visitados.add(curr_id)
        body = objetos.get(curr_id)
        if not body:
            break
        res_dict = _extraer_subdiccionario(body, b"/Resources", objetos)
        if res_dict:
            font_dict = _extraer_subdiccionario(res_dict, b"/Font", objetos)
            if font_dict:
                mapa: dict[bytes, tuple[dict[int, str], int] | None] = {}
                for fname, ref_id in re.findall(
                    rb"(/[A-Za-z0-9_+.-]+)\s+(\d+)\s+\d+\s+R", font_dict
                ):
                    mapa[fname] = font_obj_to_cmap.get(int(ref_id))
                if mapa:
                    return mapa
        m_par = re.search(rb"/Parent\s+(\d+)\s+\d+\s+R", body)
        curr_id = int(m_par.group(1)) if m_par else None
    return None


def _decodificar_literal_pdf(raw: bytes) -> bytes:
    """Desescapa una cadena literal PDF (...) incluyendo escapes octales."""
    out = bytearray()
    i = 0
    n = len(raw)
    escapes = {
        ord("n"): 10,
        ord("r"): 13,
        ord("t"): 9,
        ord("b"): 8,
        ord("f"): 12,
        ord("("): ord("("),
        ord(")"): ord(")"),
        ord("\\"): ord("\\"),
    }
    while i < n:
        ch = raw[i]
        if ch == ord("\\") and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
            elif nxt in (10, 13):
                # Continuación de línea
                i += 2
                if nxt == 13 and i < n and raw[i] == 10:
                    i += 1
            elif ord("0") <= nxt <= ord("7"):
                oct_digits = raw[i + 1 : i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                else:
                    i += 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    return bytes(out)


def _decodificar_texto_con_cmap(
    raw_bytes: bytes,
    cmap_info: tuple[dict[int, str], int] | None,
    es_hex: bool,
) -> str:
    if cmap_info is not None:
        cmap, bpc = cmap_info
        if bpc == 2 and len(raw_bytes) >= 2 and len(raw_bytes) % 2 == 0:
            chars: list[str] = []
            for i in range(0, len(raw_bytes), 2):
                code = (raw_bytes[i] << 8) | raw_bytes[i + 1]
                if code in cmap:
                    chars.append(cmap[code])
                elif 32 <= code <= 126:
                    chars.append(chr(code))
            return "".join(chars)

        chars = []
        aciertos = 0
        for b in raw_bytes:
            if b in cmap:
                chars.append(cmap[b])
                aciertos += 1
            elif 32 <= b <= 126:
                chars.append(chr(b))
        if aciertos > 0:
            return "".join(chars)

    if es_hex and len(raw_bytes) >= 2 and len(raw_bytes) % 2 == 0 and raw_bytes[0] == 0:
        return raw_bytes.decode("utf-16-be", errors="ignore")
    return raw_bytes.decode("cp1252", errors="ignore")


def _tokenizar_y_extraer_texto_stream(
    stream_bytes: bytes,
    nombre_a_cmap: dict[bytes, tuple[dict[int, str], int] | None],
    cmap_defecto: tuple[dict[int, str], int] | None,
) -> str:
    """Extrae texto de un content stream PDF respetando fuentes y saltos de línea."""
    if b"BT" not in stream_bytes or (b"Tj" not in stream_bytes and b"TJ" not in stream_bytes and b"'" not in stream_bytes):
        return ""

    piezas: list[str] = []
    fuente_actual: bytes | None = None
    tam_fuente = 12.0
    escala_tm = 1.0
    ultimo_y_emitido: float | None = None
    ultimo_x_inicio: float | None = None
    ultimo_x_fin: float | None = None
    len_ultimo_txt = 0
    pendiente_espacio = False
    pendiente_check_bloque = False

    def _emitir_texto(txt: str, cur_x: float, cur_y: float, eff_size: float, posicionado: bool) -> None:
        nonlocal ultimo_y_emitido, ultimo_x_inicio, ultimo_x_fin, len_ultimo_txt
        nonlocal pendiente_espacio, pendiente_check_bloque
        if not txt:
            return
        umbral_y = max(2.5, eff_size * 0.35)
        if ultimo_y_emitido is not None and abs(cur_y - ultimo_y_emitido) > umbral_y:
            if piezas and not piezas[-1].endswith("\n"):
                piezas.append("\n")
        elif pendiente_espacio:
            if piezas and not piezas[-1].endswith((" ", "\n")) and not txt.startswith((" ", "\n")):
                piezas.append(" ")
        elif pendiente_check_bloque and piezas and not piezas[-1].endswith((" ", "\n")) and not txt.startswith((" ", "\n")):
            # Al cambiar de bloque BT...ET en la misma línea, distinguir glifos contiguos
            # (p. ej. Canva/Figma emitiendo 1 letra por BT con Tm) de separación real de palabras.
            necesita_espacio = True
            if posicionado and ultimo_x_inicio is not None and ultimo_x_fin is not None and eff_size > 0.5:
                if len_ultimo_txt == 1:
                    necesita_espacio = (cur_x - ultimo_x_inicio) > (eff_size * 1.02) or (
                        cur_x < ultimo_x_inicio - eff_size * 0.5
                    )
                else:
                    necesita_espacio = (cur_x - ultimo_x_fin) > (eff_size * 0.25) or (
                        cur_x < ultimo_x_inicio - eff_size * 0.5
                    )
            if necesita_espacio:
                piezas.append(" ")

        piezas.append(txt)
        ultimo_y_emitido = cur_y
        if posicionado:
            ultimo_x_inicio = cur_x
            ultimo_x_fin = cur_x + len(txt) * max(1.0, eff_size) * 0.48
            len_ultimo_txt = len(txt)
        else:
            ultimo_x_inicio = None
            ultimo_x_fin = None
            len_ultimo_txt = 0
        pendiente_espacio = False
        pendiente_check_bloque = False

    # Analizar bloques BT ... ET
    for bloque in re.findall(rb"\bBT\b(.*?)\bET\b", stream_bytes, re.DOTALL):
        i = 0
        n = len(bloque)
        operandos: list[tuple[str, object]] = []
        en_array = False
        array_actual: list[tuple[str, object]] = []
        tx, ty = 0.0, 0.0
        escala_tm = 1.0
        posicionado_bloque = False
        emiti_algo_en_bloque = False

        while i < n:
            ch = bloque[i]
            # Saltar espacios
            if ch in b" \t\r\n\f\x00":
                i += 1
                continue
            # Comentario PDF
            if ch == ord("%"):
                nl = bloque.find(b"\n", i)
                i = n if nl == -1 else nl + 1
                continue
            # Cadena literal (...)
            if ch == ord("("):
                j = i + 1
                depth = 1
                while j < n and depth > 0:
                    c = bloque[j]
                    if c == ord("\\"):
                        j += 2
                        continue
                    if c == ord("("):
                        depth += 1
                    elif c == ord(")"):
                        depth -= 1
                    j += 1
                lit = _decodificar_literal_pdf(bloque[i + 1 : j - 1])
                tok = ("lit", lit)
                (array_actual if en_array else operandos).append(tok)
                i = j
                continue
            # Cadena hex <...> (no diccionario <<)
            if ch == ord("<") and (i + 1 < n and bloque[i + 1] != ord("<")):
                end = bloque.find(b">", i + 1)
                if end == -1:
                    break
                hex_clean = re.sub(rb"[^0-9A-Fa-f]", b"", bloque[i + 1 : end])
                if len(hex_clean) % 2 == 1:
                    hex_clean += b"0"
                raw_h = bytes.fromhex(hex_clean.decode("ascii")) if hex_clean else b""
                tok = ("hex", raw_h)
                (array_actual if en_array else operandos).append(tok)
                i = end + 1
                continue
            # Inicio/fin array [...]
            if ch == ord("["):
                en_array = True
                array_actual = []
                i += 1
                continue
            if ch == ord("]"):
                en_array = False
                operandos.append(("arr", array_actual))
                array_actual = []
                i += 1
                continue
            # Nombre /Algo
            if ch == ord("/"):
                j = i + 1
                while j < n and bloque[j] not in b" \t\r\n\f()<>[]{}/%":
                    j += 1
                tok = ("name", bloque[i:j])
                (array_actual if en_array else operandos).append(tok)
                i = j
                continue

            # Número u operador
            j = i
            while j < n and bloque[j] not in b" \t\r\n\f()<>[]{}/%":
                j += 1
            word = bloque[i:j]
            i = j

            if not word:
                i += 1
                continue

            if re.fullmatch(rb"[+-]?(?:\d+\.?\d*|\.\d+)", word):
                tok = ("num", float(word))
                (array_actual if en_array else operandos).append(tok)
                continue

            # Es un operador PDF
            cmap = nombre_a_cmap.get(fuente_actual or b"") if fuente_actual else None
            if cmap is None and cmap_defecto is not None and fuente_actual is None:
                cmap = cmap_defecto
            eff_size = max(1.0, tam_fuente * escala_tm)

            if word == b"Tf":
                for kind, val in reversed(operandos):
                    if kind == "name":
                        fuente_actual = val  # type: ignore[assignment]
                        break
                nums = [float(v) for k, v in operandos if k == "num"]
                if nums and abs(nums[-1]) > 0.01:
                    tam_fuente = abs(nums[-1])
            elif word in (b"Tj", b"'", b'"'):
                if word in (b"'", b'"'):
                    piezas.append("\n")
                    ultimo_y_emitido = None
                for kind, val in reversed(operandos):
                    if kind in ("lit", "hex"):
                        txt = _decodificar_texto_con_cmap(
                            val,  # type: ignore[arg-type]
                            cmap,
                            es_hex=(kind == "hex"),
                        )
                        if txt:
                            _emitir_texto(txt, tx, ty, eff_size, posicionado_bloque)
                            emiti_algo_en_bloque = True
                        break
            elif word == b"TJ":
                for kind, val in reversed(operandos):
                    if kind == "arr":
                        for akind, aval in val:  # type: ignore[misc]
                            if akind in ("lit", "hex"):
                                txt = _decodificar_texto_con_cmap(
                                    aval,
                                    cmap,
                                    es_hex=(akind == "hex"),
                                )
                                if txt:
                                    _emitir_texto(txt, tx, ty, eff_size, posicionado_bloque)
                                    emiti_algo_en_bloque = True
                            elif akind == "num" and float(aval) < -220:
                                pendiente_espacio = True
                        break
            elif word in (b"Td", b"TD", b"T*", b"Tm"):
                if word == b"T*":
                    piezas.append("\n")
                    ultimo_y_emitido = None
                elif word in (b"Td", b"TD"):
                    nums = [float(v) for k, v in operandos if k == "num"]
                    if len(nums) >= 2:
                        dx, dy = nums[-2], nums[-1]
                        tx += dx * escala_tm
                        ty += dy * escala_tm
                        posicionado_bloque = True
                        if emiti_algo_en_bloque and abs(dy) < 2.0 and dx > tam_fuente * 1.15:
                            pendiente_espacio = True
                elif word == b"Tm":
                    nums = [float(v) for k, v in operandos if k == "num"]
                    if len(nums) >= 6:
                        a_m, b_m, c_m, d_m, tx, ty = nums[-6:]
                        escala_calc = max((a_m * a_m + b_m * b_m) ** 0.5, (c_m * c_m + d_m * d_m) ** 0.5)
                        escala_tm = escala_calc if escala_calc > 0.01 else 1.0
                        posicionado_bloque = True

            operandos.clear()

        if emiti_algo_en_bloque:
            pendiente_check_bloque = True

    texto = "".join(piezas)
    # Limpiar líneas excesivas y caracteres de control raros
    texto = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", texto)
    texto = re.sub(r"[ \t]{2,}", " ", texto)
    texto = re.sub(r"[ \t]+\n", "\n", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def _orden_paginas_pdf(objetos: dict[int, bytes]) -> list[int]:
    """Devuelve los obj_id de páginas (/Type /Page) en orden lógico de lectura."""
    paginas: list[int] = []
    vistas: set[int] = set()
    visitados_nodos: set[int] = set()

    def _visitar(node_id: int) -> None:
        if node_id in visitados_nodos:
            return
        visitados_nodos.add(node_id)
        body = objetos.get(node_id)
        if not body:
            return
        if re.search(rb"/Type\s*/Page\b(?!s)", body):
            if node_id not in vistas:
                vistas.add(node_id)
                paginas.append(node_id)
            return
        m_kids = re.search(rb"/Kids\s*\[(.*?)\]", body, re.DOTALL)
        if m_kids:
            for ref in re.findall(rb"(\d+)\s+\d+\s+R", m_kids.group(1)):
                _visitar(int(ref))

    # Intentar recorrer desde /Type /Catalog -> /Pages
    for body in objetos.values():
        if re.search(rb"/Type\s*/Catalog\b", body):
            m_pages = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", body)
            if m_pages:
                _visitar(int(m_pages.group(1)))
                break

    # Completar con cualquier /Type /Page no alcanzado (p. ej. PDFs mínimos sin Catalog)
    for obj_id in sorted(objetos.keys()):
        if obj_id in vistas:
            continue
        if re.search(rb"/Type\s*/Page\b(?!s)", objetos[obj_id]):
            vistas.add(obj_id)
            paginas.append(obj_id)

    return paginas


def _orden_streams_paginas(objetos: dict[int, bytes]) -> list[int]:
    """Devuelve los IDs de streams de contenido en orden de páginas."""
    orden: list[int] = []
    vistos: set[int] = set()

    for page_id in _orden_paginas_pdf(objetos):
        body = objetos[page_id]
        m_arr = re.search(rb"/Contents\s*\[(.*?)\]", body, re.DOTALL)
        if m_arr:
            for ref in re.findall(rb"(\d+)\s+\d+\s+R", m_arr.group(1)):
                cid = int(ref)
                if cid not in vistos:
                    vistos.add(cid)
                    orden.append(cid)
        else:
            m_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
            if m_one:
                cid = int(m_one.group(1))
                if cid not in vistos:
                    vistos.add(cid)
                    orden.append(cid)

    if orden:
        return orden

    # Respaldo: todos los objetos con stream que no sean imágenes ni fuentes
    for obj_id in sorted(objetos.keys()):
        body = objetos[obj_id]
        if b"stream" in body and b"/Subtype" not in body:
            orden.append(obj_id)
    return orden


def _streams_con_fuentes_por_pagina(
    objetos: dict[int, bytes],
    font_obj_to_cmap: dict[int, tuple[dict[int, str], int]],
    mapa_global: dict[bytes, tuple[dict[int, str], int]],
) -> list[tuple[int, dict[bytes, tuple[dict[int, str], int] | None]]]:
    """Devuelve pares (stream_id, mapa_fuentes_de_esa_pagina) sin colisiones entre páginas."""
    resultado: list[tuple[int, dict[bytes, tuple[dict[int, str], int] | None]]] = []
    vistos: set[int] = set()
    mapa_global_opt: dict[bytes, tuple[dict[int, str], int] | None] = dict(mapa_global)

    for page_id in _orden_paginas_pdf(objetos):
        body = objetos[page_id]
        fuentes_pag = _fuentes_de_pagina(page_id, objetos, font_obj_to_cmap)
        mapa_usar = fuentes_pag if fuentes_pag is not None else mapa_global_opt

        cids: list[int] = []
        m_arr = re.search(rb"/Contents\s*\[(.*?)\]", body, re.DOTALL)
        if m_arr:
            cids = [int(ref) for ref in re.findall(rb"(\d+)\s+\d+\s+R", m_arr.group(1))]
        else:
            m_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
            if m_one:
                cids = [int(m_one.group(1))]

        for cid in cids:
            if cid not in vistos:
                vistos.add(cid)
                resultado.append((cid, mapa_usar))

    if resultado:
        return resultado

    for cid in _orden_streams_paginas(objetos):
        resultado.append((cid, mapa_global_opt))
    return resultado


def _extraer_texto_pdf_externo(ruta_pdf: Path) -> str | None:
    """Usa pdftotext o pypdf si están instalados en el sistema."""
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            res = subprocess.run(
                [pdftotext, str(ruta_pdf), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception:
            pass

    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(ruta_pdf))
        texto = "\n".join((p.extract_text() or "") for p in reader.pages).strip()
        if texto:
            return texto
    except Exception:
        pass

    return None


# ---------------------------------------------------------------------------
# Extracción de imágenes embebidas de PDF
# ---------------------------------------------------------------------------


def _resolver_canales_colorspace(dic: bytes, objetos: dict[int, bytes]) -> tuple[int, bytes | None]:
    """Determina (num_canales, paleta_indexed_o_None) de un XObject Image."""
    if b"/DeviceRGB" in dic:
        return 3, None
    if b"/DeviceGray" in dic:
        return 1, None
    if b"/DeviceCMYK" in dic:
        return 4, None

    # /ColorSpace N 0 R
    m_cs_ref = re.search(rb"/ColorSpace\s+(\d+)\s+\d+\s+R", dic)
    cs_body = objetos.get(int(m_cs_ref.group(1)), b"") if m_cs_ref else dic

    if b"/ICCBased" in cs_body:
        m_icc = re.search(rb"/ICCBased\s+(\d+)\s+\d+\s+R", cs_body)
        if m_icc:
            icc_obj = objetos.get(int(m_icc.group(1)), b"")
            m_n = re.search(rb"/N\s+(\d+)", icc_obj)
            if m_n:
                return int(m_n.group(1)), None
        return 3, None

    if b"/Indexed" in cs_body:
        # [/Indexed /DeviceRGB hival <palette or ref>]
        m_ref = re.search(rb"/Indexed\s+/DeviceRGB\s+\d+\s+(\d+)\s+\d+\s+R", cs_body)
        if m_ref:
            pal_obj = objetos.get(int(m_ref.group(1)), b"")
            sm = _extraer_diccionario_y_stream(pal_obj)
            if sm:
                try:
                    pal, _ = _decodificar_stream(sm[0], sm[1])
                    return 1, pal
                except Exception:
                    pass
        m_hex = re.search(rb"/Indexed\s+/DeviceRGB\s+\d+\s*<([0-9A-Fa-f\s]+)>", cs_body)
        if m_hex:
            pal = bytes.fromhex(re.sub(rb"\s+", b"", m_hex.group(1)).decode("ascii"))
            return 1, pal

    return 3, None


def _cmyk_a_rgb(data: bytes, width: int, height: int) -> bytes:
    n = width * height
    out = bytearray(n * 3)
    for i in range(min(n, len(data) // 4)):
        c, m, y, k = data[4 * i], data[4 * i + 1], data[4 * i + 2], data[4 * i + 3]
        out[3 * i] = ((255 - c) * (255 - k)) // 255
        out[3 * i + 1] = ((255 - m) * (255 - k)) // 255
        out[3 * i + 2] = ((255 - y) * (255 - k)) // 255
    return bytes(out)


def _indexed_a_rgb(data: bytes, paleta: bytes, width: int, height: int) -> bytes:
    n = width * height
    max_idx = max(0, (len(paleta) // 3) - 1)
    out = bytearray(n * 3)
    for i in range(min(n, len(data))):
        idx = min(data[i], max_idx) * 3
        out[3 * i] = paleta[idx]
        out[3 * i + 1] = paleta[idx + 1]
        out[3 * i + 2] = paleta[idx + 2]
    return bytes(out)


def _rasterizar_pdf_fallback(
    ruta_pdf: Path | None,
    pdf_bytes: bytes,
    nombre_mostrar: str,
    max_hojas: int = 6,
) -> list[ImagenExtraida]:
    """Intenta rasterizar páginas de un PDF sin texto ni imágenes (p. ej. texto vectorizado).

    Prueba herramientas disponibles en el entorno: pdftoppm, mutool, PyMuPDF (fitz),
    pypdfium2 o Ghostscript. Devuelve lista vacía si no hay ninguna disponible.
    """
    import tempfile

    limite = max(1, min(max_hojas, 8))

    # 1) Librerías Python opcionales (sin subprocess)
    try:
        import fitz  # type: ignore

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        imgs: list[ImagenExtraida] = []
        try:
            for idx in range(min(len(doc), limite)):
                pix = doc[idx].get_pixmap(dpi=150)
                png = pix.tobytes("png")
                if png:
                    imgs.append(
                        ImagenExtraida(
                            nombre=f"{nombre_mostrar}#pag_{idx + 1:02d}.png",
                            mime="image/png",
                            datos=png,
                            ancho=pix.width,
                            alto=pix.height,
                        )
                    )
        finally:
            doc.close()
        if imgs:
            return imgs
    except Exception:
        pass

    try:
        import io
        import pypdfium2 as pdfium  # type: ignore

        doc = pdfium.PdfDocument(pdf_bytes)
        imgs = []
        try:
            for idx in range(min(len(doc), limite)):
                pil_img = doc[idx].render(scale=150 / 72).to_pil()
                buf = io.BytesIO()
                pil_img.save(buf, format="PNG")
                imgs.append(
                    ImagenExtraida(
                        nombre=f"{nombre_mostrar}#pag_{idx + 1:02d}.png",
                        mime="image/png",
                        datos=buf.getvalue(),
                        ancho=pil_img.width,
                        alto=pil_img.height,
                    )
                )
        finally:
            doc.close()
        if imgs:
            return imgs
    except Exception:
        pass

    # 2) Herramientas CLI (pdftoppm, mutool, Ghostscript)
    pdftoppm = shutil.which("pdftoppm")
    mutool = shutil.which("mutool")
    gs_exe = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if not any((pdftoppm, mutool, gs_exe)):
        return []

    with tempfile.TemporaryDirectory(prefix="eval_pdf_rast_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        pdf_src = ruta_pdf if (ruta_pdf is not None and ruta_pdf.is_file()) else (tmp_path / "doc.pdf")
        if pdf_src != ruta_pdf:
            pdf_src.write_bytes(pdf_bytes)

        cmds: list[list[str]] = []
        if pdftoppm:
            cmds.append([pdftoppm, "-png", "-r", "150", "-f", "1", "-l", str(limite), str(pdf_src), str(tmp_path / "pag")])
        if mutool:
            cmds.append([mutool, "draw", "-F", "png", "-r", "150", "-o", str(tmp_path / "pag-%02d.png"), str(pdf_src), f"1-{limite}"])
        if gs_exe:
            cmds.append([
                gs_exe, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=png16m", "-r150",
                "-dFirstPage=1", f"-dLastPage={limite}",
                f"-sOutputFile={tmp_path / 'pag-%02d.png'}", str(pdf_src),
            ])

        for cmd in cmds:
            for old in tmp_path.glob("pag*.png"):
                old.unlink(missing_ok=True)
            try:
                res = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
                if res.returncode != 0:
                    continue
                generadas = sorted(tmp_path.glob("pag*.png"))[:limite]
                if generadas:
                    return [
                        ImagenExtraida(
                            nombre=f"{nombre_mostrar}#pag_{idx:02d}.png",
                            mime="image/png",
                            datos=p.read_bytes(),
                        )
                        for idx, p in enumerate(generadas, start=1)
                    ]
            except Exception:
                continue

    return []


def _muestrear_indices(indices: list[int], limite: int) -> list[int]:
    if limite <= 0 or not indices:
        return []
    if len(indices) <= limite:
        return list(indices)
    if limite == 1:
        return [indices[0]]
    step = (len(indices) - 1) / float(limite - 1)
    return sorted({indices[round(i * step)] for i in range(limite)})


def _extraer_con_pymupdf(
    pdf_bytes: bytes,
    nombre_mostrar: str,
    extraer_imagenes: bool = True,
    max_hojas_imagenes: int = 8,
    forzar_render_paginas: bool = False,
) -> ContenidoPDF | None:
    """Extrae texto limpio y renderiza páginas visuales con PyMuPDF (fitz) si está instalado.

    Estrategia mixta inteligente:
      - Siempre extrae texto ordenado de todas las páginas.
      - Renderiza a PNG nítido (~160 DPI, máx. 1400 px de ancho) únicamente las páginas
        que contienen imágenes, gráficos vectoriales relevantes o poco texto (escaneos /
        'Print to PDF'), o todas las páginas si `forzar_render_paginas=True`.
      - Abre siempre desde memoria (`stream=pdf_bytes`) para no dejar bloqueos en Windows.
    """
    try:
        import fitz  # type: ignore
    except Exception:
        return None

    resultado = ContenidoPDF(motor_extraccion="pymupdf")
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return None

    try:
        num_pags = len(doc)
        resultado.num_paginas = max(1, num_pags)
        bloques_texto: list[str] = []
        paginas_visuales: list[int] = []

        for idx in range(num_pags):
            page = doc[idx]
            try:
                txt = (page.get_text("text", sort=True) or "").strip()
            except Exception:
                txt = (page.get_text("text") or "").strip()
            if txt:
                bloques_texto.append(txt)

            if extraer_imagenes:
                if forzar_render_paginas:
                    paginas_visuales.append(idx)
                else:
                    tiene_imgs = False
                    try:
                        tiene_imgs = bool(page.get_images(full=False))
                    except Exception:
                        tiene_imgs = False
                    num_dibujos = 0
                    if not tiene_imgs:
                        try:
                            num_dibujos = len(page.get_drawings())
                        except Exception:
                            num_dibujos = 0
                    texto_compacto = re.sub(r"\s+", "", txt)
                    if tiene_imgs or num_dibujos >= 18 or len(texto_compacto) < 35:
                        paginas_visuales.append(idx)

        resultado.texto = "\n\n".join(bloques_texto).strip()

        if extraer_imagenes and paginas_visuales:
            seleccion = _muestrear_indices(paginas_visuales, max(1, max_hojas_imagenes))
            for idx in seleccion:
                page = doc[idx]
                ancho_pt = max(1.0, float(page.rect.width or 595.0))
                alto_pt = max(1.0, float(page.rect.height or 842.0))
                escala = min(165.0 / 72.0, 1400.0 / ancho_pt, 2000.0 / alto_pt)
                escala = max(0.75, escala)
                mat = fitz.Matrix(escala, escala)
                pix = page.get_pixmap(matrix=mat, alpha=False)
                png = pix.tobytes("png")
                if png:
                    resultado.imagenes.append(
                        ImagenExtraida(
                            nombre=f"{nombre_mostrar}#pag_{idx + 1:02d}.png",
                            mime="image/png",
                            datos=png,
                            ancho=pix.width,
                            alto=pix.height,
                        )
                    )
            resultado.num_imagenes_brutas = len(paginas_visuales)
    except Exception:
        return None
    finally:
        try:
            doc.close()
        except Exception:
            pass

    if not resultado.texto and not resultado.imagenes:
        return None
    return resultado


def extraer_contenido_pdf(
    ruta_pdf: Path | None = None,
    pdf_bytes: bytes | None = None,
    nombre_mostrar: str = "documento.pdf",
    extraer_imagenes: bool = True,
    max_hojas_imagenes: int = 8,
    forzar_render_paginas: bool = False,
) -> ContenidoPDF:
    """Extrae texto e imágenes (PyMuPDF mixto si está instalado; si no, parser Python puro)."""
    resultado = ContenidoPDF()

    if pdf_bytes is None:
        if ruta_pdf is None:
            raise ValueError("Debe proporcionarse ruta_pdf o pdf_bytes.")
        pdf_bytes = ruta_pdf.read_bytes()
        if nombre_mostrar == "documento.pdf":
            nombre_mostrar = ruta_pdf.name

    # 0) Ruta preferente: PyMuPDF (fitz) opcional con estrategia mixta inteligente
    res_fitz = _extraer_con_pymupdf(
        pdf_bytes=pdf_bytes,
        nombre_mostrar=nombre_mostrar,
        extraer_imagenes=extraer_imagenes,
        max_hojas_imagenes=max_hojas_imagenes,
        forzar_render_paginas=forzar_render_paginas,
    )
    if res_fitz is not None:
        return res_fitz

    objetos = _extraer_objetos_pdf(pdf_bytes)
    resultado.num_paginas = max(
        1, len(re.findall(rb"/Type\s*/Page\b(?!s)", pdf_bytes))
    )

    # 1) Extracción de texto (externo si existe, si no Python puro con mapas de fuentes por página)
    texto_ext = _extraer_texto_pdf_externo(ruta_pdf) if ruta_pdf is not None else None
    tiene_stream_vectorial = False
    if texto_ext:
        resultado.texto = texto_ext
    else:
        font_obj_to_cmap, cmap_defecto = _mapear_font_objs_a_cmap(objetos)
        mapa_global, _ = _construir_mapas_fuentes(objetos)
        bloques_texto: list[str] = []
        for cid, mapa_pag in _streams_con_fuentes_por_pagina(objetos, font_obj_to_cmap, mapa_global):
            body = objetos.get(cid)
            if not body:
                continue
            sm = _extraer_diccionario_y_stream(body)
            if not sm:
                continue
            try:
                dec, es_jpg = _decodificar_stream(sm[0], sm[1])
                if es_jpg:
                    continue
                if len(dec) > 2048 and (b" m\n" in dec or b" c\n" in dec or b" re\n" in dec or b" f\n" in dec or b" l\n" in dec):
                    tiene_stream_vectorial = True
                t = _tokenizar_y_extraer_texto_stream(dec, mapa_pag, cmap_defecto)
                if t:
                    bloques_texto.append(t)
            except Exception:
                continue
        resultado.texto = "\n\n".join(bloques_texto).strip()

    if not extraer_imagenes:
        return resultado

    # 2) Extracción de imágenes (excluyendo máscaras alfa /SMask e iconos diminutos)
    smask_ids: set[int] = set()
    for body in objetos.values():
        for sm_id in re.findall(rb"/SMask\s+(\d+)\s+\d+\s+R", body):
            smask_ids.add(int(sm_id))

    imagenes_rgb: list[tuple[bytes, int, int]] = []
    imagenes_jpeg: list[ImagenExtraida] = []

    for obj_id in sorted(objetos.keys()):
        if obj_id in smask_ids:
            continue
        body = objetos[obj_id]
        if not re.search(rb"/Subtype\s*/Image\b", body):
            continue
        if re.search(rb"/ImageMask\s+true\b", body):
            continue

        sm = _extraer_diccionario_y_stream(body)
        if not sm:
            continue
        dic, raw = sm

        m_w = re.search(rb"/Width\s+(\d+)", dic)
        m_h = re.search(rb"/Height\s+(\d+)", dic)
        if not m_w or not m_h:
            continue
        w, h = int(m_w.group(1)), int(m_h.group(1))
        if w <= 0 or h <= 0 or w > 16000 or h > 16000 or (w * h) > MAX_IMG_PIXELS:
            continue

        # Ignorar iconos diminutos o líneas decorativas (p. ej. 80x76 o 1x50),
        # pero conservar tiras finas de un único comando de terminal (p. ej. 200x23)
        if (w < 90 and h < 90) or w < 80 or h < 14 or (w * h) < 2500:
            continue

        m_bpc = re.search(rb"/BitsPerComponent\s+(\d+)", dic)
        bpc = int(m_bpc.group(1)) if m_bpc else 8

        try:
            dec, es_jpeg = _decodificar_stream(dic, raw)
        except Exception:
            continue

        # Descartar sombras/fondos decorativos JPEG enormes y casi vacíos (p. ej. 2227x2508 en 47 KB)
        if es_jpeg and (w * h) > 2_500_000 and (len(dec) / max(1, w * h)) < 0.02:
            continue

        resultado.num_imagenes_brutas += 1

        if es_jpeg:
            # Limpiar posible relleno antes del marcador SOI FF D8
            soi = dec.find(b"\xff\xd8")
            if soi > 0:
                dec = dec[soi:]
            imagenes_jpeg.append(
                ImagenExtraida(
                    nombre=f"{nombre_mostrar}#img_{obj_id}.jpg",
                    mime="image/jpeg",
                    datos=dec,
                    ancho=w,
                    alto=h,
                )
            )
            continue

        if bpc != 8:
            continue

        canales, paleta = _resolver_canales_colorspace(dic, objetos)
        if paleta is not None:
            rgb = _indexed_a_rgb(dec, paleta, w, h)
        elif canales == 4:
            rgb = _cmyk_a_rgb(dec, w, h)
        elif canales in (1, 3):
            rgb = _convertir_a_rgb(dec, w, h, canales)
        else:
            continue

        # Redimensionar inmediatamente antes de acumular para reducir el pico de RAM en PDFs con muchas capturas
        rgb_r, wr, hr = _redimensionar_rgb(rgb, w, h, 1280)
        del dec, rgb
        imagenes_rgb.append((rgb_r, wr, hr))

    # Combinar capturas RGB en hojas verticales nítidas + JPEGs individuales
    max_hojas_rgb = max(1, max_hojas_imagenes - min(len(imagenes_jpeg), 2))
    hojas_png = _agrupar_rgb_en_hojas_png(
        imagenes_rgb,
        nombre_base=nombre_mostrar,
        max_hojas=max_hojas_rgb,
    )
    resultado.imagenes.extend(hojas_png)
    restante_jpg = max(0, max_hojas_imagenes - len(resultado.imagenes))
    resultado.imagenes.extend(imagenes_jpeg[:restante_jpg])

    # 3) Respaldo para PDFs vectorizados (p. ej. "Microsoft: Print To PDF" con texto como curvas)
    if not resultado.texto and not resultado.imagenes:
        imgs_rast = _rasterizar_pdf_fallback(
            ruta_pdf=ruta_pdf,
            pdf_bytes=pdf_bytes,
            nombre_mostrar=nombre_mostrar,
            max_hojas=max_hojas_imagenes,
        )
        if imgs_rast:
            resultado.imagenes.extend(imgs_rast)
            resultado.num_imagenes_brutas = len(imgs_rast)
        elif tiene_stream_vectorial:
            resultado.avisos.append(
                f"El PDF '{nombre_mostrar}' contiene contenido vectorial sin texto seleccionable ni imágenes raster "
                "(p. ej. generado con 'Print to PDF' trazando fuentes como curvas); instala pdftoppm, PyMuPDF o "
                "pypdfium2 para rasterizar sus páginas o revísalo manualmente para evitar un falso cero."
            )

    return resultado
