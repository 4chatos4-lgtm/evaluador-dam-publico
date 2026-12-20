"""Lector de entregas de alumnos de 1º de DAM.

Explora una carpeta raíz donde cada subcarpeta corresponde a un alumno (incluidos
formatos exportados de Moodle como 'Nombre Apellido_12345_assignsubmission_file')
y extrae el contenido textual y visual (capturas de pantalla) de:
  - Código fuente y texto plano (.java, .sql, .py, .sh, .txt, .md, etc.)
  - Documentos .pdf (texto + capturas embebidas agrupadas en hojas PNG)
  - Documentos .docx y .odt (texto + imágenes incrustadas si no hay PDF homónimo)
  - Imágenes directas (.png, .jpg, .jpeg, .webp)
  - Archivos comprimidos .zip y .rar/.7z (si hay extractor en el sistema)
"""

from __future__ import annotations

import io
import os
import re
import shutil
import stat
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from pdf_extractor import ContenidoPDF, ImagenExtraida, extraer_contenido_pdf

MAX_BYTES_ARCHIVO = 40 * 1024 * 1024
MAX_BYTES_TOTAL_ZIP = 200 * 1024 * 1024
MAX_ZIP_ENTRADAS = 2000
MAX_RATIO_COMPRESION = 100
UMBRAL_MIN_RATIO_BYTES = 10 * 1024 * 1024

# Extensiones de texto y código habituales en 1º de DAM
TEXT_EXTENSIONS: set[str] = {
    ".java",
    ".sql",
    ".xml",
    ".xsd",
    ".dtd",
    ".xsl",
    ".xslt",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".ts",
    ".json",
    ".yaml",
    ".yml",
    ".py",
    ".c",
    ".cc",
    ".h",
    ".cpp",
    ".hpp",
    ".cs",
    ".kt",
    ".sh",
    ".bash",
    ".bat",
    ".ps1",
    ".txt",
    ".md",
    ".csv",
    ".properties",
    ".ini",
    ".cfg",
    ".conf",
    ".gradle",
    ".pom",
    ".puml",
    ".mermaid",
    ".fxml",
    ".xaml",
    ".ui",
    ".qml",
    ".dart",
    ".jsx",
    ".tsx",
    ".vue",
    ".scss",
    ".less",
}

IMAGE_EXTENSIONS: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

SPECIAL_FILENAMES: set[str] = {
    "makefile",
    "dockerfile",
    "readme",
    "license",
    "pom.xml",
}

IGNORED_DIRS: set[str] = {
    ".git",
    ".svn",
    ".idea",
    ".vscode",
    ".settings",
    ".metadata",
    "__pycache__",
    "node_modules",
    "target",
    "build",
    "bin",
    "out",
    "dist",
    "venv",
    ".venv",
    "__MACOSX",
}

IGNORED_FILES: set[str] = {
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
}


@dataclass
class ArchivoEntrega:
    """Archivo textual o fuente leído desde la carpeta o ZIP de un alumno."""

    ruta_relativa: str
    contenido: str
    truncado: bool = False


@dataclass
class EntregaAlumno:
    """Contenedor del contenido textual, imágenes extraídas y avisos de una entrega."""

    nombre_alumno: str
    carpeta: Path
    archivos: list[ArchivoEntrega] = field(default_factory=list)
    imagenes: list[ImagenExtraida] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    archivos_omitidos: list[str] = field(default_factory=list)
    pdf_fallidos: list[str] = field(default_factory=list)

    @property
    def tiene_contenido(self) -> bool:
        return bool(self.archivos or self.imagenes)

    def obtener_imagenes_limitadas(self, max_imagenes: int = 16) -> list[ImagenExtraida]:
        """Devuelve hasta max_imagenes imágenes, muestreando equitativamente si sobran."""
        if max_imagenes <= 0 or not self.imagenes:
            return []
        if len(self.imagenes) <= max_imagenes:
            return list(self.imagenes)
        if max_imagenes == 1:
            return [self.imagenes[0]]
        indices = sorted(
            {
                int(round(i * (len(self.imagenes) - 1) / (max_imagenes - 1)))
                for i in range(max_imagenes)
            }
        )
        return [self.imagenes[i] for i in indices]

    def formatear_para_prompt(self, max_chars_total: int = 45000) -> str:
        """Formatea todos los archivos textuales (y lista de imágenes) para el modelo."""
        partes: list[str] = []
        usados = 0

        for archivo in self.archivos:
            cabecera = f"\n--- ARCHIVO: {archivo.ruta_relativa} ---\n"
            cuerpo = archivo.contenido
            if archivo.truncado:
                cuerpo += "\n[... archivo truncado por longitud ...]"

            bloque = cabecera + cuerpo + "\n"
            if usados + len(bloque) > max_chars_total:
                restante = max_chars_total - usados - len(cabecera) - 80
                if restante > 200:
                    partes.append(
                        cabecera
                        + cuerpo[:restante]
                        + "\n[... contenido restante omitido por límite de contexto ...]\n"
                    )
                else:
                    partes.append(
                        f"\n--- ARCHIVO: {archivo.ruta_relativa} (omitido por límite de contexto) ---\n"
                    )
                break

            partes.append(bloque)
            usados += len(bloque)

        if self.imagenes:
            listado = "\n".join(f"  - {img.nombre}" for img in self.imagenes)
            partes.append(
                f"\n--- IMÁGENES / CAPTURAS ADJUNTAS ({len(self.imagenes)}) ---\n"
                f"Se adjuntan las siguientes capturas de pantalla/imágenes del trabajo del alumno "
                f"para su inspección visual directa:\n{listado}\n"
            )

        if not partes:
            return "(No se encontraron archivos ni capturas legibles en la entrega del alumno.)"

        return "".join(partes).strip()


