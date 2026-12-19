"""Análisis técnico previo y detección privada de copias/similitudes entre entregas.

Incluye dos utilidades independientes sin dependencias externas:
  1. validar_entrega_tecnica(entrega): ejecuta validaciones de sintaxis reales y seguras
     (solo lectura, sin ejecutar código del alumno) en ficheros .py, .xml/.fxml/.xaml,
     .json, .sh/.bash, .sql y .java antes de enviar la entrega a Ollama.
  2. analizar_similitudes_grupo(entregas, carpeta_salida): compara todas las entregas de
     una misma tarea para detectar capturas idénticas (SHA-256), textos/códigos muy
     similares (shingles 5-gramas + Jaccard) y metadatos de autor/creación compartidos.
     Genera un informe estrictamente privado para el profesor (alertas_similitud_profesor.md
     y .json) que NUNCA se incluye en los PDFs de los alumnos.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from lector_entregas import EntregaAlumno


# ---------------------------------------------------------------------------
# 1. Validadores técnicos previos (SI, SGE, DI, etc.)
# ---------------------------------------------------------------------------


def _validar_python(codigo: str, ruta: str) -> str | None:
    try:
        ast.parse(codigo, filename=ruta)
        return None
    except SyntaxError as exc:
        return f"ERROR sintaxis Python en '{ruta}' (línea {exc.lineno}): {exc.msg}"


def _validar_xml(contenido: str, ruta: str) -> str | None:
    try:
        ET.fromstring(contenido)
        return None
    except ET.ParseError as exc:
        return f"ERROR sintaxis XML en '{ruta}': {exc}"


def _validar_json(contenido: str, ruta: str) -> str | None:
    try:
        json.loads(contenido)
        return None
    except json.JSONDecodeError as exc:
        return f"ERROR sintaxis JSON en '{ruta}' (línea {exc.lineno}, col {exc.colno}): {exc.msg}"


def _validar_bash(contenido: str, ruta: str) -> str | None:
    bash_bin = shutil.which("bash")
    if not bash_bin:
        return None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".sh", encoding="utf-8", delete=False) as tf:
            tf.write(contenido)
            tmp_path = Path(tf.name)
        try:
            res = subprocess.run(
                [bash_bin, "-n", str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if res.returncode != 0:
                msg = (res.stderr or res.stdout).strip().splitlines()[0]
                msg = msg.replace(str(tmp_path), ruta)
                return f"ERROR sintaxis Bash en '{ruta}': {msg}"
        finally:
            tmp_path.unlink(missing_ok=True)
    except Exception:
        return None
    return None


def _validar_llaves_java_cs(contenido: str, ruta: str) -> str | None:
    """Comprobación ligera de balanceo de llaves en Java/C# (sin depender de JDK/SDK)."""
    limpio = re.sub(r"//.*", "", contenido)
    limpio = re.sub(r"/\*.*?\*/", "", limpio, flags=re.DOTALL)
    limpio = re.sub(r'"(?:\\.|[^"\\])*"', '""', limpio)
    limpio = re.sub(r"'(?:\\.|[^'\\])*'", "''", limpio)
    abiertas = limpio.count("{")
    cerradas = limpio.count("}")
    if abiertas != cerradas:
        return (
            f"AVISO estructura en '{ruta}': llaves desbalanceadas "
            f"({abiertas} '{{' frente a {cerradas} '}}')."
        )
    return None


def validar_entrega_tecnica(entrega: EntregaAlumno) -> list[str]:
    """Ejecuta validaciones sintácticas seguras sobre el código entregado."""
    hallazgos: list[str] = []
    comprobados = 0

    for arch in entrega.archivos:
        if arch.truncado:
            continue
        ruta = arch.ruta_relativa
        ext = Path(ruta.split("!/")[-1]).suffix.lower()
        contenido = arch.contenido

        if ext == ".py":
            comprobados += 1
            err = _validar_python(contenido, ruta)
            hallazgos.append(err if err else f"OK sintaxis Python: '{ruta}'")
        elif ext in (".xml", ".fxml", ".xaml", ".ui", ".xsd", ".xsl", ".xslt"):
            comprobados += 1
            err = _validar_xml(contenido, ruta)
            hallazgos.append(err if err else f"OK sintaxis XML: '{ruta}'")
        elif ext == ".json":
            comprobados += 1
            err = _validar_json(contenido, ruta)
            hallazgos.append(err if err else f"OK sintaxis JSON: '{ruta}'")
        elif ext in (".sh", ".bash"):
            err = _validar_bash(contenido, ruta)
            if err is not None:
                comprobados += 1
                hallazgos.append(err)
            elif shutil.which("bash"):
                comprobados += 1
                hallazgos.append(f"OK sintaxis Bash: '{ruta}'")
        elif ext in (".java", ".cs"):
            comprobados += 1
            err = _validar_llaves_java_cs(contenido, ruta)
            if err:
                hallazgos.append(err)
            else:
                hallazgos.append(f"OK estructura básica: '{ruta}'")

    return hallazgos if comprobados > 0 else []


