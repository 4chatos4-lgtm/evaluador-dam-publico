"""Informes ejecutivos de grupo y Cuaderno LOMLOE acumulado por módulo (RA/CE).

Genera dos tipos de salidas privadas para el profesor:
  1. informe_grupo_profesor.html y .md dentro de cada tarea evaluada:
     - Estadísticas de clase (media, aprobados, suspensos, distribución de notas).
     - RA y CE oficiales evaluados de la Programación 2026-2027.
     - Errores y aspectos a mejorar más frecuentes en clase (para repasar en el aula).
     - Alertas privadas de similitud si las hubiera.
     - Tabla completa del grupo ordenada por nota.
  2. cuaderno_LOMLOE_<MODULO>.csv (en la carpeta del módulo):
     - Consolida todas las tareas evaluadas de ese módulo.
     - Calcula la nota media de cada alumno por cada RA (RA1..RA8) y la nota
       ponderada oficial LOMLOE según los porcentajes de la Programación 2026-2027.
"""

from __future__ import annotations

import csv
import html
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from constantes_dam import (
    guardar_resumenes_evaluacion,
    nombre_pdf_para_alumno,
    sanear_celda_csv,
)
from programaciones import (
    CATALOGO_DEFECTO,
    cargar_catalogo_programaciones,
    detectar_ras_ces_tarea,
    etiqueta_resumen_ras,
    resolver_clave_modulo,
)


def _norm_frase(texto: str) -> str:
    nfd = unicodedata.normalize("NFD", texto or "")
    sin_tildes = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", sin_tildes).strip().lower()


def _agrupar_errores_frecuentes(registros: list[dict[str, Any]], top_n: int = 6) -> list[tuple[str, int]]:
    """Agrupa aspectos a mejorar parecidos para detectar los fallos más repetidos en clase."""
    grupos: list[dict[str, Any]] = []
    for reg in registros:
        aspectos = reg.get("evaluacion", {}).get("aspectos_a_mejorar", []) or []
        for asp in aspectos:
            asp_txt = str(asp).strip()
            if len(asp_txt) < 12:
                continue
            palabras = {
                w for w in re.findall(r"[a-z0-9]{4,}", _norm_frase(asp_txt))
            }
            if not palabras:
                continue
            asignado = False
            for g in grupos:
                inter = len(palabras & g["palabras_base"])
                union = len(palabras | g["palabras_base"])
                if union and (inter / union) >= 0.35:
                    g["count"] += 1
                    asignado = True
                    break
            if not asignado:
                grupos.append({"ejemplo": asp_txt, "count": 1, "palabras_base": set(palabras)})

    grupos.sort(key=lambda x: (-x["count"], len(x["ejemplo"])))
    return [(g["ejemplo"], g["count"]) for g in grupos[:top_n]]