def _es_archivo_texto(nombre: str) -> bool:
    p = Path(nombre)
    return p.suffix.lower() in TEXT_EXTENSIONS or p.name.lower() in SPECIAL_FILENAMES


def _decodificar_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _orden_natural(texto: str) -> list[object]:
    """Orden natural para que '2º.PNG' vaya antes que '10º.PNG'."""
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", texto)]


def _leer_entrada_zip_segura(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    max_bytes: int = MAX_BYTES_ARCHIVO,
) -> bytes | None:
    """Lee una entrada ZIP de forma segura descartando symlinks y archivos sobredimensionados."""
    if stat.S_ISLNK(info.external_attr >> 16):
        return None
    if info.file_size > max_bytes:
        raise ValueError(
            f"La entrada '{info.filename}' excede el tamaño máximo permitido ({max_bytes // (1024 * 1024)} MB)."
        )
    with zf.open(info, "r") as src:
        raw = src.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(
            f"La entrada '{info.filename}' excede el límite al descomprimir ({max_bytes // (1024 * 1024)} MB)."
        )
    return raw


def _extraer_docx(
    data: bytes,
    ruta_mostrar: str,
    extraer_imagenes: bool = True,
) -> tuple[str, list[ImagenExtraida]]:
    imagenes: list[ImagenExtraida] = []
    texto = ""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        por_nombre = {info.filename: info for info in zf.infolist()}
        if "word/document.xml" in por_nombre:
            xml_raw = _leer_entrada_zip_segura(zf, por_nombre["word/document.xml"])
            if xml_raw is not None:
                root = ET.fromstring(xml_raw)
                parrafos: list[str] = []
                for p in root.iter():
                    if p.tag.endswith("}p"):
                        textos = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                        if textos:
                            parrafos.append("".join(textos))
                texto = "\n".join(parrafos)

        if extraer_imagenes:
            for nombre in sorted(por_nombre.keys(), key=_orden_natural):
                if not nombre.startswith("word/media/"):
                    continue
                ext = Path(nombre).suffix.lower()
                if ext in IMAGE_EXTENSIONS:
                    raw = _leer_entrada_zip_segura(zf, por_nombre[nombre])
                    if raw is not None and len(raw) >= 1500:
                        imagenes.append(
                            ImagenExtraida(
                                nombre=f"{ruta_mostrar}!/{nombre}",
                                mime=IMAGE_EXTENSIONS[ext],
                                datos=raw,
                            )
                        )
    return texto, imagenes


def _extraer_odt(
    data: bytes,
    ruta_mostrar: str,
    extraer_imagenes: bool = True,
) -> tuple[str, list[ImagenExtraida]]:
    imagenes: list[ImagenExtraida] = []
    texto = ""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        por_nombre = {info.filename: info for info in zf.infolist()}
        if "content.xml" in por_nombre:
            xml_raw = _leer_entrada_zip_segura(zf, por_nombre["content.xml"])
            if xml_raw is not None:
                root = ET.fromstring(xml_raw)
                lineas: list[str] = []
                for elem in root.iter():
                    if elem.tag.endswith("}p") or elem.tag.endswith("}h"):
                        t = "".join(elem.itertext()).strip()
                        if t:
                            lineas.append(t)
                texto = "\n".join(lineas)

        if extraer_imagenes:
            for nombre in sorted(por_nombre.keys(), key=_orden_natural):
                if not nombre.startswith("Pictures/"):
                    continue
                ext = Path(nombre).suffix.lower()
                if ext in IMAGE_EXTENSIONS:
                    raw = _leer_entrada_zip_segura(zf, por_nombre[nombre])
                    if raw is not None and len(raw) >= 1500:
                        imagenes.append(
                            ImagenExtraida(
                                nombre=f"{ruta_mostrar}!/{nombre}",
                                mime=IMAGE_EXTENSIONS[ext],
                                datos=raw,
                            )
                        )
    return texto, imagenes