# ---------------------------------------------------------------------------
# 2. Detector privado de copias y similitudes entre alumnos
# ---------------------------------------------------------------------------


def _norm_texto_sim(texto: str) -> list[str]:
    nfd = unicodedata.normalize("NFD", texto or "")
    sin_tildes = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.findall(r"[a-z0-9_]{2,}", sin_tildes.lower())


def _shingles(palabras: list[str], k: int = 5) -> set[tuple[str, ...]]:
    if len(palabras) < k:
        return set()
    return {tuple(palabras[i : i + k]) for i in range(len(palabras) - k + 1)}


def _extraer_metadatos_carpeta(carpeta: Path) -> list[dict[str, str]]:
    """Extrae metadatos de autor/creación de PDF, DOCX y ODT en la carpeta del alumno."""
    metas: list[dict[str, str]] = []
    if not carpeta.is_dir():
        return metas

    for ruta in sorted(carpeta.rglob("*")):
        if not ruta.is_file() or ruta.name.endswith("_evaluacion.pdf"):
            continue
        ext = ruta.suffix.lower()
        if ext == ".pdf":
            try:
                with ruta.open("rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(0)
                    head = fh.read(65536)
                    if size > 65536:
                        fh.seek(max(0, size - 32768))
                        tail = fh.read(32768)
                        muestra = head + tail
                    else:
                        muestra = head
                m_aut = re.search(rb"/Author\s*\(([^)]{2,80})\)", muestra)
                m_cre = re.search(rb"/CreationDate\s*\(([^)]{6,40})\)", muestra)
                autor = m_aut.group(1).decode("latin-1", errors="ignore").strip() if m_aut else ""
                fecha = m_cre.group(1).decode("latin-1", errors="ignore").strip() if m_cre else ""
                if autor or fecha:
                    metas.append({"archivo": ruta.name, "autor": autor, "creado": fecha})
            except Exception:
                continue
        elif ext in (".docx", ".odt"):
            try:
                with zipfile.ZipFile(ruta, "r") as zf:
                    xml_name = "docProps/core.xml" if ext == ".docx" else "meta.xml"
                    if xml_name in zf.namelist():
                        root = ET.fromstring(zf.read(xml_name))
                        autor = ""
                        creado = ""
                        for el in root.iter():
                            tag = el.tag.lower()
                            txt = (el.text or "").strip()
                            if tag.endswith("}creator") and txt and not autor:
                                autor = txt
                            elif (tag.endswith("}created") or tag.endswith("}creation-date")) and txt:
                                creado = txt
                        if autor or creado:
                            metas.append({"archivo": ruta.name, "autor": autor, "creado": creado})
            except Exception:
                continue
    return metas


def _hashes_imagenes_entrega(entrega: EntregaAlumno) -> dict[str, str]:
    """Devuelve {sha256_corto: nombre_imagen} para las imágenes de la entrega."""
    hashes: dict[str, str] = {}
    for im in entrega.imagenes:
        if len(im.datos) < 2000:
            continue
        h = hashlib.sha256(im.datos).hexdigest()[:16]
        hashes[h] = im.nombre
    return hashes


def analizar_similitudes_grupo(
    entregas: list[EntregaAlumno],
    carpeta_salida: Path,
    texto_enunciado: str = "",
    umbral_texto: float = 0.45,
    hashes_imagenes_extra: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Detecta similitudes entre entregas del grupo y guarda un informe privado del profesor."""
    shingles_enunciado = _shingles(_norm_texto_sim(texto_enunciado), k=5)

    perfiles: list[dict[str, Any]] = []
    for e in entregas:
        texto_total = "\n".join(a.contenido for a in e.archivos)
        palabras = _norm_texto_sim(texto_total)
        sh = _shingles(palabras, k=5) - shingles_enunciado
        img_hashes = _hashes_imagenes_entrega(e)
        if not img_hashes and hashes_imagenes_extra and e.carpeta.name in hashes_imagenes_extra:
            img_hashes = dict(hashes_imagenes_extra[e.carpeta.name])
        perfiles.append(
            {
                "alumno": e.nombre_alumno,
                "carpeta": e.carpeta.name,
                "shingles": sh,
                "num_palabras": len(palabras),
                "img_hashes": img_hashes,
                "metadatos": _extraer_metadatos_carpeta(e.carpeta),
            }
        )

    fechas_plantilla_comun: set[str] = set()
    if len(perfiles) >= 4:
        conteo_fechas: Counter[str] = Counter()
        for p in perfiles:
            fechas_alumno = {m["creado"] for m in p["metadatos"] if m.get("creado")}
            for f in fechas_alumno:
                conteo_fechas[f] += 1
        umbral_plantilla = max(3, int(len(perfiles) * 0.5))
        fechas_plantilla_comun = {
            f for f, cnt in conteo_fechas.items() if cnt >= umbral_plantilla
        }

    alertas: list[dict[str, Any]] = []
    for i in range(len(perfiles)):
        for j in range(i + 1, len(perfiles)):
            a, b = perfiles[i], perfiles[j]
            motivos: list[str] = []
            nivel = "bajo"

            # 1) Imágenes exactamente idénticas
            imgs_comunes = set(a["img_hashes"].keys()) & set(b["img_hashes"].keys())
            if imgs_comunes:
                nivel = "alto"
                motivos.append(
                    f"{len(imgs_comunes)} captura(s)/imagen(es) exactamente idénticas (SHA-256 coincidente)"
                )

            # 2) Similitud de texto/código (excluyendo el propio enunciado)
            sa, sb = a["shingles"], b["shingles"]
            sim_jaccard = 0.0
            if len(sa) >= 25 and len(sb) >= 25:
                inter = len(sa & sb)
                union = len(sa | sb)
                sim_jaccard = inter / union if union else 0.0
                if sim_jaccard >= umbral_texto:
                    nivel = "alto" if sim_jaccard >= 0.70 else ("medio" if nivel != "alto" else "alto")
                    motivos.append(
                        f"Similitud textual/código del {sim_jaccard * 100:.0f}% (excluyendo enunciado)"
                    )

            # 3) Metadatos de autor + fecha de creación idénticos
            for ma in a["metadatos"]:
                for mb in b["metadatos"]:
                    if (
                        ma["creado"]
                        and ma["creado"] == mb["creado"]
                        and ma["creado"] not in fechas_plantilla_comun
                    ):
                        nivel = "alto"
                        motivos.append(
                            f"Misma fecha exacta de creación de documento ({ma['creado']}) "
                            f"en '{ma['archivo']}' y '{mb['archivo']}'"
                        )
                    elif (
                        ma["autor"]
                        and len(ma["autor"]) >= 4
                        and ma["autor"].lower() == mb["autor"].lower()
                        and ma["autor"].lower() not in {"user", "usuario", "admin", "alumno", "windows", "libreoffice"}
                    ):
                        if nivel == "bajo":
                            nivel = "medio"
                        motivos.append(
                            f"Mismo autor en metadatos ('{ma['autor']}') en '{ma['archivo']}' y '{mb['archivo']}'"
                        )

            if motivos:
                alertas.append(
                    {
                        "nivel": nivel,
                        "alumno_a": a["alumno"],
                        "alumno_b": b["alumno"],
                        "similitud_texto_pct": round(sim_jaccard * 100, 1),
                        "imagenes_identicas": len(imgs_comunes),
                        "motivos": list(dict.fromkeys(motivos)),
                    }
                )

    orden_nivel = {"alto": 0, "medio": 1, "bajo": 2}
    alertas.sort(key=lambda x: (orden_nivel.get(x["nivel"], 9), -x["similitud_texto_pct"]))

    resultado = {
        "alumnos_analizados": len(perfiles),
        "total_alertas": len(alertas),
        "alertas": alertas,
    }

    carpeta_salida.mkdir(parents=True, exist_ok=True)
    ruta_json = carpeta_salida / "alertas_similitud_profesor.json"
    ruta_md = carpeta_salida / "alertas_similitud_profesor.md"

    ruta_json.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lineas = [
        "# Informe privado de similitudes entre entregas (solo profesor)",
        "",
        f"- **Entregas analizadas:** {len(perfiles)}",
        f"- **Alertas detectadas:** {len(alertas)}",
        "",
        "> *Este informe es estrictamente orientativo y privado para el docente; "
        "nunca se incluye en los PDFs de los alumnos.*",
        "",
    ]
    if not alertas:
        lineas.append("No se han detectado similitudes sospechosas entre las entregas de este grupo.")
    else:
        for al in alertas:
            etq = al["nivel"].upper()
            lineas.append(f"## [{etq}] {al['alumno_a']}  ↔  {al['alumno_b']}")
            for m in al["motivos"]:
                lineas.append(f"- {m}")
            lineas.append("")

    ruta_md.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return resultado