def generar_informe_grupo(
    carpeta_salida: Path,
    modulo: str,
    titulo_ejercicio: str,
    registros: list[dict[str, Any]],
    vinculo_curricular: dict[str, Any] | None = None,
    resultado_similitudes: dict[str, Any] | None = None,
) -> tuple[Path, Path]:
    """Genera informe_grupo_profesor.html e informe_grupo_profesor.md."""
    carpeta_salida.mkdir(parents=True, exist_ok=True)
    notas = [float(r.get("calificacion_final", 0.0)) for r in registros]
    notas_10 = [
        (float(r.get("calificacion_final", 0.0)) / (float(r.get("calificacion_maxima", 10.0) or 10.0)) * 10.0)
        for r in registros
    ]
    nota_max_ref = float(registros[0].get("calificacion_maxima", 10.0) or 10.0) if registros else 10.0
    escala_txt = "10" if abs(nota_max_ref - 10.0) < 0.01 else f"{nota_max_ref:g}"
    n = len(notas)
    media = sum(notas) / n if n else 0.0
    aprobados = sum(1 for x in notas_10 if x >= 5.0)
    suspensos = n - aprobados
    sobresalientes = sum(1 for x in notas_10 if x >= 9.0)
    tasa_aprob = (aprobados / n * 100.0) if n else 0.0

    tramos = Counter()
    for x in notas_10:
        if x < 5.0:
            tramos["Insuficiente (<5)"] += 1
        elif x < 6.0:
            tramos["Suficiente (5-5,9)"] += 1
        elif x < 7.0:
            tramos["Bien (6-6,9)"] += 1
        elif x < 9.0:
            tramos["Notable (7-8,9)"] += 1
        else:
            tramos["Sobresaliente (9-10)"] += 1

    # Media por criterio de rúbrica
    criterios_stats: dict[str, list[tuple[float, float]]] = {}
    for r in registros:
        for c in r.get("evaluacion", {}).get("criterios", []):
            criterios_stats.setdefault(c["nombre"], []).append(
                (float(c["puntuacion"]), float(c["puntuacion_maxima"]))
            )

    errores_top = _agrupar_errores_frecuentes(registros)
    etq_ras = etiqueta_resumen_ras(vinculo_curricular)
    alertas = (resultado_similitudes or {}).get("alertas", [])
    revisiones = [
        r for r in registros
        if str(r.get("estado_revision") or "").strip().upper() in ("REVISION_MANUAL", "REVISAR")
    ]
    fecha_str = datetime.now().strftime("%d/%m/%Y %H:%M")

    # --- Markdown ---
    md = [
        f"# Informe ejecutivo de clase · {titulo_ejercicio}",
        "",
        f"- **Módulo:** {modulo}",
        f"- **Fecha:** {fecha_str}",
        f"- **Resultados de Aprendizaje (2026-2027):** {etq_ras or 'No vinculados'}",
        f"- **Alumnos evaluados:** {n} | **Media:** {media:.2f}/{escala_txt} | "
        f"**Aprobados:** {aprobados} ({tasa_aprob:.0f}%) | **Suspensos:** {suspensos}",
        "",
    ]
    if revisiones:
        md.append(f"## Alumnos marcados para revisión docente ({len(revisiones)})")
        for rv in revisiones:
            est = str(rv.get("estado_revision") or "").upper()
            mot = str(rv.get("motivo_revision") or "Revisar entrega y calificación")
            md.append(
                f"- **[{est}] {rv['nombre_alumno']} ({float(rv.get('calificacion_final', 0.0)):.2f}/{escala_txt})**: {mot}"
            )
        md.append("")
    md.append("## Fallos más repetidos en clase (para repasar en el aula)")
    if errores_top:
        for txt, cnt in errores_top:
            md.append(f"- **({cnt} alumno/s):** {txt}")
    else:
        md.append("- No se han repetido errores significativos.")

    if vinculo_curricular and vinculo_curricular.get("ras"):
        md.extend(["", "## Vinculación con la Programación 2026-2027"])
        for ra in vinculo_curricular["ras"]:
            md.append(f"- **{ra['id']} ({ra['peso_pct']}%)**: {ra['descripcion']}")
            for ce in ra.get("criterios", []):
                md.append(f"  - `{ra['id']}.{ce['letra']}`: {ce['descripcion']}")

    if alertas:
        md.extend(["", f"## Alertas privadas de similitud ({len(alertas)})"])
        for al in alertas:
            nivel_md = str(al.get("nivel", "")).upper()
            md.append(
                f"- **[{nivel_md}] {al['alumno_a']} ↔ {al['alumno_b']}**: "
                + "; ".join(al["motivos"])
            )

    md.extend(["", "## Calificaciones del grupo", "", "| Alumno | Nota | Valoración |", "|---|---:|---|"])
    for r in sorted(registros, key=lambda x: -float(x.get("calificacion_final", 0.0))):
        md.append(
            f"| {r['nombre_alumno']} | {float(r['calificacion_final']):.2f} | {r.get('calificacion_cualitativa', '')} |"
        )

    ruta_md = carpeta_salida / "informe_grupo_profesor.md"
    ruta_md.write_text("\n".join(md) + "\n", encoding="utf-8")

    # --- HTML profesional imprimible ---
    revisiones_html = ""
    if revisiones:
        rev_li = []
        for rv in revisiones:
            est = str(rv.get("estado_revision") or "").upper()
            cls_rev = "alerta-alto" if est == "REVISION_MANUAL" else "alerta-medio"
            mot = str(rv.get("motivo_revision") or "Revisar entrega y calificación")
            rev_li.append(
                f"<li class='{cls_rev}'><strong>[{html.escape(est)}] "
                f"{html.escape(str(rv['nombre_alumno']))} ({float(rv.get('calificacion_final', 0.0)):.2f})</strong>: "
                f"{html.escape(mot)}</li>"
            )
        revisiones_html = (
            f"<h2>Alumnos marcados para revisión docente ({len(revisiones)})</h2>"
            f"<ul class='alertas'>{''.join(rev_li)}</ul>"
        )

    filas_html = []
    for r in sorted(registros, key=lambda x: -float(x.get("calificacion_final", 0.0))):
        nota_v = float(r.get("calificacion_final", 0.0))
        max_v = float(r.get("calificacion_maxima", 10.0) or 10.0)
        nota_10 = (nota_v / max_v * 10.0) if max_v > 0 else 0.0
        clase = "ok" if nota_10 >= 7.0 else ("mid" if nota_10 >= 5.0 else "bad")
        est_rev = str(r.get("estado_revision") or "").strip().upper()
        badge_rev = ""
        if est_rev == "REVISION_MANUAL":
            badge_rev = " <span class='badge-rev-manual'>REVISIÓN MANUAL</span>"
        elif est_rev == "REVISAR":
            badge_rev = " <span class='badge'>REVISAR</span>"
        resumen_c = html.escape(str(r.get("evaluacion", {}).get("resumen_general", ""))[:220])
        filas_html.append(
            f"<tr><td><strong>{html.escape(str(r['nombre_alumno']))}</strong>{badge_rev}</td>"
            f"<td class='num {clase}'>{nota_v:.2f}</td>"
            f"<td>{html.escape(str(r.get('calificacion_cualitativa', '')))}</td>"
            f"<td class='small'>{resumen_c}</td></tr>"
        )

    errores_html = "".join(
        f"<li><span class='badge'>{cnt} alumno/s</span> {html.escape(txt)}</li>"
        for txt, cnt in errores_top
    ) or "<li>Sin errores repetidos destacables.</li>"

    ras_html = ""
    if vinculo_curricular and vinculo_curricular.get("ras"):
        items_ra = []
        for ra in vinculo_curricular["ras"]:
            ces_li = "".join(
                f"<li><code>{html.escape(str(ra['id']))}.{html.escape(str(ce['letra']))}</code> "
                f"({html.escape(str(ce['peso_pct']))}%) — {html.escape(str(ce['descripcion']))}</li>"
                for ce in ra.get("criterios", [])
            )
            items_ra.append(
                f"<div class='ra-box'><strong>{html.escape(str(ra['id']))} "
                f"({html.escape(str(ra['peso_pct']))}% del módulo)</strong>: "
                f"{html.escape(str(ra['descripcion']))}<ul>{ces_li}</ul></div>"
            )
        ras_html = f"<h2>Vinculación curricular (Programación 2026-2027)</h2>{''.join(items_ra)}"

    alertas_html = ""
    if alertas:
        niveles_validos = {"alto", "medio", "bajo"}
        al_items: list[str] = []
        for al in alertas:
            nivel_raw = str(al.get("nivel", "")).strip().lower()
            nivel_css = nivel_raw if nivel_raw in niveles_validos else "medio"
            nivel_txt = html.escape(str(al.get("nivel", "")).upper())
            motivos_txt = html.escape("; ".join(str(m) for m in al.get("motivos", [])))
            al_items.append(
                f"<li class='alerta-{nivel_css}'><strong>[{nivel_txt}] "
                f"{html.escape(str(al.get('alumno_a', '')))} &harr; {html.escape(str(al.get('alumno_b', '')))}</strong>: "
                f"{motivos_txt}</li>"
            )
        alertas_html = f"<h2>Alertas privadas de similitud ({len(alertas)})</h2><ul class='alertas'>{''.join(al_items)}</ul>"

    criterios_html = ""
    if criterios_stats:
        c_rows = []
        for cname, vals in criterios_stats.items():
            m_obt = sum(v[0] for v in vals) / len(vals)
            m_max = vals[0][1] if vals else 1.0
            pct = (m_obt / m_max * 100.0) if m_max > 0 else 0.0
            c_rows.append(
                f"<tr><td>{html.escape(cname)}</td><td class='num'>{m_obt:.2f} / {m_max:.2f}</td>"
                f"<td><div class='bar'><div style='width:{min(100, pct):.0f}%'></div></div> {pct:.0f}%</td></tr>"
            )
        criterios_html = (
            "<h2>Rendimiento medio por criterio de rúbrica</h2>"
            "<table><thead><tr><th scope='col'>Criterio</th><th scope='col'>Media</th><th scope='col'>Logro</th></tr></thead>"
            f"<tbody>{''.join(c_rows)}</tbody></table>"
        )

    doc_html = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Informe de clase · {html.escape(titulo_ejercicio)}</title>