def _registrar_contenido_pdf(
    contenido_pdf: ContenidoPDF,
    ruta_mostrar: str,
    max_chars_por_archivo: int,
    entrega: EntregaAlumno,
) -> None:
    if contenido_pdf.texto:
        truncado = len(contenido_pdf.texto) > max_chars_por_archivo
        entrega.archivos.append(
            ArchivoEntrega(
                ruta_relativa=ruta_mostrar,
                contenido=contenido_pdf.texto[:max_chars_por_archivo],
                truncado=truncado,
            )
        )
    if contenido_pdf.imagenes:
        entrega.imagenes.extend(contenido_pdf.imagenes)
        if not contenido_pdf.texto:
            entrega.archivos.append(
                ArchivoEntrega(
                    ruta_relativa=ruta_mostrar,
                    contenido=(
                        f"[Documento PDF compuesto por {contenido_pdf.num_paginas} página(s) "
                        f"y {contenido_pdf.num_imagenes_brutas} captura(s) de pantalla "
                        f"agrupadas en {len(contenido_pdf.imagenes)} hoja(s) visual(es).]"
                    ),
                )
            )
    for aviso_pdf in contenido_pdf.avisos:
        if aviso_pdf not in entrega.avisos:
            entrega.avisos.append(aviso_pdf)
    if not contenido_pdf.texto and not contenido_pdf.imagenes:
        if not contenido_pdf.avisos:
            entrega.avisos.append(
                f"No se pudo extraer texto ni imágenes del PDF '{ruta_mostrar}'."
            )
        entrega.archivos_omitidos.append(ruta_mostrar)
        if ruta_mostrar not in entrega.pdf_fallidos:
            entrega.pdf_fallidos.append(ruta_mostrar)


def _procesar_archivo_en_memoria(
    nombre: str,
    ruta_mostrar: str,
    raw: bytes,
    max_chars_por_archivo: int,
    entrega: EntregaAlumno,
    extraer_imagenes: bool,
    max_hojas_pdf: int,
    stems_pdf_presentes: set[str],
    forzar_render_paginas: bool = False,
) -> None:
    ext = Path(nombre).suffix.lower()
    stem_lower = Path(nombre).stem.lower()

    if _es_archivo_texto(nombre):
        if b"\x00" in raw[:4096]:
            entrega.archivos_omitidos.append(ruta_mostrar)
            return
        texto = _decodificar_bytes(raw)
        truncado = len(texto) > max_chars_por_archivo
        entrega.archivos.append(
            ArchivoEntrega(
                ruta_relativa=ruta_mostrar,
                contenido=texto[:max_chars_por_archivo],
                truncado=truncado,
            )
        )
    elif ext in IMAGE_EXTENSIONS:
        if extraer_imagenes and len(raw) >= 1000:
            entrega.imagenes.append(
                ImagenExtraida(
                    nombre=ruta_mostrar,
                    mime=IMAGE_EXTENSIONS[ext],
                    datos=raw,
                )
            )
        else:
            entrega.archivos_omitidos.append(ruta_mostrar)
    elif ext == ".docx":
        sacar_imgs = extraer_imagenes and (stem_lower not in stems_pdf_presentes)
        texto, imgs = _extraer_docx(raw, ruta_mostrar, extraer_imagenes=sacar_imgs)
        if texto:
            truncado = len(texto) > max_chars_por_archivo
            entrega.archivos.append(
                ArchivoEntrega(
                    ruta_relativa=ruta_mostrar,
                    contenido=texto[:max_chars_por_archivo],
                    truncado=truncado,
                )
            )
        entrega.imagenes.extend(imgs)
    elif ext == ".odt":
        sacar_imgs = extraer_imagenes and (stem_lower not in stems_pdf_presentes)
        texto, imgs = _extraer_odt(raw, ruta_mostrar, extraer_imagenes=sacar_imgs)
        if texto:
            truncado = len(texto) > max_chars_por_archivo
            entrega.archivos.append(
                ArchivoEntrega(
                    ruta_relativa=ruta_mostrar,
                    contenido=texto[:max_chars_por_archivo],
                    truncado=truncado,
                )
            )
        entrega.imagenes.extend(imgs)
    elif ext == ".pdf":
        contenido_pdf = extraer_contenido_pdf(
            pdf_bytes=raw,
            nombre_mostrar=ruta_mostrar,
            extraer_imagenes=extraer_imagenes,
            max_hojas_imagenes=max_hojas_pdf,
            forzar_render_paginas=forzar_render_paginas,
        )
        _registrar_contenido_pdf(contenido_pdf, ruta_mostrar, max_chars_por_archivo, entrega)
    else:
        entrega.archivos_omitidos.append(ruta_mostrar)


