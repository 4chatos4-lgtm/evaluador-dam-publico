#!/usr/bin/env python3
"""Extractor y gestor de Programaciones Didácticas 2026-2027 (RA y CE LOMLOE).

Lee los documentos .docx oficiales de programación de cada módulo de DAM
(Tablas de Bloques/RA/CE y Tabla de Ponderación % RA/CE), genera un índice
JSON estructurado ('programaciones_dam.json') y vincula automáticamente cada
práctica o tarea con los Resultados de Aprendizaje (RA) y Criterios de
Evaluación (CE) correspondientes.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
CATALOGO_DEFECTO = BASE_DIR / "programaciones_dam.json"

NS_W = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

# Patrones para localizar cada módulo dentro de PROGRAMACIONES 2026-2027/DAM
PATRONES_MODULO_DOCX: dict[str, tuple[str, list[str]]] = {
    "si": ("Sistemas Informáticos (1º DAM)", ["sistemasinformaticos", "sistemas_informaticos"]),
    "dasp": (
        "Digitalización Aplicada a los Sectores Productivos (DASP)",
        ["digitalizacion"],
    ),
    "sasp": (
        "Sostenibilidad Aplicada al Sistema Productivo (SASP)",
        ["sostenibilidad"],
    ),
    "ipe": (
        "Itinerario Personal para la Empleabilidad I (IPE I - 1º DAM)",
        ["ipe_i_", "ipe i"],
    ),
    "ipe2": (
        "Itinerario Personal para la Empleabilidad II (IPE II - 2º DAM)",
        ["ipe_ii", "ipe ii"],
    ),
    "sge": (
        "Sistemas de Gestión Empresarial (2º DAM)",
        ["sistemasdegestionempresarial", "gestionempresarial"],
    ),
    "di": (
        "Desarrollo de Interfaces (2º DAM)",
        ["desarrollodeinterfaces", "interfaces"],
    ),
}

_STOPWORDS_ES = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al", "a",
    "en", "con", "sin", "por", "para", "sobre", "entre", "desde", "hasta", "como",
    "que", "se", "su", "sus", "es", "son", "ser", "ha", "han", "y", "o", "u", "e",
    "si", "no", "mas", "menos", "cada", "todo", "toda", "todos", "todas", "este",
    "esta", "estos", "estas", "ese", "esa", "asi", "tambien", "mediante", "segun",
    "cuando", "donde", "cual", "parte", "paso", "pasos", "practica", "ejercicio",
    "actividad", "tarea", "modulo", "curso", "dam", "alumno", "alumna", "realizar",
    "crear", "usar", "hacer", "mostrar", "comprobar", "archivo", "archivos",
}


def _norm(texto: str) -> str:
    nfd = unicodedata.normalize("NFD", texto or "")
    sin_tildes = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", sin_tildes).strip().lower()


def _tokens(texto: str) -> set[str]:
    palabras = re.findall(r"[a-z0-9]{3,}", _norm(texto))
    return {p for p in palabras if p not in _STOPWORDS_ES and not p.isdigit()}


def _leer_tablas_docx(ruta_docx: Path) -> list[list[list[str]]]:
    with zipfile.ZipFile(ruta_docx, "r") as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    tablas: list[list[list[str]]] = []
    for tbl in root.findall(".//w:tbl", NS_W):
        filas: list[list[str]] = []
        for tr in tbl.findall(".//w:tr", NS_W):
            celdas: list[str] = []
            for tc in tr.findall(".//w:tc", NS_W):
                parrafos = []
                for p in tc.findall(".//w:p", NS_W):
                    t = "".join(x.text for x in p.findall(".//w:t", NS_W) if x.text).strip()
                    if t:
                        parrafos.append(t)
                celdas.append("\n".join(parrafos))
            if any(c.strip() for c in celdas):
                filas.append(celdas)
        if filas:
            tablas.append(filas)
    return tablas


def _parsear_float(txt: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)", txt or "")
    if not m:
        return None
    return float(m.group(1).replace(",", "."))


def _extraer_ces_de_celda(texto_celda: str) -> dict[str, str]:
    """Extrae pares letra -> descripción de criterios de evaluación (a), b), a., etc.)."""
    ces: dict[str, str] = {}
    actual_letra: str | None = None
    buffer: list[str] = []

    for linea in texto_celda.splitlines():
        ln = linea.strip()
        if not ln:
            continue
        m = re.match(r"^([a-zñ])\s*[\)\.\-:]\s*(.+)$", ln, re.IGNORECASE)
        if m:
            if actual_letra and buffer:
                ces[actual_letra] = " ".join(buffer).strip()
            actual_letra = m.group(1).lower()
            buffer = [m.group(2).strip()]
        elif actual_letra:
            buffer.append(ln)

    if actual_letra and buffer:
        ces[actual_letra] = " ".join(buffer).strip()

    # Si los criterios venían en un solo párrafo separados por "a) ... b) ..."
    if not ces:
        matches = list(re.finditer(r"(?:^|\s)([a-zñ])\)\s+", texto_celda, re.IGNORECASE))
        for idx, m in enumerate(matches):
            letra = m.group(1).lower()
            inicio = m.end()
            fin = matches[idx + 1].start() if idx + 1 < len(matches) else len(texto_celda)
            desc = re.sub(r"\s+", " ", texto_celda[inicio:fin]).strip()
            if desc:
                ces[letra] = desc

    # Si Word usó lista numerada automática (<w:numPr>), cada párrafo es un CE consecutivo (a, b, c...)
    if not ces:
        lineas = [ln.strip() for ln in texto_celda.splitlines() if ln.strip()]
        letras_seq = "abcdefghijklmnopqrstuvwxyz"
        for idx, ln in enumerate(lineas):
            if idx >= len(letras_seq):
                break
            ces[letras_seq[idx]] = ln

    return ces


def parsear_programacion_docx(ruta_docx: Path, clave_modulo: str) -> dict[str, Any]:
    """Extrae RAs, CEs, unidades y porcentajes oficiales desde una programación .docx."""
    tablas = _leer_tablas_docx(ruta_docx)

    ras: dict[str, dict[str, Any]] = {}

    # 1) Buscar tabla de Bloques de Contenido | Resultado de Aprendizaje | Criterios de Evaluación
    for tabla in tablas:
        cab = _norm(" | ".join(tabla[0]))
        if "resultado de aprendizaje" in cab and "criterios de evaluacion" in cab and "%" not in cab:
            ra_actual_tbl1: str | None = None
            for idx_fila, fila in enumerate(tabla[1:], start=1):
                if len(fila) < 3:
                    continue
                bloque_txt = re.sub(r"\s+", " ", fila[0]).strip()
                ra_txt = re.sub(r"\s+", " ", fila[1]).strip()
                ce_txt = fila[2]

                m_ra = re.search(r"\bRA\s*(\d+)\b", ra_txt, re.IGNORECASE) or re.match(
                    r"^(\d+)\s*[\.\-\)]", ra_txt
                )
                if m_ra:
                    ra_num = int(m_ra.group(1))
                    ra_id = f"RA{ra_num}"
                    ra_actual_tbl1 = ra_id
                elif ra_actual_tbl1 is not None and not ra_txt:
                    ra_id = ra_actual_tbl1
                    ra_num = int(ra_id[2:])
                else:
                    ra_num = idx_fila
                    ra_id = f"RA{ra_num}"
                    ra_actual_tbl1 = ra_id
                desc_ra = re.sub(r"^(?:RA\s*\d+\s*[\.\-:]?\s*|\d+\s*[\.\-\)]\s*)", "", ra_txt, flags=re.I).strip()

                ces_map = _extraer_ces_de_celda(ce_txt)
                if ra_id not in ras:
                    ras[ra_id] = {
                        "id": ra_id,
                        "numero": ra_num,
                        "descripcion": desc_ra or ra_txt,
                        "bloque": bloque_txt[:450],
                        "peso_pct": 0.0,
                        "criterios": {},
                    }
                else:
                    if bloque_txt and bloque_txt not in ras[ra_id]["bloque"]:
                        ras[ra_id]["bloque"] = (ras[ra_id]["bloque"] + " | " + bloque_txt)[:600]
                for letra, desc_ce in ces_map.items():
                    ras[ra_id]["criterios"].setdefault(
                        letra, {"letra": letra, "descripcion": desc_ce, "peso_pct": 0.0}
                    )

    # 2) Buscar tabla de Ponderación: Resultado de aprendizaje | % Nota Final | Criterio | Peso
    for tabla in tablas:
        cab = _norm(" | ".join(tabla[0]))
        if "resultado de aprendizaje" in cab and ("nota" in cab or "peso" in cab or "%" in cab):
            ra_actual: str | None = None
            for fila in tabla[1:]:
                if len(fila) < 4:
                    continue
                col_ra = re.sub(r"\s+", " ", fila[0]).strip()
                col_pct_ra = fila[1].strip()
                col_ce = fila[2].strip()
                col_pct_ce = fila[3].strip()

                if col_ra:
                    m_ra = re.search(r"\bR\s*A\s*(\d+)\b", col_ra, re.IGNORECASE)
                    if m_ra:
                        ra_num = int(m_ra.group(1))
                        ra_actual = f"RA{ra_num}"
                        if ra_actual not in ras:
                            desc_ra = re.sub(r"^R\s*A\s*\d+\s*[\.\-:]?\s*", "", col_ra, flags=re.I).strip()
                            ras[ra_actual] = {
                                "id": ra_actual,
                                "numero": ra_num,
                                "descripcion": desc_ra or col_ra,
                                "bloque": "",
                                "peso_pct": 0.0,
                                "criterios": {},
                            }
                        pct_val = _parsear_float(col_pct_ra)
                        if pct_val is not None:
                            ras[ra_actual]["peso_pct"] = round(pct_val, 2)

                if not ra_actual or ra_actual not in ras:
                    continue

                # Caso A: múltiples letras en una celda ("a b c d" / "a, b, c") + pesos
                letras_raw = re.findall(r"\b([a-zñ])(?:\b|\))", col_ce.lower())
                if len(col_ce.strip()) > 2:
                    letras = [l for l in letras_raw if l not in {"y", "o", "e", "u"}]
                else:
                    letras = letras_raw
                pesos = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", col_pct_ce)]
                if len(letras) == 1:
                    letra = letras[0]
                    peso_ce = pesos[0] if pesos else 0.0
                    c_entry = ras[ra_actual]["criterios"].setdefault(
                        letra, {"letra": letra, "descripcion": "", "peso_pct": 0.0}
                    )
                    if peso_ce > 0:
                        c_entry["peso_pct"] = round(peso_ce, 2)
                elif len(letras) > 1:
                    for idx_l, letra in enumerate(letras):
                        peso_ce = (
                            pesos[idx_l]
                            if idx_l < len(pesos)
                            else (pesos[0] if len(pesos) == 1 else 0.0)
                        )
                        c_entry = ras[ra_actual]["criterios"].setdefault(
                            letra, {"letra": letra, "descripcion": "", "peso_pct": 0.0}
                        )
                        if peso_ce > 0:
                            c_entry["peso_pct"] = round(peso_ce, 2)

    ras_ordenados = sorted(ras.values(), key=lambda r: r["numero"])
    for r in ras_ordenados:
        r["criterios"] = [
            r["criterios"][k] for k in sorted(r["criterios"].keys())
        ]

    nombre_mod = PATRONES_MODULO_DOCX.get(clave_modulo, (clave_modulo.upper(), []))[0]
    return {
        "modulo": clave_modulo,
        "nombre_modulo": nombre_mod,
        "archivo_programacion": str(ruta_docx),
        "archivo_nombre": ruta_docx.name,
        "num_ras": len(ras_ordenados),
        "suma_pct": round(sum(r["peso_pct"] for r in ras_ordenados), 2),
        "ras": ras_ordenados,
    }


def indexar_programaciones(
    carpeta_programaciones: Path,
    ruta_salida: Path = CATALOGO_DEFECTO,
) -> dict[str, Any]:
    """Escanea PROGRAMACIONES 2026-2027/DAM y guarda el índice estructurado JSON."""
    carpeta_dam = carpeta_programaciones / "DAM"
    raiz = carpeta_dam if carpeta_dam.is_dir() else carpeta_programaciones
    archivos_docx = sorted(raiz.rglob("*.docx"))

    catalogo: dict[str, Any] = {
        "carpeta_origen": str(carpeta_programaciones),
        "modulos": {},
    }

    for clave, (_, patrones) in PATRONES_MODULO_DOCX.items():
        encontrado: Path | None = None
        for doc in archivos_docx:
            n_doc = _norm(doc.name)
            if any(p in n_doc for p in patrones):
                encontrado = doc
                break
        if encontrado is not None:
            catalogo["modulos"][clave] = parsear_programacion_docx(encontrado, clave)

    ruta_salida.parent.mkdir(parents=True, exist_ok=True)
    ruta_salida.write_text(
        json.dumps(catalogo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return catalogo


def cargar_catalogo_programaciones(ruta: Path = CATALOGO_DEFECTO) -> dict[str, Any]:
    """Carga el catálogo JSON indexado de Programaciones Didácticas LOMLOE 2026-2027.

    Args:
        ruta: Ruta al archivo ``programaciones_dam.json``.

    Returns:
        Diccionario del catálogo (o ``{"modulos": {}}`` si no existe o está dañado).
    """
    if ruta.is_file():
        try:
            return json.loads(ruta.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"modulos": {}}


def resolver_clave_modulo(nombre_o_clave: str) -> str | None:
    """Normaliza el nombre completo o abreviatura de un módulo DAM a su clave interna.

    Args:
        nombre_o_clave: Nombre del módulo o sigla (p. ej. ``"Sistemas Informáticos"`` o ``"sge"``).

    Returns:
        Clave normalizada (``si``, ``dasp``, ``sasp``, ``ipe``, ``ipe2``, ``sge``, ``di``) o ``None``.
    """
    n = _norm(nombre_o_clave)
    if n in PATRONES_MODULO_DOCX:
        return n
    if "sistemas informaticos" in n or n.startswith("si ") or "(si" in n:
        return "si"
    if "digitalizacion" in n or "dasp" in n:
        return "dasp"
    if "sostenibilidad" in n or "sasp" in n:
        return "sasp"
    if "ipe ii" in n or "empleabilidad ii" in n or "ipe2" in n:
        return "ipe2"
    if "empleabilidad" in n or "ipe" in n:
        return "ipe"
    if "gestion empresarial" in n or "sge" in n:
        return "sge"
    if "interfaces" in n or "(di" in n:
        return "di"
    return None


def detectar_ras_ces_tarea(
    modulo_o_clave: str,
    titulo: str,
    enunciado: str,
    ras_manuales: list[str] | None = None,
    ruta_catalogo: Path = CATALOGO_DEFECTO,
    max_ras: int = 2,
    max_ces_por_ra: int = 4,
) -> dict[str, Any] | None:
    """Vincula una tarea con sus RA y CE oficiales de la programación 2026-2027."""
    catalogo = cargar_catalogo_programaciones(ruta_catalogo)
    clave = resolver_clave_modulo(modulo_o_clave)
    if not clave or clave not in catalogo.get("modulos", {}):
        return None

    prog = catalogo["modulos"][clave]
    ras_prog: list[dict[str, Any]] = prog.get("ras", [])
    if not ras_prog:
        return None

    # 1) Si el profesor especificó manualmente RAs/CEs (ej. ["RA3", "RA3.c", "RA3.d"])
    if ras_manuales:
        seleccion: list[dict[str, Any]] = []
        por_id = {r["id"].upper(): r for r in ras_prog}
        agrupados: dict[str, set[str]] = {}
        for item in ras_manuales:
            m = re.match(r"^(RA\d+)(?:[\.\-:]?([a-zñ]))?$", item.strip(), re.IGNORECASE)
            if not m:
                continue
            rid = m.group(1).upper()
            if rid not in por_id:
                continue
            agrupados.setdefault(rid, set())
            if m.group(2):
                agrupados[rid].add(m.group(2).lower())
        for rid, letras in agrupados.items():
            ra = por_id[rid]
            ces = [
                c for c in ra.get("criterios", []) if (not letras or c["letra"] in letras)
            ]
            seleccion.append(
                {
                    "id": ra["id"],
                    "descripcion": ra["descripcion"],
                    "peso_pct": ra["peso_pct"],
                    "criterios": ces[:max_ces_por_ra] if not letras else ces,
                }
            )
        if seleccion:
            return {
                "modulo": clave,
                "archivo_programacion": prog.get("archivo_nombre", ""),
                "ras": seleccion,
                "metodo": "manual",
            }

    # 2) Emparejamiento automático por coincidencia léxica ponderada (título x2 + enunciado)
    toks_titulo = _tokens(titulo)
    toks_enun = _tokens(enunciado[:12000])
    toks_tarea = toks_titulo | toks_enun
    if not toks_tarea:
        return None

    puntuados: list[tuple[float, dict[str, Any], list[dict[str, Any]]]] = []
    for ra in ras_prog:
        toks_ra = _tokens(f"{ra.get('descripcion', '')} {ra.get('bloque', '')}")
        score_ra = len(toks_ra & toks_enun) + 2.0 * len(toks_ra & toks_titulo)

        ces_rank: list[tuple[float, dict[str, Any]]] = []
        for ce in ra.get("criterios", []):
            toks_ce = _tokens(ce.get("descripcion", ""))
            sc = len(toks_ce & toks_enun) + 2.0 * len(toks_ce & toks_titulo)
            if sc > 0:
                ces_rank.append((sc, ce))
        ces_rank.sort(key=lambda x: x[0], reverse=True)
        score_total = score_ra + sum(sc for sc, _ in ces_rank[:3]) * 1.3
        if score_total > 0:
            ces_top = [ce for _, ce in ces_rank[:max_ces_por_ra]]
            if not ces_top:
                ces_top = ra.get("criterios", [])[:2]
            puntuados.append((score_total, ra, ces_top))

    if not puntuados:
        return None

    puntuados.sort(key=lambda x: x[0], reverse=True)
    mejor_score = puntuados[0][0]
    seleccion_auto: list[dict[str, Any]] = []
    for sc, ra, ces_top in puntuados[:max_ras]:
        if len(seleccion_auto) > 0 and sc < mejor_score * 0.45:
            continue
        seleccion_auto.append(
            {
                "id": ra["id"],
                "descripcion": ra["descripcion"],
                "peso_pct": ra["peso_pct"],
                "criterios": ces_top,
            }
        )

    return {
        "modulo": clave,
        "archivo_programacion": prog.get("archivo_nombre", ""),
        "ras": seleccion_auto,
        "metodo": "automatico",
    }


def formatear_contexto_curricular(vinculo: dict[str, Any] | None) -> str:
    """Genera un bloque compacto con los RA y CE oficiales para inyectar en el prompt."""
    if not vinculo or not vinculo.get("ras"):
        return ""
    lineas = [
        f"PROGRAMACIÓN DIDÁCTICA 2026-2027 ({vinculo.get('archivo_programacion', '')}):",
        "Esta práctica evalúa los siguientes Resultados de Aprendizaje (RA) y Criterios de Evaluación (CE):",
    ]
    for ra in vinculo["ras"]:
        lineas.append(f"- {ra['id']} ({ra['peso_pct']}% nota módulo): {ra['descripcion']}")
        for ce in ra.get("criterios", []):
            desc = ce.get("descripcion", "")
            peso = f" [{ce['peso_pct']}%]" if ce.get("peso_pct") else ""
            lineas.append(f"    * {ra['id']}.{ce['letra']}){peso} {desc}")
    return "\n".join(lineas)


def etiqueta_resumen_ras(vinculo: dict[str, Any] | None) -> str:
    """Ej.: 'RA3 (a, b, d, f) · RA4 (a, c)' para mostrar en PDF y CSV."""
    if not vinculo or not vinculo.get("ras"):
        return ""
    partes = []
    for ra in vinculo["ras"]:
        letras = ", ".join(ce["letra"] for ce in ra.get("criterios", []))
        partes.append(f"{ra['id']} ({letras})" if letras else ra["id"])
    return " · ".join(partes)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Indexa las programaciones didácticas 2026-2027 (.docx) y consulta sus RA/CE."
    )
    parser.add_argument(
        "--carpeta",
        type=str,
        required=True,
        help="Ruta a la carpeta PROGRAMACIONES 2026-2027.",
    )
    parser.add_argument(
        "--salida",
        type=str,
        default=str(CATALOGO_DEFECTO),
        help="Ruta de salida para programaciones_dam.json.",
    )
    args = parser.parse_args()
    cat = indexar_programaciones(Path(args.carpeta), Path(args.salida))
    print(f"Programaciones indexadas en: {args.salida}")
    for k, info in cat["modulos"].items():
        print(
            f"  - {k:5s} | {info['num_ras']} RAs | suma={info['suma_pct']:5.1f}% | {info['archivo_nombre']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