<style>
  .skip-link {{ position: absolute; left: -9999px; top: 0; background: #173866; color: #fff; padding: 8px 14px; font-weight: 700; text-decoration: none; z-index: 1000; }}
  .skip-link:focus {{ left: 0; }}
  :focus-visible {{ outline: 3px solid #2563eb; outline-offset: 2px; }}
  @media (prefers-reduced-motion: reduce) {{ *, *::before, *::after {{ transition: none !important; animation: none !important; }} }}
  body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #1f2937; margin: 28px; background: #f8fafc; }}
  .wrap {{ max-width: 1050px; margin: auto; background: #fff; padding: 28px 34px; border-radius: 10px; box-shadow: 0 2px 12px rgba(0,0,0,.07); }}
  h1 {{ color: #173866; margin: 0 0 6px; font-size: 22px; }}
  h2 {{ color: #173866; margin-top: 26px; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px; font-size: 16px; }}
  .meta {{ color: #475569; font-size: 13px; margin-bottom: 18px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 16px 0; }}
  .kpi {{ background: #f1f5f9; border-left: 4px solid #2563eb; padding: 12px 14px; border-radius: 6px; }}
  .kpi .v {{ font-size: 22px; font-weight: 700; color: #0f172a; }}
  .kpi .l {{ font-size: 12px; color: #475569; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }}
  th {{ background: #173866; color: #fff; text-align: left; padding: 8px 10px; }}
  td {{ border-bottom: 1px solid #e2e8f0; padding: 8px 10px; vertical-align: top; }}
  td.num {{ text-align: right; font-weight: 700; white-space: nowrap; }}
  td.ok {{ color: #15803d; }} td.mid {{ color: #b45309; }} td.bad {{ color: #b91c1c; }}
  td.small {{ font-size: 12px; color: #475569; }}
  .badge {{ background: #fef3c7; color: #92400e; padding: 2px 7px; border-radius: 99px; font-size: 11px; font-weight: 700; margin-right: 6px; }}
  .badge-rev-manual {{ background: #fee2e2; color: #991b1b; padding: 2px 7px; border-radius: 99px; font-size: 11px; font-weight: 700; margin-left: 6px; }}
  .ra-box {{ background: #eff6ff; border-left: 4px solid #1d4ed8; padding: 10px 14px; margin: 8px 0; border-radius: 5px; font-size: 13px; }}
  .ra-box ul {{ margin: 6px 0 0 18px; }}
  .bar {{ display: inline-block; width: 110px; height: 10px; background: #e2e8f0; border-radius: 5px; overflow: hidden; vertical-align: middle; margin-right: 6px; }}
  .bar > div {{ height: 100%; background: #2563eb; }}
  ul.alertas li {{ padding: 6px 10px; margin: 4px 0; border-radius: 5px; list-style: none; }}
  .alerta-alto {{ background: #fee2e2; color: #991b1b; }}
  .alerta-medio {{ background: #fef3c7; color: #92400e; }}
  .alerta-bajo {{ background: #e0f2fe; color: #075985; }}
</style>
</head>
<body>
<a class="skip-link" href="#contenido-principal">Ir al contenido principal</a>
<main id="contenido-principal" class="wrap">
  <header>
    <h1>Informe ejecutivo de clase · {html.escape(str(titulo_ejercicio))}</h1>
    <div class="meta">{html.escape(str(modulo))} · Generado el {html.escape(str(fecha_str))} · RAs: <strong>{html.escape(str(etq_ras or 'No vinculados'))}</strong></div>
  </header>
  <div class="kpis">
    <div class="kpi"><div class="v">{n}</div><div class="l">Alumnos evaluados</div></div>
    <div class="kpi"><div class="v">{media:.2f} / {html.escape(str(escala_txt))}</div><div class="l">Nota media del grupo</div></div>
    <div class="kpi"><div class="v">{aprobados} ({tasa_aprob:.0f}%)</div><div class="l">Aprobados ({sobresalientes} sobresalientes)</div></div>
    <div class="kpi"><div class="v">{suspensos}</div><div class="l">Suspensos</div></div>
  </div>
  {revisiones_html}
  {ras_html}
  <h2>Fallos más repetidos en clase (repaso recomendado)</h2>
  <ul>{errores_html}</ul>
  {criterios_html}
  {alertas_html}
  <h2>Listado de calificaciones</h2>
  <table>
    <thead><tr><th scope="col">Alumno/a</th><th scope="col">Nota</th><th scope="col">Valoración</th><th scope="col">Resumen</th></tr></thead>
    <tbody>{''.join(filas_html)}</tbody>
  </table>
</main>
</body>
</html>
"""
    ruta_html = carpeta_salida / "informe_grupo_profesor.html"
    ruta_html.write_text(doc_html, encoding="utf-8")
    return ruta_html, ruta_md


def actualizar_cuaderno_lomloe_modulo(
    carpeta_modulo: Path,
    clave_modulo: str,
    ruta_catalogo: Path = CATALOGO_DEFECTO,
) -> Path | None:
    """Consolida todas las tareas evaluadas de un módulo en cuaderno_LOMLOE_<MODULO>.csv."""
    clave = resolver_clave_modulo(clave_modulo) or clave_modulo.strip().lower()
    catalogo = cargar_catalogo_programaciones(ruta_catalogo)
    prog = catalogo.get("modulos", {}).get(clave, {})
    ras_prog: list[dict[str, Any]] = prog.get("ras", [])

    # Buscar todos los resumen_evaluaciones.json bajo carpeta_modulo
    jsons = sorted(carpeta_modulo.glob("*/informes_evaluacion/resumen_evaluaciones.json"))
    if not jsons:
        # También soportar si carpeta_modulo es ya el padre directo de informes_evaluacion
        candidato = carpeta_modulo / "informes_evaluacion" / "resumen_evaluaciones.json"
        if candidato.is_file():
            jsons = [candidato]
    if not jsons:
        return None

    tareas_cols: list[str] = []
    notas_alumno_tarea: dict[str, dict[str, float]] = {}
    notas_alumno_ra: dict[str, dict[str, list[float]]] = {}

    for jpath in jsons:
        try:
            regs = json.loads(jpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(regs, list) or not regs:
            continue
        nombre_tarea = jpath.parent.parent.name
        tareas_cols.append(nombre_tarea)

        # Fallback curricular para tareas evaluadas antes de activar ras_ids en resumen_evaluaciones.json
        ras_ids_fallback: list[str] = []
        if any(not (isinstance(r, dict) and r.get("ras_ids")) for r in regs):
            titulo_t = str(regs[0].get("titulo_ejercicio") or nombre_tarea) if isinstance(regs[0], dict) else nombre_tarea
            ruta_enun = jpath.parent.parent / "enunciado.md"
            enun_txt = ""
            if ruta_enun.is_file():
                try:
                    enun_txt = ruta_enun.read_text(encoding="utf-8", errors="replace")[:20000]
                except OSError:
                    enun_txt = ""
            vinc_fb = detectar_ras_ces_tarea(
                modulo_o_clave=clave,
                titulo=titulo_t,
                enunciado=enun_txt,
                ruta_catalogo=ruta_catalogo,
            )
            if vinc_fb and vinc_fb.get("ras"):
                ras_ids_fallback = [str(ra["id"]).upper() for ra in vinc_fb["ras"] if ra.get("id")]

        conteo_tarea = Counter(
            str(r.get("nombre_alumno", "")).strip().lower()
            for r in regs
            if str(r.get("nombre_alumno", "")).strip()
        )
        for idx_r, r in enumerate(regs, start=1):
            alumno_base = str(r.get("nombre_alumno", "")).strip()
            if not alumno_base:
                continue
            if conteo_tarea[alumno_base.lower()] > 1:
                carp = str(r.get("carpeta_alumno", ""))
                m_id = re.search(r"_(\d+)_assignsubmission_", carp, re.IGNORECASE)
                sufijo = m_id.group(1) if m_id else str(idx_r)
                alumno = f"{alumno_base} ({sufijo})"
            else:
                alumno = alumno_base

            nota_raw = float(r.get("calificacion_final", 0.0))
            cal_max = float(r.get("calificacion_maxima", 10.0) or 10.0)
            nota = round((nota_raw / cal_max) * 10.0, 2) if (cal_max > 0 and abs(cal_max - 10.0) > 0.01) else nota_raw
            notas_alumno_tarea.setdefault(alumno, {})[nombre_tarea] = nota

            ras_ids = r.get("ras_ids") or ras_ids_fallback
            if isinstance(ras_ids, list):
                for rid in ras_ids:
                    notas_alumno_ra.setdefault(alumno, {}).setdefault(str(rid).upper(), []).append(nota)

    if not notas_alumno_tarea:
        return None

    ra_ids_orden = [r["id"] for r in ras_prog] if ras_prog else sorted(
        {rid for mapa in notas_alumno_ra.values() for rid in mapa.keys()}
    )
    pesos_ra = {r["id"]: float(r.get("peso_pct", 0.0)) for r in ras_prog}

    cabecera = ["Alumno"]
    cabecera.extend(sanear_celda_csv(t) for t in tareas_cols)
    for rid in ra_ids_orden:
        pct = pesos_ra.get(rid, 0.0)
        cabecera.append(f"{rid} ({pct:.0f}%)" if pct > 0 else rid)
    cabecera.extend(["Nota Ponderada LOMLOE (RA evaluados)", "Media Tareas"])

    ruta_cuaderno = carpeta_modulo / f"cuaderno_LOMLOE_{clave.upper()}.csv"
    with ruta_cuaderno.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(cabecera)

        for alumno in sorted(notas_alumno_tarea.keys(), key=lambda s: s.lower()):
            fila: list[str] = [sanear_celda_csv(alumno)]
            notas_t = notas_alumno_tarea[alumno]
            for t in tareas_cols:
                v = notas_t.get(t)
                fila.append(f"{v:.2f}".replace(".", ",") if v is not None else "")

            suma_pond = 0.0
            suma_pesos = 0.0
            for rid in ra_ids_orden:
                vals_ra = notas_alumno_ra.get(alumno, {}).get(rid, [])
                if vals_ra:
                    m_ra = sum(vals_ra) / len(vals_ra)
                    fila.append(f"{m_ra:.2f}".replace(".", ","))
                    w = pesos_ra.get(rid, 1.0) or 1.0
                    suma_pond += m_ra * w
                    suma_pesos += w
                else:
                    fila.append("")

            nota_lomloe = (suma_pond / suma_pesos) if suma_pesos > 0 else None
            media_t = sum(notas_t.values()) / len(notas_t) if notas_t else 0.0
            fila.append(f"{nota_lomloe:.2f}".replace(".", ",") if nota_lomloe is not None else "")
            fila.append(f"{media_t:.2f}".replace(".", ","))
            writer.writerow(fila)

    return ruta_cuaderno


def regenerar_salidas_tarea(
    carpeta_informes: Path,
    registros: list[dict[str, Any]],
) -> dict[str, Any]:
    """Guarda registros editados por el profesor y regenera PDFs, CSV, ZIP Moodle, informe y cuaderno."""
    from moodle_io import generar_zip_retroalimentacion_moodle, rellenar_csv_moodle
    from ollama_client import CriterioEvaluado, ResultadoEvaluacion
    from pdf_report import (
        etiqueta_calificacion,
        formatear_retroalimentacion_texto_plano,
        generar_informe_pdf,
        guardar_retroalimentacion_txt,
    )

    carpeta_informes.mkdir(parents=True, exist_ok=True)
    registros_ord = sorted(registros, key=lambda r: str(r.get("nombre_alumno", "")).lower())

    modulo_ref = ""
    titulo_ref = ""
    conteo_nombres = Counter(
        re.sub(r"\s+", "_", re.sub(r'[<>:"/\\|?*]+', "", str(r.get("nombre_alumno", ""))).strip()).lower()
        for r in registros_ord
    )

    for r in registros_ord:
        ev = r.get("evaluacion", {})
        criterios = [
            CriterioEvaluado(
                nombre=str(c.get("nombre", "")),
                puntuacion=round(float(c.get("puntuacion", 0.0)), 2),
                puntuacion_maxima=round(float(c.get("puntuacion_maxima", 0.0)), 2),
                comentario=str(c.get("comentario", "")).strip(),
            )
            for c in ev.get("criterios", [])
        ]
        nota_max = round(float(ev.get("calificacion_maxima", r.get("calificacion_maxima", 10.0))), 2)
        nota_final = round(
            sum(c.puntuacion for c in criterios) if criterios else float(ev.get("calificacion_final", 0.0)),
            2,
        )
        nota_final = max(0.0, min(nota_final, nota_max))
        ev["calificacion_final"] = nota_final
        ev["criterios"] = [
            {
                "nombre": c.nombre,
                "puntuacion": c.puntuacion,
                "puntuacion_maxima": c.puntuacion_maxima,
                "comentario": c.comentario,
            }
            for c in criterios
        ]
        etiqueta, _, _ = etiqueta_calificacion(nota_final, nota_max)
        r["calificacion_final"] = nota_final
        r["calificacion_maxima"] = nota_max
        r["calificacion_cualitativa"] = etiqueta.title()

        res_obj = ResultadoEvaluacion(
            calificacion_final=nota_final,
            calificacion_maxima=nota_max,
            resumen_general=str(ev.get("resumen_general", "")).strip(),
            criterios=criterios,
            puntos_fuertes=[str(x).strip() for x in ev.get("puntos_fuertes", []) if str(x).strip()],
            aspectos_a_mejorar=[str(x).strip() for x in ev.get("aspectos_a_mejorar", []) if str(x).strip()],
            recomendaciones=[str(x).strip() for x in ev.get("recomendaciones", []) if str(x).strip()],
            comentario_alumno=str(ev.get("comentario_alumno", "")).strip(),
        )

        modulo = str(r.get("modulo") or modulo_ref or "Módulo DAM")
        titulo = str(r.get("titulo_ejercicio") or titulo_ref or carpeta_informes.parent.name)
        modulo_ref, titulo_ref = modulo, titulo

        nombre_al = str(r.get("nombre_alumno", ""))
        clave_n = re.sub(r"\s+", "_", re.sub(r'[<>:"/\\|?*]+', "", nombre_al).strip()).lower()
        nombre_pdf = nombre_pdf_para_alumno(
            str(r.get("carpeta_alumno", "")),
            nombre_al,
            hay_colision=conteo_nombres[clave_n] > 1,
        )
        ruta_pdf = carpeta_informes / nombre_pdf
        r["ruta_pdf"] = str(ruta_pdf)
        try:
            fecha = datetime.fromisoformat(str(r["fecha"])) if r.get("fecha") else datetime.now()
        except ValueError:
            fecha = datetime.now()
        archivos_limpios = [a for a in r.get("archivos_evaluados", []) if not str(a).startswith("[+")]

        generar_informe_pdf(
            ruta_salida=ruta_pdf,
            nombre_alumno=nombre_al,
            modulo=modulo,
            titulo_ejercicio=titulo,
            evaluacion=res_obj,
            archivos_evaluados=archivos_limpios or ["Entrega evaluada"],
            avisos=r.get("avisos", []),
            fecha=fecha,
            ras_evaluados=str(r.get("ras_etiqueta", "")),
        )
        texto_plano_al = formatear_retroalimentacion_texto_plano(
            nombre_alumno=nombre_al,
            modulo=modulo,
            titulo_ejercicio=titulo,
            evaluacion=res_obj,
            avisos=r.get("avisos", []),
            fecha=fecha,
            incluir_cabecera=False,
        )
        guardar_retroalimentacion_txt(ruta_pdf, texto_plano_al)

    # Guardar resumen_evaluaciones.json (atómico) y resumen_calificaciones.csv (saneado)
    guardar_resumenes_evaluacion(carpeta_informes, registros_ord)

    # Regenerar ZIP Moodle
    ruta_zip, n_zip = generar_zip_retroalimentacion_moodle(carpeta_informes, registros_ord)

    # Regenerar CSV Moodle si existía hoja_calificaciones_moodle.csv en la carpeta de la tarea
    ruta_csv_moodle_out: Path | None = None
    hoja_moodle = carpeta_informes.parent / "hoja_calificaciones_moodle.csv"
    if hoja_moodle.is_file():
        ruta_csv_moodle_out, _, _ = rellenar_csv_moodle(hoja_moodle, carpeta_informes, registros_ord)

    # Regenerar informe de clase (conservando alertas de similitud previas y RAs/CEs)
    sim_prev = None
    ruta_sim = carpeta_informes / "alertas_similitud_profesor.json"
    if ruta_sim.is_file():
        try:
            sim_prev = json.loads(ruta_sim.read_text(encoding="utf-8"))
        except Exception:
            pass

    ras_manuales_reg: list[str] = []
    vistos_ras: set[str] = set()
    for reg in registros_ord:
        for rid in reg.get("ras_ids") or []:
            rid_s = str(rid).strip()
            if rid_s and rid_s not in vistos_ras:
                vistos_ras.add(rid_s)
                ras_manuales_reg.append(rid_s)

    enun_reg = ""
    ruta_enun_reg = carpeta_informes.parent / "enunciado.md"
    if not ras_manuales_reg and ruta_enun_reg.is_file():
        try:
            enun_reg = ruta_enun_reg.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            enun_reg = ""

    vinculo_reg = (
        detectar_ras_ces_tarea(
            modulo_o_clave=modulo_ref or "Módulo DAM",
            titulo=titulo_ref or carpeta_informes.parent.name,
            enunciado=enun_reg,
            ras_manuales=ras_manuales_reg or None,
        )
        if modulo_ref and (ras_manuales_reg or enun_reg)
        else None
    )

    ruta_html, _ = generar_informe_grupo(
        carpeta_salida=carpeta_informes,
        modulo=modulo_ref or "Módulo DAM",
        titulo_ejercicio=titulo_ref or carpeta_informes.parent.name,
        registros=registros_ord,
        vinculo_curricular=vinculo_reg,
        resultado_similitudes=sim_prev,
    )

    # Actualizar cuaderno LOMLOE del módulo padre si corresponde
    ruta_cuaderno = None
    clave_mod = resolver_clave_modulo(modulo_ref)
    if clave_mod and carpeta_informes.parent.parent.is_dir():
        ruta_cuaderno = actualizar_cuaderno_lomloe_modulo(carpeta_informes.parent.parent, clave_mod)

    return {
        "pdfs": len(registros_ord),
        "zip_moodle": str(ruta_zip),
        "zip_count": n_zip,
        "csv_moodle": str(ruta_csv_moodle_out) if ruta_csv_moodle_out else None,
        "informe_html": str(ruta_html),
        "cuaderno_lomloe": str(ruta_cuaderno) if ruta_cuaderno else None,
    }