def _leer_zip(
    ruta_zip: Path,
    prefijo_relativo: str,
    max_chars_por_archivo: int,
    entrega: EntregaAlumno,
    extraer_imagenes: bool,
    max_hojas_pdf: int,
    forzar_render_paginas: bool = False,
) -> None:
    try:
        tam_zip = ruta_zip.stat().st_size
    except OSError:
        tam_zip = 0
    try:
        with zipfile.ZipFile(ruta_zip, "r") as zf:
            infos = sorted(zf.infolist(), key=lambda i: _orden_natural(i.filename))
            if len(infos) > MAX_ZIP_ENTRADAS:
                entrega.avisos.append(
                    f"El archivo ZIP '{prefijo_relativo}' supera el límite de {MAX_ZIP_ENTRADAS} entradas y se omitió por seguridad."
                )
                return

            stems_pdf = {
                Path(i.filename).stem.lower()
                for i in infos
                if not i.is_dir() and Path(i.filename).suffix.lower() == ".pdf"
            }
            total_bytes = 0
            limite_ratio = max(tam_zip * MAX_RATIO_COMPRESION, UMBRAL_MIN_RATIO_BYTES)
            for info in infos:
                if info.is_dir():
                    continue
                partes_ruta = Path(info.filename.replace("\\", "/")).parts
                if any(p in IGNORED_DIRS or p.startswith(".") or p == ".." or ":" in p for p in partes_ruta):
                    continue
                nombre = Path(info.filename.replace("\\", "/")).name
                if nombre in IGNORED_FILES:
                    continue

                ruta_mostrar = f"{prefijo_relativo}!/{info.filename}"
                try:
                    raw = _leer_entrada_zip_segura(zf, info, max_bytes=MAX_BYTES_ARCHIVO)
                    if raw is None:
                        entrega.avisos.append(f"Enlace simbólico omitido en ZIP: '{ruta_mostrar}'.")
                        continue
                    total_bytes += len(raw)
                    if total_bytes > MAX_BYTES_TOTAL_ZIP:
                        entrega.avisos.append(
                            f"El ZIP '{prefijo_relativo}' excede el límite de descompresión ({MAX_BYTES_TOTAL_ZIP // (1024 * 1024)} MB)."
                        )
                        break
                    if tam_zip > 0 and total_bytes > limite_ratio:
                        entrega.avisos.append(
                            f"El ZIP '{prefijo_relativo}' fue omitido por posible bomba de compresión "
                            f"(ratio > {MAX_RATIO_COMPRESION}x)."
                        )
                        break
                except Exception as exc:
                    entrega.avisos.append(f"No se pudo leer {ruta_mostrar}: {exc}")
                    continue

                _procesar_archivo_en_memoria(
                    nombre=nombre,
                    ruta_mostrar=ruta_mostrar,
                    raw=raw,
                    max_chars_por_archivo=max_chars_por_archivo,
                    entrega=entrega,
                    extraer_imagenes=extraer_imagenes,
                    max_hojas_pdf=max_hojas_pdf,
                    stems_pdf_presentes=stems_pdf,
                    forzar_render_paginas=forzar_render_paginas,
                )
    except zipfile.BadZipFile:
        entrega.avisos.append(f"El archivo ZIP '{prefijo_relativo}' está dañado o no es válido.")


def _buscar_extractor_rar() -> tuple[str, list[str]] | None:
    """Detecta un extractor disponible para archivos .rar/.7z en Linux o Windows."""
    if os.name == "nt":
        candidatos_7z = [
            shutil.which("7z"),
            r"C:\Program Files\7-Zip\7z.exe",
            r"C:\Program Files (x86)\7-Zip\7z.exe",
        ]
        for exe in candidatos_7z:
            if exe and Path(exe).is_file():
                return "7z", [exe, "x", "-y"]
        unrar = shutil.which("unrar") or r"C:\Program Files\WinRAR\UnRAR.exe"
        if unrar and Path(unrar).is_file():
            return "unrar", [unrar, "x", "-o+", "-inul"]
        tar_exe = shutil.which("tar") or r"C:\Windows\System32\tar.exe"
        if tar_exe and Path(tar_exe).is_file():
            return "tar", [tar_exe, "-xf"]
        return None

    # Linux / macOS
    for cmd, args in (
        ("unrar", ["x", "-o+", "-inul"]),
        ("7z", ["x", "-y"]),
        ("7zz", ["x", "-y"]),
        ("bsdtar", ["-xf"]),
        ("unar", ["-quiet", "-force-overwrite"]),
    ):
        exe = shutil.which(cmd)
        if exe:
            return cmd, [exe, *args]
    return None


def _ruta_archivo_insegura(ruta_entrada: str) -> bool:
    """Detecta rutas absolutas, unidades Windows o segmentos ``..`` en entradas comprimidas."""
    limpia = ruta_entrada.strip()
    if not limpia:
        return False
    if limpia.startswith(("/", "\\")):
        return True
    p_win = PureWindowsPath(limpia)
    if p_win.drive or p_win.is_absolute():
        return True
    p_posix = PurePosixPath(limpia.replace("\\", "/"))
    if p_posix.is_absolute():
        return True
    return ".." in p_posix.parts or ".." in p_win.parts


def _validar_listado_archivo_externo(
    tipo: str,
    base_cmd: list[str],
    ruta_abs: Path,
) -> str | None:
    """Inspecciona en modo fail-closed el contenido de un ``.rar``/``.7z`` antes de extraerlo.

    Comprueba rutas absolutas, traversal (``..``), enlaces simbólicos/duros,
    número máximo de entradas (``MAX_ZIP_ENTRADAS``), tamaño acumulado conocido
    (``MAX_BYTES_TOTAL_ZIP``) y ratio de compresión (``MAX_RATIO_COMPRESION``).

    Args:
        tipo: Identificador del extractor (``7z``, ``7zz``, ``unrar``, ``tar``, ``bsdtar`` o ``unar``).
        base_cmd: Lista base del extractor (``base_cmd[0]`` es el binario).
        ruta_abs: Ruta absoluta resuelta al archivo comprimido.

    Returns:
        Mensaje de error en español si el archivo es inseguro o no verificable,
        o ``None`` si supera todas las comprobaciones.
    """
    exe = base_cmd[0]
    if tipo in ("7z", "7zz"):
        list_cmd = [exe, "l", "-slt", "--", str(ruta_abs)]
    elif tipo == "unrar":
        list_cmd = [exe, "lt", "--", str(ruta_abs)]
    elif tipo in ("tar", "bsdtar"):
        list_cmd = [exe, "-tvf", str(ruta_abs)]
    elif tipo == "unar":
        lsar_bin = shutil.which("lsar")
        if not lsar_bin:
            return f"No se pudo prevalidar el archivo con {tipo}; omitido por seguridad."
        list_cmd = [lsar_bin, "-l", "--", str(ruta_abs)]
    else:
        return f"No se pudo prevalidar el archivo con {tipo}; omitido por seguridad."

    try:
        tam_comprimido = ruta_abs.stat().st_size
    except OSError:
        tam_comprimido = 0
    limite_ratio = max(tam_comprimido * MAX_RATIO_COMPRESION, UMBRAL_MIN_RATIO_BYTES)
    env_c = {**os.environ, "LC_ALL": "C", "LANG": "C"}

    try:
        res = subprocess.run(
            list_cmd,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=env_c,
        )
    except Exception as exc:
        return f"No se pudo inspeccionar el archivo antes de extraer ({tipo}): {exc}"

    if res.returncode != 0:
        detalle = (res.stderr or res.stdout or "").strip()[:200]
        return f"Error al listar el contenido del archivo con {tipo}: {detalle}"

    salida = res.stdout or ""
    entradas = 0
    total_bytes = 0

    def _comprobar_tam(bytes_add: int) -> str | None:
        nonlocal total_bytes
        total_bytes += bytes_add
        if total_bytes > MAX_BYTES_TOTAL_ZIP:
            return (
                f"El tamaño descomprimido supera el límite de "
                f"{MAX_BYTES_TOTAL_ZIP // (1024 * 1024)} MB."
            )
        if tam_comprimido > 0 and total_bytes > limite_ratio:
            return (
                f"Posible bomba de compresión detectada (ratio > {MAX_RATIO_COMPRESION}x)."
            )
        return None

    if tipo in ("7z", "7zz"):
        en_cuerpo = False
        for linea in salida.splitlines():
            s = linea.strip()
            if s.startswith("----------"):
                en_cuerpo = True
                continue
            if not en_cuerpo:
                continue
            if s.startswith("Symbolic Link =") and s.split("=", 1)[1].strip():
                return "Enlace simbólico detectado en archivo comprimido; omitido por seguridad."
            if s.startswith("Hard Link =") and s.split("=", 1)[1].strip():
                return "Enlace duro detectado en archivo comprimido; omitido por seguridad."
            if s.startswith("Mode ="):
                modo_val = s.split("=", 1)[1].strip()
                if modo_val.startswith("l"):
                    return "Enlace simbólico (Mode l) detectado en archivo comprimido; omitido por seguridad."
            if s.startswith("Attributes ="):
                attr_val = s.split("=", 1)[1].strip()
                if any(tok.startswith("l") for tok in attr_val.split() if len(tok) >= 10):
                    return "Enlace simbólico (Attributes) detectado en archivo comprimido; omitido por seguridad."
            if s.startswith("Path = "):
                ruta_ent = s[7:].strip()
                if _ruta_archivo_insegura(ruta_ent):
                    return f"Entrada insegura (ruta absoluta o '..') detectada: '{ruta_ent}'."
                entradas += 1
                if entradas > MAX_ZIP_ENTRADAS:
                    return f"El archivo supera el límite de {MAX_ZIP_ENTRADAS} entradas."
            elif s.startswith("Size = "):
                val = s[7:].strip()
                if val.isdigit():
                    err_t = _comprobar_tam(int(val))
                    if err_t:
                        return err_t
    elif tipo == "unrar":
        for linea in salida.splitlines():
            s = linea.strip()
            s_low = s.lower()
            if s_low.startswith("type:") and ("symbolic link" in s_low or "hard link" in s_low):
                return "Enlace simbólico o duro detectado en archivo RAR; omitido por seguridad."
            if s_low.startswith("target:"):
                return "Entrada con destino de enlace (Target:) detectada en RAR; omitida por seguridad."
            if s_low.startswith("attributes:"):
                attr_val = s.split(":", 1)[1].strip()
                if attr_val.lower().startswith("l"):
                    return "Enlace simbólico (Attributes) detectado en archivo RAR; omitido por seguridad."
            if s.startswith("Name:"):
                ruta_ent = s[5:].strip()
                if _ruta_archivo_insegura(ruta_ent):
                    return f"Entrada insegura (ruta absoluta o '..') detectada: '{ruta_ent}'."
                entradas += 1
                if entradas > MAX_ZIP_ENTRADAS:
                    return f"El archivo supera el límite de {MAX_ZIP_ENTRADAS} entradas."
            elif s.startswith("Size:"):
                val = s[5:].strip()
                if val.isdigit():
                    err_t = _comprobar_tam(int(val))
                    if err_t:
                        return err_t
    elif tipo in ("tar", "bsdtar"):
        re_tvf = re.compile(r"^(\S+)\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\S+\s+\S+\s+(.*)$")
        for linea in salida.splitlines():
            s = linea.strip()
            if not s:
                continue
            if s[0] in ("l", "h") or " -> " in s or " link to " in s:
                return f"Enlace simbólico o duro detectado en archivo tar: '{s[:120]}'."
            m = re_tvf.match(s)
            if m:
                tam_ent = int(m.group(2))
                ruta_ent = m.group(3).strip()
                err_t = _comprobar_tam(tam_ent)
                if err_t:
                    return err_t
            else:
                partes = s.split()
                if len(partes) >= 6:
                    # Fallback para formato bsdtar/GNU con distinta columna de tamaño
                    ruta_ent = partes[-1]
                    for tok in partes:
                        if tok.isdigit() and int(tok) > 0:
                            err_t = _comprobar_tam(int(tok))
                            if err_t:
                                return err_t
                            break
                else:
                    ruta_ent = s
            if _ruta_archivo_insegura(ruta_ent):
                return f"Entrada insegura (ruta absoluta o '..') detectada: '{ruta_ent}'."
            entradas += 1
            if entradas > MAX_ZIP_ENTRADAS:
                return f"El archivo supera el límite de {MAX_ZIP_ENTRADAS} entradas."
    elif tipo == "unar":
        # lsar -l muestra tabla con tamaño y nombre al final de cada fila
        for linea in salida.splitlines():
            s = linea.strip()
            if not s or s.startswith(("Archive:", "Flags", "-----", "Index", "(Flags")):
                continue
            if " -> " in s or re.search(r"\blink\b", s.lower()):
                return f"Enlace simbólico o duro detectado en archivo (lsar): '{s[:120]}'."
            partes = s.split()
            if len(partes) >= 2:
                ruta_ent = partes[-1]
                if _ruta_archivo_insegura(ruta_ent):
                    return f"Entrada insegura (ruta absoluta o '..') detectada: '{ruta_ent}'."
                for tok in partes:
                    if tok.isdigit():
                        err_t = _comprobar_tam(int(tok))
                        if err_t:
                            return err_t
                        break
                entradas += 1
                if entradas > MAX_ZIP_ENTRADAS:
                    return f"El archivo supera el límite de {MAX_ZIP_ENTRADAS} entradas."

    if entradas == 0:
        return f"No se pudo verificar ninguna entrada del archivo comprimido con {tipo}; omitido por seguridad."

    return None


def _leer_archivo_comprimido_externo(
    ruta_archivo: Path,
    prefijo_relativo: str,
    max_chars_por_archivo: int,
    entrega: EntregaAlumno,
    extraer_imagenes: bool,
    max_hojas_pdf: int,
    profundidad: int = 0,
    profundidad_max: int = 2,
) -> None:
    """Descomprime archivos .rar o .7z en un directorio temporal y lee su contenido."""
    if profundidad >= profundidad_max:
        entrega.avisos.append(
            f"Profundidad máxima de descompresión alcanzada para '{prefijo_relativo}'; omitido por seguridad."
        )
        entrega.archivos_omitidos.append(prefijo_relativo)
        return

    ruta_abs = ruta_archivo.resolve()
    try:
        if ruta_abs.stat().st_size > MAX_BYTES_ARCHIVO:
            entrega.avisos.append(
                f"Archivo comprimido '{prefijo_relativo}' omitido por superar "
                f"{MAX_BYTES_ARCHIVO // (1024 * 1024)} MB."
            )
            entrega.archivos_omitidos.append(prefijo_relativo)
            return
    except OSError as exc:
        entrega.avisos.append(f"No se pudo comprobar tamaño de '{prefijo_relativo}': {exc}")
        entrega.archivos_omitidos.append(prefijo_relativo)
        return

    extractor = _buscar_extractor_rar()
    if extractor is None:
        entrega.avisos.append(
            f"No se pudo descomprimir '{prefijo_relativo}' ({ruta_archivo.suffix}): "
            "no hay extractor .rar/.7z instalado en este entorno "
            "(instala '7zip' o 'unrar' en Linux, o ejecuta el script desde Windows donde 7-Zip/tar está disponible)."
        )
        entrega.archivos_omitidos.append(prefijo_relativo)
        return

    tipo, base_cmd = extractor
    error_listado = _validar_listado_archivo_externo(tipo, base_cmd, ruta_abs)
    if error_listado:
        entrega.avisos.append(
            f"Archivo comprimido '{prefijo_relativo}' omitido por seguridad: {error_listado}"
        )
        entrega.archivos_omitidos.append(prefijo_relativo)
        return

    with tempfile.TemporaryDirectory(prefix="eval_dam_rar_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        if tipo in ("7z", "7zz"):
            cmd = [*base_cmd, f"-o{tmp_path}", "--", str(ruta_abs)]
        elif tipo == "unrar":
            cmd = [*base_cmd, "-ol", "--", str(ruta_abs), str(tmp_path) + os.sep]
        elif tipo in ("tar", "bsdtar"):
            cmd = [*base_cmd, str(ruta_abs), "-C", str(tmp_path)]
        else:  # unar
            cmd = [*base_cmd, "-o", str(tmp_path), "--", str(ruta_abs)]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if res.returncode != 0:
                detalle = (res.stderr or res.stdout or "").strip()[:200]
                entrega.avisos.append(
                    f"Error al descomprimir '{prefijo_relativo}' con {tipo}: {detalle}"
                )
                entrega.archivos_omitidos.append(prefijo_relativo)
                return
        except Exception as exc:
            entrega.avisos.append(f"Error ejecutando extractor {tipo} en '{prefijo_relativo}': {exc}")
            entrega.archivos_omitidos.append(prefijo_relativo)
            return

        _recorrer_directorio(
            carpeta=tmp_path,
            prefijo=f"{prefijo_relativo}!/",
            max_chars_por_archivo=max_chars_por_archivo,
            entrega=entrega,
            extraer_imagenes=extraer_imagenes,
            max_hojas_pdf=max_hojas_pdf,
            profundidad=profundidad + 1,
            profundidad_max=profundidad_max,
        )


def _recorrer_directorio(
    carpeta: Path,
    prefijo: str,
    max_chars_por_archivo: int,
    entrega: EntregaAlumno,
    extraer_imagenes: bool,
    max_hojas_pdf: int,
    profundidad: int = 0,
    profundidad_max: int = 2,
    forzar_render_paginas: bool = False,
) -> None:
    carpeta_res = carpeta.resolve()
    for root, dirs, files in os.walk(carpeta, followlinks=False):
        dirs[:] = sorted(
            (
                d
                for d in dirs
                if d not in IGNORED_DIRS
                and not d.startswith(".")
                and not (Path(root) / d).is_symlink()
            ),
            key=_orden_natural,
        )
        archivos_ordenados = sorted(files, key=_orden_natural)
        stems_pdf = {
            Path(f).stem.lower()
            for f in archivos_ordenados
            if Path(f).suffix.lower() == ".pdf" and not f.lower().endswith("_evaluacion.pdf")
        }

        for fname in archivos_ordenados:
            if fname in IGNORED_FILES or fname.startswith("."):
                continue
            if fname.lower().endswith("_evaluacion.pdf"):
                continue

            ruta_abs = Path(root) / fname
            ruta_rel = prefijo + str(ruta_abs.relative_to(carpeta))

            if ruta_abs.is_symlink() or not ruta_abs.resolve().is_relative_to(carpeta_res):
                entrega.avisos.append(f"Enlace simbólico o ruta externa omitida por seguridad: '{ruta_rel}'.")
                entrega.archivos_omitidos.append(ruta_rel)
                continue

            ext = ruta_abs.suffix.lower()

            try:
                if ext == ".zip":
                    _leer_zip(
                        ruta_abs,
                        ruta_rel,
                        max_chars_por_archivo,
                        entrega,
                        extraer_imagenes=extraer_imagenes,
                        max_hojas_pdf=max_hojas_pdf,
                        forzar_render_paginas=forzar_render_paginas,
                    )
                elif ext in (".rar", ".7z"):
                    _leer_archivo_comprimido_externo(
                        ruta_abs,
                        ruta_rel,
                        max_chars_por_archivo,
                        entrega,
                        extraer_imagenes=extraer_imagenes,
                        max_hojas_pdf=max_hojas_pdf,
                        profundidad=profundidad,
                        profundidad_max=profundidad_max,
                    )
                elif ext == ".pdf":
                    if ruta_abs.stat().st_size > MAX_BYTES_ARCHIVO:
                        entrega.avisos.append(
                            f"PDF '{ruta_rel}' omitido por superar {MAX_BYTES_ARCHIVO // (1024 * 1024)} MB."
                        )
                        entrega.archivos_omitidos.append(ruta_rel)
                        continue
                    contenido_pdf = extraer_contenido_pdf(
                        ruta_pdf=ruta_abs,
                        nombre_mostrar=ruta_rel,
                        extraer_imagenes=extraer_imagenes,
                        max_hojas_imagenes=max_hojas_pdf,
                        forzar_render_paginas=forzar_render_paginas,
                    )
                    _registrar_contenido_pdf(
                        contenido_pdf, ruta_rel, max_chars_por_archivo, entrega
                    )
                else:
                    soportado = (
                        _es_archivo_texto(fname)
                        or ext in IMAGE_EXTENSIONS
                        or ext in (".docx", ".odt")
                    )
                    if not soportado:
                        entrega.archivos_omitidos.append(ruta_rel)
                        continue
                    if ruta_abs.stat().st_size > MAX_BYTES_ARCHIVO:
                        entrega.avisos.append(
                            f"Archivo '{ruta_rel}' omitido por superar {MAX_BYTES_ARCHIVO // (1024 * 1024)} MB."
                        )
                        entrega.archivos_omitidos.append(ruta_rel)
                        continue
                    _procesar_archivo_en_memoria(
                        nombre=fname,
                        ruta_mostrar=ruta_rel,
                        raw=ruta_abs.read_bytes(),
                        max_chars_por_archivo=max_chars_por_archivo,
                        entrega=entrega,
                        extraer_imagenes=extraer_imagenes,
                        max_hojas_pdf=max_hojas_pdf,
                        stems_pdf_presentes=stems_pdf,
                    )
            except Exception as exc:
                detalle_exc = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                entrega.avisos.append(f"Error leyendo '{ruta_rel}': {detalle_exc}")
                if ext == ".pdf" and ruta_rel not in entrega.pdf_fallidos:
                    entrega.pdf_fallidos.append(ruta_rel)


def limpiar_nombre_alumno(nombre_carpeta: str) -> str:
    """Limpia nombres de carpeta de Moodle o con guiones/guiones bajos.

    Ejemplos:
      'Abel Ortega Bueno_71424_assignsubmission_file' -> 'Abel Ortega Bueno'
      'Ana_Garcia_Lopez' -> 'Ana Garcia Lopez'
      'ana-garcia' -> 'Ana Garcia'
    """
    limpio = re.sub(r"_\d+_assignsubmission_[A-Za-z0-9_]+$", "", nombre_carpeta).strip()
    if "_" in limpio or "-" in limpio:
        limpio = limpio.replace("_", " ").replace("-", " ")
        limpio = " ".join(limpio.split())
        if limpio.islower() or limpio.isupper():
            return limpio.title()
        return limpio
    return " ".join(limpio.split())


def nombre_archivo_seguro(nombre: str) -> str:
    """Genera un nombre de fichero seguro a partir del nombre del alumno."""
    limpio = re.sub(r'[<>:"/\\|?*]+', "", nombre).strip()
    limpio = re.sub(r"\s+", "_", limpio)
    return limpio or "alumno"


def leer_entrega_alumno(
    carpeta_alumno: Path,
    max_chars_por_archivo: int = 20000,
    extraer_imagenes: bool = True,
    max_hojas_pdf: int = 8,
    forzar_render_paginas: bool = False,
) -> EntregaAlumno:
    """Lee recursivamente la carpeta de un alumno (texto, PDFs, Office, ZIP/RAR e imágenes)."""
    entrega = EntregaAlumno(
        nombre_alumno=limpiar_nombre_alumno(carpeta_alumno.name),
        carpeta=carpeta_alumno,
    )
    _recorrer_directorio(
        carpeta=carpeta_alumno,
        prefijo="",
        max_chars_por_archivo=max_chars_por_archivo,
        entrega=entrega,
        extraer_imagenes=extraer_imagenes,
        max_hojas_pdf=max_hojas_pdf,
        forzar_render_paginas=forzar_render_paginas,
    )
    return entrega


def listar_carpetas_alumnos(carpeta_entregas: Path) -> list[Path]:
    """Devuelve las subcarpetas directas de alumnos ordenadas alfabéticamente."""
    if not carpeta_entregas.is_dir():
        raise FileNotFoundError(
            f"La carpeta de entregas no existe: {carpeta_entregas}"
        )
    carpetas = [
        p
        for p in sorted(carpeta_entregas.iterdir(), key=lambda x: x.name.lower())
        if p.is_dir() and not p.name.startswith(".") and p.name not in IGNORED_DIRS
    ]
    return carpetas
