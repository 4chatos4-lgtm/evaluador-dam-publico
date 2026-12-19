#!/usr/bin/env python3
"""Generador de Situaciones de Aprendizaje (SdA) LOMLOE de Repaso y Ampliación.

Analiza los resultados reales de las tareas evaluadas (`resumen_evaluaciones.json`),
vincula los RA y CE oficiales de las Programaciones 2026-2027 (`programaciones_dam.json`)
y genera para cada ejercicio una SdA completa de Repaso (Itinerario A) y Ampliación
(Itinerario B) en:
  - Word editable (.docx válido OOXML, 100% biblioteca estándar Python)
  - Markdown (.md)
  - Rúbrica JSON (.json) lista para evaluar las entregas de la SdA con `evaluador.py`

Uso:
  python generador_sda.py --moodle-dir <evaluaciones_moodle> --salida <SdAs_Repaso_Ampliacion>
  python generador_sda.py --tarea <carpeta_tarea> --salida <carpeta_destino>
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from programaciones import (
    CATALOGO_DEFECTO,
    detectar_ras_ces_tarea,
    etiqueta_resumen_ras,
    resolver_clave_modulo,
)

BASE_DIR = Path(__file__).resolve().parent
CENTRO_DEFECTO = os.environ.get("EVALUADOR_DAM_CENTRO", "Centro Educativo (FP · DAM)")
CURSO_ESCOLAR = "2026-2027"


@dataclass
class ActividadSdA:
    """Representa una actividad concreta de repaso o ampliación dentro de una SdA."""

    titulo: str
    objetivo: str
    enunciado: str
    pasos: list[str]
    codigo_apoyo: str = ""
    entregable: str = ""


@dataclass
class CriterioRubricaSdA:
    """Criterio de evaluación ponderado asociado a CEs LOMLOE dentro de una SdA."""

    nombre: str
    peso: float
    ce_asociados: str
    descripcion: str
    niveles: dict[str, str] = field(default_factory=dict)


@dataclass
class DatosSdA:
    """Estructura completa de una Situación de Aprendizaje LOMLOE (metodología Bandura)."""

    clave: str
    modulo_codigo: str
    modulo_nombre: str
    curso: str
    titulo_ejercicio_origen: str
    titulo_sda: str
    duracion: str
    prioridad: str
    num_alumnos: int
    media: float
    aprobados: int
    suspensos: int
    criterios_origen_logro: list[tuple[str, float]]
    fallos_detectados: list[str]
    ras_vinculados: list[dict[str, Any]]
    ras_etiqueta: str
    contexto_reto: str
    justificacion: str
    itinerario_repaso: list[ActividadSdA]
    itinerario_ampliacion: list[ActividadSdA]
    secuenciacion_sesiones: list[tuple[str, str, str]]
    metodologia_dua: list[str]
    evidencias_exigibles: list[str]
    rubrica: list[CriterioRubricaSdA]
    preguntas_orales: list[str]
    carpeta_origen: str = ""
    fecha_generacion: str = ""


def _slug(texto: str, max_len: int = 64) -> str:
    nfd = unicodedata.normalize("NFD", texto or "")
    sin_tildes = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    limpio = re.sub(r"[^A-Za-z0-9]+", "_", sin_tildes).strip("_")
    return (limpio[:max_len].rstrip("_") or "SdA")


def _curso_desde_modulo(modulo_codigo: str, modulo_nombre: str) -> str:
    low = f"{modulo_codigo} {modulo_nombre}".lower()
    if any(k in low for k in ("2º", "2o", "sge", "interfaces", "di ", "ipe2", "ipe ii")):
        return "2º CFGS Desarrollo de Aplicaciones Multiplataforma (DAM)"
    return "1º CFGS Desarrollo de Aplicaciones Multiplataforma (DAM)"


def _prioridad_grupo(media: float, suspensos: int, num_alumnos: int) -> str:
    ratio_susp = (suspensos / num_alumnos) if num_alumnos else 0.0
    if media < 6.5 or ratio_susp >= 0.25 or suspensos >= 3:
        return "ALTA (refuerzo prioritario)"
    if media < 8.2 or suspensos >= 1:
        return "MEDIA (consolidación y nivelación)"
    return "ESTÁNDAR (foco en ampliación y rigor técnico)"


def analizar_tarea_evaluada(
    carpeta_tarea: Path,
    modulo_hint: str = "",
    catalogo_path: Path = CATALOGO_DEFECTO,
) -> dict[str, Any]:
    """Extrae métricas reales, criterios débiles, fallos frecuentes y RAs/CEs de una tarea evaluada."""
    inf_dir = carpeta_tarea / "informes_evaluacion"
    if not inf_dir.is_dir() and (carpeta_tarea / "resumen_evaluaciones.json").is_file():
        inf_dir = carpeta_tarea
        carpeta_tarea = carpeta_tarea.parent

    rjson = inf_dir / "resumen_evaluaciones.json"
    if not rjson.is_file():
        raise FileNotFoundError(f"No se encontró resumen_evaluaciones.json en {inf_dir}")

    regs = json.loads(rjson.read_text(encoding="utf-8"))
    if not isinstance(regs, list) or not regs:
        raise ValueError(f"resumen_evaluaciones.json está vacío en {inf_dir}")

    notas = [float(r.get("calificacion_final", 0.0) or 0.0) for r in regs]
    media = round(sum(notas) / len(notas), 2)
    aprobados = sum(1 for n in notas if n >= 5.0)
    suspensos = len(notas) - aprobados

    modulo_nombre = str(regs[0].get("modulo") or modulo_hint or carpeta_tarea.parent.name)
    titulo_ej = str(regs[0].get("titulo_ejercicio") or carpeta_tarea.name)
    mod_code = (
        resolver_clave_modulo(modulo_hint)
        or resolver_clave_modulo(modulo_nombre)
        or resolver_clave_modulo(carpeta_tarea.parent.name)
        or (modulo_hint or carpeta_tarea.parent.name).lower()
    )

    enunciado_txt = ""
    for cand in (carpeta_tarea / "enunciado.md", carpeta_tarea / "evaluador" / "enunciado_mortadelo_filemon.md"):
        if cand.is_file():
            enunciado_txt = cand.read_text(encoding="utf-8", errors="replace")[:8000]
            break

    # Logro medio por criterio
    crit_acum: dict[str, list[float]] = {}
    mejoras_cnt: Counter[str] = Counter()
    for r in regs:
        ev = r.get("evaluacion", {}) or {}
        for c in ev.get("criterios", []) or []:
            cn = str(c.get("nombre", "")).strip()
            pmax = float(c.get("puntuacion_maxima", 0.0) or 0.0)
            p = float(c.get("puntuacion", 0.0) or 0.0)
            if cn and pmax > 0:
                crit_acum.setdefault(cn, []).append((p / pmax) * 100.0)
        for m in ev.get("aspectos_a_mejorar", []) or []:
            ms = re.sub(r"\s+", " ", str(m)).strip()
            low = ms.lower()
            if ms and not any(
                k in low
                for k in (
                    "no hay aspectos",
                    "no se observan aspectos",
                    "no se han detectado errores",
                    "ninguno",
                )
            ):
                mejoras_cnt[ms] += 1

    criterios_logro = sorted(
        [(cn, round(sum(vals) / len(vals), 1)) for cn, vals in crit_acum.items()],
        key=lambda x: x[1],
    )

    # Vincular con RAs/CEs oficiales 2026-2027
    ras_prev = next((r.get("ras_ids") for r in regs if r.get("ras_ids")), None)
    vinc = detectar_ras_ces_tarea(
        modulo_o_clave=mod_code,
        titulo=titulo_ej,
        enunciado=enunciado_txt,
        ras_manuales=ras_prev if isinstance(ras_prev, list) else None,
        ruta_catalogo=catalogo_path,
    )
    ras_lista = vinc.get("ras", []) if isinstance(vinc, dict) else []
    ras_etq = etiqueta_resumen_ras(vinc) if vinc else str(regs[0].get("ras_etiqueta") or "")

    return {
        "carpeta_tarea": str(carpeta_tarea),
        "nombre_carpeta": carpeta_tarea.name,
        "modulo_codigo": mod_code.upper(),
        "modulo_nombre": modulo_nombre,
        "curso": _curso_desde_modulo(mod_code, modulo_nombre),
        "titulo_ejercicio": titulo_ej,
        "num_alumnos": len(regs),
        "media": media,
        "aprobados": aprobados,
        "suspensos": suspensos,
        "prioridad": _prioridad_grupo(media, suspensos, len(regs)),
        "criterios_logro": criterios_logro,
        "fallos_brutos": [m for m, _ in mejoras_cnt.most_common(8)],
        "ras_vinculados": ras_lista,
        "ras_etiqueta": ras_etq,
    }


def construir_sda_generica(diag: dict[str, Any]) -> DatosSdA:
    """Genera una SdA estructurada automáticamente para cualquier tarea futura sin plantilla específica."""
    titulo = diag["titulo_ejercicio"]
    mod = diag["modulo_codigo"]
    fallos = diag["fallos_brutos"][:5] or [
        "Consolidar la justificación técnica de las decisiones tomadas.",
        "Verificar la entrega completa antes del envío final.",
    ]
    criterio_debil = diag["criterios_logro"][0][0] if diag["criterios_logro"] else "Aplicación técnica y evidencias"
    ras_lista = diag["ras_vinculados"]
    ce_codigos = []
    for ra in ras_lista:
        rid = ra.get("id", "")
        for ce in ra.get("criterios", [])[:3]:
            ce_codigos.append(f"{rid}.{ce.get('letra', '')}")
    ce_str = ", ".join(ce_codigos[:4]) or (diag["ras_etiqueta"] or "RA/CE del módulo")

    just = (
        f"En '{titulo}' se han corregido {diag['num_alumnos']} entregas "
        f"(media {diag['media']:.2f}/10; {diag['aprobados']} aprobados y {diag['suspensos']} suspensos). "
        f"El criterio con menos acierto ha sido '{criterio_debil}'. "
        "Esta SdA plantea dos bloques de trabajo (repaso guiado y ampliación) basados en el aprendizaje por "
        "modelado de Bandura para corregir los fallos concretos vistos en clase."
    )

    repaso = [
        ActividadSdA(
            titulo="Actividad A1 · Corrección guiada de los fallos vistos en clase",
            objetivo=f"Corregir de forma práctica los errores detectados en '{criterio_debil}'.",
            enunciado=(
                f"Tras observar el ejemplo resuelto en clase por el profesor, abre tu entrega de '{titulo}' "
                "y corrige paso a paso las partes que fallaron o quedaron sin hacer."
            ),
            pasos=[
                "Observa en el proyector cómo se localiza y corrige un fallo real del ejercicio (modelado).",
                "Anota en 3-4 puntos qué comprobación debes repetir en tu equipo (retención).",
                "Aplica la corrección en tu entrega, comprueba que funciona sin errores (reproducción) y anota en 4-5 líneas qué fallaba.",
            ],
            entregable="Entrega corregida + nota breve (4-5 líneas) explicando qué fallaba y cómo se arregló.",
        ),
        ActividadSdA(
            titulo="Actividad A2 · Comprobación final antes de subir a Moodle",
            objetivo="Revisar nombres de archivos, requisitos y pruebas antes de cerrar la entrega.",
            enunciado="Repasa tu entrega corregida con la lista de comprobación y verifica cada punto del enunciado.",
            pasos=[
                "Comprueba que están todos los archivos y apartados pedidos en el enunciado.",
                "Verifica que las pruebas o capturas corresponden a tu última versión.",
                "Ejecuta una comprobación completa desde cero para confirmar que no faltan dependencias ni archivos.",
            ],
            entregable="Entrega verificada lista para evaluación.",
        ),
    ]

    ampliacion = [
        ActividadSdA(
            titulo=f"Actividad B1 · Variante ampliada sobre '{titulo}'",
            objetivo="Aplicar lo aprendido a un caso con requisitos adicionales y comprobación de errores.",
            enunciado=(
                f"Partiendo de tu solución funcional de '{titulo}', añade control de dos casos de error "
                "o una mejora técnica concreta no pedida en la práctica inicial."
            ),
            pasos=[
                "Elige dos casos de error habituales que podrían romper la práctica original.",
                "Implementa la solución, pruébala y deja constancia de los comandos o cambios hechos.",
                "Muestra el resultado a un compañero en el puesto y explícale en 1 minuto cómo lo resolviste (refuerzo vicario).",
            ],
            entregable="Versión ampliada operativa + lista breve de pruebas realizadas.",
        )
    ]

    rubrica = [
        CriterioRubricaSdA(
            nombre="Subsanación técnica de fallos o desarrollo de la ampliación",
            peso=4.0,
            ce_asociados=ce_str,
            descripcion="Resolución técnica rigurosa del itinerario asignado sin errores funcionales.",
            niveles={
                "Excelente (3,5-4,0)": "Corrige todos los fallos o completa la ampliación con pleno rigor técnico.",
                "Adecuado (2,5-3,25)": "Resuelve la mayoría de los requisitos con algún detalle menor pendiente.",
                "En proceso (1,5-2,25)": "Avanza parcialmente pero persisten fallos clave del ejercicio original.",
                "Insuficiente (0-1,25)": "No corrige los errores detectados ni aporta solución operativa.",
            },
        ),
        CriterioRubricaSdA(
            nombre="Verificación práctica y pruebas reproducibles",
            peso=2.5,
            ce_asociados=ce_str,
            descripcion="Aporta pruebas reales y coherentes que demuestran el funcionamiento efectivo.",
            niveles={
                "Excelente (2,25-2,5)": "Todas las pruebas son reales, completas y verifican casos normales y de error.",
                "Adecuado (1,5-2,0)": "Pruebas reales suficientes, aunque falta algún caso de comprobación.",
                "En proceso (1,0-1,25)": "Evidencias parciales o poco claras.",
                "Insuficiente (0-0,75)": "Sin evidencias reales de ejecución o pruebas inconsistentes.",
            },
        ),
        CriterioRubricaSdA(
            nombre="Explicación técnica propia y trazabilidad",
            peso=2.0,
            ce_asociados=ce_str,
            descripcion="Explica con palabras propias las causas de los fallos y las decisiones adoptadas.",
            niveles={
                "Excelente (1,75-2,0)": "Explicación clara, concisa, personal y técnicamente precisa.",
                "Adecuado (1,25-1,5)": "Explicación correcta aunque algo escueta en el porqué técnico.",
                "En proceso (0,75-1,0)": "Descripción superficial o puramente enumerativa.",
                "Insuficiente (0-0,5)": "Sin explicaciones propias o texto claramente ajeno sin comprensión.",
            },
        ),
        CriterioRubricaSdA(
            nombre="Defensa oral / comprobación de autoría en aula",
            peso=1.5,
            ce_asociados=ce_str,
            descripcion="Demuestra dominio real respondiendo preguntas breves sobre su propia entrega.",
            niveles={
                "Excelente (1,25-1,5)": "Responde con soltura y precisión a las 3 preguntas de verificación.",
                "Adecuado (0,75-1,0)": "Responde correctamente con ligera orientación del profesor.",
                "En proceso (0,5)": "Duda en aspectos básicos de lo que ha entregado.",
                "Insuficiente (0-0,25)": "No sabe explicar el funcionamiento de su propia entrega.",
            },
        ),
    ]

    return DatosSdA(
        clave=_slug(f"{mod}_{titulo}"),
        modulo_codigo=mod,
        modulo_nombre=diag["modulo_nombre"],
        curso=diag["curso"],
        titulo_ejercicio_origen=titulo,
        titulo_sda=f"SdA de Repaso y Ampliación: {titulo}",
        duracion="2 sesiones (110 min) + trabajo autónomo breve",
        prioridad=diag["prioridad"],
        num_alumnos=diag["num_alumnos"],
        media=diag["media"],
        aprobados=diag["aprobados"],
        suspensos=diag["suspensos"],
        criterios_origen_logro=diag["criterios_logro"],
        fallos_detectados=fallos,
        ras_vinculados=ras_lista,
        ras_etiqueta=diag["ras_etiqueta"],
        contexto_reto=(
            f"Tras revisar las entregas de '{titulo}', se han repetido fallos concretos que conviene dejar resueltos "
            "antes de avanzar de unidad. Quienes tuvieron fallos los corrigen reproduciendo el modelo trabajado en clase "
            "(Itinerario A) y quienes ya resolvieron bien la base abordan una variante más completa (Itinerario B)."
        ),
        justificacion=just,
        itinerario_repaso=repaso,
        itinerario_ampliacion=ampliacion,
        secuenciacion_sesiones=[
            ("Sesión 1 (55 min)", "Atención y modelado en vivo por el profesor sobre un fallo real (15 min) + retención en guía corta (5 min) + reproducción guiada en el puesto A/B (35 min).", "Proyector + puesto de trabajo individual."),
            ("Sesión 2 (55 min)", "Reproducción autónoma y ajuste con apoyo de pares (30 min) + modelado entre iguales / refuerzo vicario y comprobación breve de autoría en el puesto (25 min).", "Parejas de apoyo + preguntas orales."),
        ],
        metodologia_dua=[
            "Metodología principal basada en la Teoría del Aprendizaje Social de Albert Bandura: modelado en vivo (atención), esquema corto de pasos (retención), práctica guiada en el puesto (reproducción) y refuerzo vicario/autoeficacia (motivación).",
            "Modelado entre iguales: un alumno que resolvió bien un apartado muestra en el proyector cómo lo hizo en 3 minutos para reforzar la autoeficacia del resto del grupo.",
            "Doble itinerario (Repaso A / Ampliación B) y verificación oral corta en el puesto para comprobar comprensión real.",
        ],
        evidencias_exigibles=[
            "Entrega práctica corregida o ampliada en Moodle.",
            "Breve explicación propia (sin formato recargado ni texto generado por IA) de los cambios realizados.",
            "Respuesta a la comprobación oral rápida en el aula.",
        ],
        rubrica=rubrica,
        preguntas_orales=[
            f"¿Cuál fue el error principal detectado en tu entrega anterior de '{titulo}' y cómo comprobaste que ya está resuelto?",
            "Si tuvieras que repetir este paso en otro equipo o con datos distintos, ¿qué parámetro o archivo cambiarías primero?",
            "Explícame brevemente con tus palabras qué hace la parte clave que has corregido o ampliado.",
        ],
        carpeta_origen=diag["carpeta_tarea"],
        fecha_generacion=datetime.now().strftime("%d/%m/%Y"),
    )


def construir_sda_desde_catalogo(
    carpeta_tarea: Path,
    modulo_hint: str = "",
    catalogo_path: Path = CATALOGO_DEFECTO,
) -> DatosSdA:
    """Combina métricas reales de disco + RAs/CEs oficiales con el diseño didáctico a medida (si existe)."""
    diag = analizar_tarea_evaluada(carpeta_tarea, modulo_hint=modulo_hint, catalogo_path=catalogo_path)
    try:
        from sdas_catalogo_2026 import obtener_plantilla_sda_especifica
    except Exception:
        obtener_plantilla_sda_especifica = None  # type: ignore[assignment]

    if obtener_plantilla_sda_especifica is not None:
        custom = obtener_plantilla_sda_especifica(diag)
        if custom is not None:
            return custom
    return construir_sda_generica(diag)


def renderizar_markdown_sda(sda: DatosSdA) -> str:
    """Genera el documento completo de la SdA en formato Markdown limpio."""
    ln: list[str] = [
        f"# {sda.titulo_sda}",
        "",
        f"> **Centro:** {CENTRO_DEFECTO} · **Curso escolar:** {CURSO_ESCOLAR}  ",
        f"> **Ciclo y curso:** {sda.curso} · **Módulo:** {sda.modulo_nombre}",
        "",
        "## 1. Ficha identificativa",
        "",
        "| Campo | Detalle |",
        "|---|---|",
        f"| **Módulo profesional** | {sda.modulo_nombre} (`{sda.modulo_codigo}`) |",
        f"| **Ejercicio de referencia** | {sda.titulo_ejercicio_origen} |",
        f"| **Tipo de SdA** | Repaso / Refuerzo (Itinerario A) y Ampliación (Itinerario B) |",
        f"| **Temporalización** | {sda.duracion} |",
        f"| **Prioridad detectada** | {sda.prioridad} |",
        f"| **Resultados de Aprendizaje (2026-2027)** | {sda.ras_etiqueta or 'Según programación del módulo'} |",
        f"| **Fecha de elaboración** | {sda.fecha_generacion or datetime.now().strftime('%d/%m/%Y')} |",
        "",
        "## 2. Diagnóstico real del grupo y justificación",
        "",
        sda.justificacion,
        "",
        f"- **Entregas analizadas:** {sda.num_alumnos} · **Media:** {sda.media:.2f}/10 · **Aprobados:** {sda.aprobados} · **Suspensos:** {sda.suspensos}",
        "",
    ]

    if sda.criterios_origen_logro:
        ln.append("### Porcentaje de logro por criterio en el ejercicio original")
        ln.append("")
        ln.append("| Criterio evaluado | Logro medio del grupo |")
        ln.append("|---|---:|")
        for cn, pct in sda.criterios_origen_logro:
            ln.append(f"| {cn} | {pct:.1f}% |")
        ln.append("")

    ln.append("### Fallos más comunes detectados que aborda esta SdA")
    ln.append("")
    for f in sda.fallos_detectados:
        ln.append(f"- {f}")
    ln.append("")

    ln.append("## 3. Concreción curricular (Programación Oficial 2026-2027)")
    ln.append("")
    if sda.ras_vinculados:
        for ra in sda.ras_vinculados:
            ln.append(f"### {ra.get('id', 'RA')} ({ra.get('peso_pct', 0):.1f}%) — {ra.get('descripcion', '')}")
            ln.append("")
            for ce in ra.get("criterios", []):
                ln.append(f"- **`{ra.get('id', 'RA')}.{ce.get('letra', '')}`** ({ce.get('peso_pct', 0):.1f}%): {ce.get('descripcion', '')}")
            ln.append("")
    else:
        ln.append(f"- Vinculación curricular: {sda.ras_etiqueta or 'RA/CE de la unidad correspondiente'}")
        ln.append("")

    ln.extend(
        [
            "## 4. Contexto y reto profesional",
            "",
            sda.contexto_reto,
            "",
            "## 5. Itinerario A · Actividades de Repaso y Refuerzo",
            "",
            "*Recomendado para alumnado con nota inferior a 6,0 en la tarea previa o con fallos concretos en los criterios señalados.*",
            "",
        ]
    )
    for act in sda.itinerario_repaso:
        ln.append(f"### {act.titulo}")
        ln.append(f"- **Objetivo:** {act.objetivo}")
        ln.append(f"- **Enunciado:** {act.enunciado}")
        ln.append("")
        ln.append("**Pasos guiados:**")
        for idx, p in enumerate(act.pasos, start=1):
            ln.append(f"{idx}. {p}")
        if act.codigo_apoyo:
            ln.extend(["", "**Material / código de partida o comandos clave:**", "```", act.codigo_apoyo.strip(), "```"])
        if act.entregable:
            ln.append(f"\n**Entregable:** {act.entregable}")
        ln.append("")

    ln.extend(
        [
            "## 6. Itinerario B · Actividades de Ampliación y Profundización",
            "",
            "*Recomendado para alumnado que superó la práctica base con soltura y busca retos realistas de nivel profesional.*",
            "",
        ]
    )
    for act in sda.itinerario_ampliacion:
        ln.append(f"### {act.titulo}")
        ln.append(f"- **Objetivo:** {act.objetivo}")
        ln.append(f"- **Enunciado:** {act.enunciado}")
        ln.append("")
        ln.append("**Pasos del reto:**")
        for idx, p in enumerate(act.pasos, start=1):
            ln.append(f"{idx}. {p}")
        if act.codigo_apoyo:
            ln.extend(["", "**Referencia técnica / comandos de apoyo:**", "```", act.codigo_apoyo.strip(), "```"])
        if act.entregable:
            ln.append(f"\n**Entregable:** {act.entregable}")
        ln.append("")

    ln.extend(
        [
            "## 7. Secuenciación por sesiones, metodología (Bandura) y atención a la diversidad",
            "",
            "| Sesión | Desarrollo de aula (fases de Bandura) | Recursos y agrupación |",
            "|---|---|---|",
        ]
    )
    for ses, des, rec in sda.secuenciacion_sesiones:
        ln.append(f"| **{ses}** | {des} | {rec} |")
    ln.append("")
    ln.append("### Metodología principal (Aprendizaje Social de Bandura) y medidas DUA")
    ln.append("")
    for m in sda.metodologia_dua:
        ln.append(f"- {m}")
    ln.append("")

    ln.extend(
        [
            "## 8. Evaluación, evidencias y verificación de autoría",
            "",
            "### Evidencias exigibles",
            "",
        ]
    )
    for ev in sda.evidencias_exigibles:
        ln.append(f"- {ev}")
    ln.append("")

    suma_pesos = round(sum(c.peso for c in sda.rubrica), 2)
    ln.append(f"### Rúbrica de evaluación (total: {suma_pesos:.2f} puntos)")
    ln.append("")
    ln.append("| Criterio | Peso | CEs | Descripción y niveles de logro |")
    ln.append("|---|---:|---|---|")
    for c in sda.rubrica:
        niv_txt = " · ".join(f"**{k}:** {v}" for k, v in c.niveles.items())
        desc_full = f"{c.descripcion}" + (f" — {niv_txt}" if niv_txt else "")
        ln.append(f"| **{c.nombre}** | {c.peso:.2f} | {c.ce_asociados} | {desc_full} |")
    ln.append("")

    ln.append("### Verificación rápida de autoría en aula (3 preguntas orales · 1 min/alumno)")
    ln.append("")
    for idx, q in enumerate(sda.preguntas_orales, start=1):
        ln.append(f"{idx}. {q}")
    ln.append("")

    return "\n".join(ln)


# ---------------------------------------------------------------------------
# Exportador OOXML (.docx) 100% biblioteca estándar Python
# ---------------------------------------------------------------------------

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOC_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>
        <w:sz w:val="21"/>
        <w:szCs w:val="21"/>
        <w:color w:val="1F2937"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:after="100" w:line="264" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:pPr><w:spacing w:before="220" w:after="100"/><w:keepNext/></w:pPr>
    <w:rPr><w:b/><w:color w:val="1B3A66"/><w:sz w:val="28"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/>
    <w:pPr><w:spacing w:before="160" w:after="80"/><w:keepNext/></w:pPr>
    <w:rPr><w:b/><w:color w:val="255B99"/><w:sz w:val="23"/></w:rPr>
  </w:style>
</w:styles>"""


def _w_p(
    texto: str,
    bold: bool = False,
    italic: bool = False,
    size_half_pt: int | None = None,
    color: str | None = None,
    style: str | None = None,
    fill: str | None = None,
    border_left: str | None = None,
    font: str | None = None,
    space_before: int | None = None,
    space_after: int | None = None,
    left_indent: int | None = None,
) -> str:
    ppr_parts: list[str] = []
    if style:
        ppr_parts.append(f'<w:pStyle w:val="{style}"/>')
    if fill:
        ppr_parts.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>')
    if border_left:
        ppr_parts.append(
            f'<w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="{border_left}"/></w:pBdr>'
        )
    if space_before is not None or space_after is not None:
        sb = f' w:before="{space_before}"' if space_before is not None else ""
        sa = f' w:after="{space_after}"' if space_after is not None else ""
        ppr_parts.append(f"<w:spacing{sb}{sa}/>")
    if left_indent is not None:
        ppr_parts.append(f'<w:ind w:left="{left_indent}"/>')

    rpr_parts: list[str] = []
    if font:
        rpr_parts.append(f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>')
    if bold:
        rpr_parts.append("<w:b/>")
    if italic:
        rpr_parts.append("<w:i/>")
    if size_half_pt is not None:
        rpr_parts.append(f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/>')
    if color:
        rpr_parts.append(f'<w:color w:val="{color}"/>')

    ppr = f"<w:pPr>{''.join(ppr_parts)}</w:pPr>" if ppr_parts else ""
    rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>" if rpr_parts else ""

    # Soportar saltos de línea internos con <w:br/>
    lineas = str(texto).replace("\r\n", "\n").split("\n")
    runs: list[str] = []
    for idx, ln in enumerate(lineas):
        if idx > 0:
            runs.append("<w:r><w:br/></w:r>")
        runs.append(f'<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(ln)}</w:t></w:r>')
    return f"<w:p>{ppr}{''.join(runs)}</w:p>"


def _w_p_kv(etiqueta: str, valor: str, left_indent: int = 240) -> str:
    return (
        f'<w:p><w:pPr><w:ind w:left="{left_indent}"/><w:spacing w:after="70"/></w:pPr>'
        f'<w:r><w:rPr><w:b/><w:color w:val="1B3A66"/></w:rPr><w:t xml:space="preserve">{xml_escape(etiqueta)}</w:t></w:r>'
        f'<w:r><w:t xml:space="preserve">{xml_escape(valor)}</w:t></w:r></w:p>'
    )


def _w_tabla(cabeceras: list[str], filas: list[list[str]], anchos_dxa: list[int] | None = None) -> str:
    total_w = 9360  # ~16.5 cm útiles en A4 con márgenes estándar
    if not anchos_dxa:
        n = max(1, len(cabeceras))
        anchos_dxa = [total_w // n] * n

    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in anchos_dxa)
    tbl_pr = (
        "<w:tblPr>"
        f'<w:tblW w:w="{sum(anchos_dxa)}" w:type="dxa"/>'
        "<w:tblBorders>"
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        "</w:tblBorders>"
        '<w:tblCellMar><w:top w:w="80" w:type="dxa"/><w:left w:w="120" w:type="dxa"/>'
        '<w:bottom w:w="80" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tblCellMar>'
        "</w:tblPr>"
    )

    def _celda(txt: str, w: int, is_hdr: bool, fill: str) -> str:
        p = _w_p(
            txt,
            bold=is_hdr,
            size_half_pt=19 if not is_hdr else 20,
            color="FFFFFF" if is_hdr else "1F2937",
            space_before=0,
            space_after=40,
        )
        return (
            f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
            f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/></w:tcPr>{p}</w:tc>'
        )

    rows_xml: list[str] = []
    hdr_cells = "".join(_celda(c, anchos_dxa[i], True, "1B3A66") for i, c in enumerate(cabeceras))
    rows_xml.append(f"<w:tr><w:trPr><w:tblHeader/></w:trPr>{hdr_cells}</w:tr>")

    for idx_f, fila in enumerate(filas):
        bg = "FFFFFF" if idx_f % 2 == 0 else "F8FAFC"
        cells = "".join(
            _celda(fila[i] if i < len(fila) else "", anchos_dxa[i], False, bg)
            for i in range(len(cabeceras))
        )
        rows_xml.append(f"<w:tr>{cells}</w:tr>")

    return f"<w:tbl>{tbl_pr}<w:tblGrid>{grid}</w:tblGrid>{''.join(rows_xml)}</w:tbl>"


def _escribir_docx_body(ruta_docx: Path, body_xml_parts: list[str]) -> Path:
    sect_pr = (
        "<w:sectPr>"
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="708" w:footer="708" w:gutter="0"/>'
        "</w:sectPr>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_xml_parts)}{sect_pr}</w:body>"
        "</w:document>"
    )
    ruta_docx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ruta_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS_XML)
        zf.writestr("word/styles.xml", _STYLES_XML)
        zf.writestr("word/document.xml", doc_xml)
    return ruta_docx


def escribir_docx_sda(ruta_docx: Path, sda: DatosSdA) -> Path:
    """Genera un documento Word (.docx) limpio y editable con la Situación de Aprendizaje completa."""
    body: list[str] = []

    # Cabecera institucional
    body.append(
        _w_p(
            f"{CENTRO_DEFECTO}  |  CURSO {CURSO_ESCOLAR}  |  SITUACIÓN DE APRENDIZAJE (LOMLOE FP)",
            bold=True,
            size_half_pt=18,
            color="FFFFFF",
            fill="1B3A66",
            space_before=0,
            space_after=40,
        )
    )
    body.append(
        _w_p(
            sda.titulo_sda,
            bold=True,
            size_half_pt=32,
            color="1B3A66",
            space_before=120,
            space_after=60,
        )
    )
    body.append(
        _w_p(
            f"{sda.curso}  |  {sda.modulo_nombre}",
            italic=True,
            size_half_pt=21,
            color="475569",
            space_before=0,
            space_after=160,
        )
    )

    # 1. Ficha identificativa
    body.append(_w_p("1. Ficha identificativa", style="Heading1"))
    body.append(
        _w_tabla(
            ["Campo", "Detalle"],
            [
                ["Módulo profesional", f"{sda.modulo_nombre} ({sda.modulo_codigo})"],
                ["Ejercicio de referencia", sda.titulo_ejercicio_origen],
                ["Modalidad", "Repaso / Refuerzo (Itinerario A) y Ampliación (Itinerario B)"],
                ["Temporalización", sda.duracion],
                ["Prioridad detectada", sda.prioridad],
                ["RAs / CEs 2026-2027", sda.ras_etiqueta or "Según programación del módulo"],
                ["Fecha de elaboración", sda.fecha_generacion or datetime.now().strftime("%d/%m/%Y")],
            ],
            anchos_dxa=[2800, 6560],
        )
    )

    # 2. Diagnóstico real
    body.append(_w_p("2. Diagnóstico real del grupo y justificación", style="Heading1"))
    body.append(_w_p(sda.justificacion))
    body.append(
        _w_p(
            f"Datos de evaluación real: {sda.num_alumnos} entregas  |  Media: {sda.media:.2f}/10  |  "
            f"Aprobados: {sda.aprobados}  |  Suspensos: {sda.suspensos}",
            bold=True,
            fill="F1F5F9",
            border_left="255B99",
            space_before=60,
            space_after=100,
        )
    )
    if sda.criterios_origen_logro:
        body.append(_w_p("Porcentaje de logro medio por criterio en la tarea original", style="Heading2"))
        body.append(
            _w_tabla(
                ["Criterio evaluado", "Logro medio"],
                [[cn, f"{pct:.1f}%"] for cn, pct in sda.criterios_origen_logro],
                anchos_dxa=[7560, 1800],
            )
        )
    body.append(_w_p("Fallos más comunes detectados que aborda esta SdA", style="Heading2"))
    for fallo in sda.fallos_detectados:
        body.append(_w_p(f"- {fallo}", left_indent=240, space_after=60))

    # 3. Concreción curricular
    body.append(_w_p("3. Concreción curricular (Programación Oficial 2026-2027)", style="Heading1"))
    if sda.ras_vinculados:
        filas_ra: list[list[str]] = []
        for ra in sda.ras_vinculados:
            ra_lbl = f"{ra.get('id', 'RA')} ({ra.get('peso_pct', 0):.1f}%)\n{ra.get('descripcion', '')}"
            ces_txt = "\n".join(
                f"{ra.get('id', 'RA')}.{ce.get('letra', '')} ({ce.get('peso_pct', 0):.1f}%): {ce.get('descripcion', '')}"
                for ce in ra.get("criterios", [])
            )
            filas_ra.append([ra_lbl, ces_txt or "Según unidad"])
        body.append(_w_tabla(["Resultado de Aprendizaje", "Criterios de Evaluación vinculados"], filas_ra, [3400, 5960]))
    else:
        body.append(_w_p(f"Vinculación curricular: {sda.ras_etiqueta or 'Según programación oficial 2026-2027'}"))

    # 4. Contexto y reto
    body.append(_w_p("4. Contexto y reto profesional", style="Heading1"))
    body.append(_w_p(sda.contexto_reto, fill="F8FAFC", border_left="1B3A66"))

    # 5. Itinerario A (Repaso)
    body.append(_w_p("5. Itinerario A · Actividades de Repaso y Refuerzo", style="Heading1"))
    body.append(
        _w_p(
            "Dirigido al alumnado que necesita afianzar la base, subsanar fallos concretos de la tarea original "
            "o mejorar su calificación en los criterios con menor logro.",
            italic=True,
            color="1E40AF",
            fill="EFF6FF",
            border_left="2563EB",
        )
    )
    for act in sda.itinerario_repaso:
        body.append(_w_p(act.titulo, style="Heading2"))
        body.append(_w_p_kv("Objetivo: ", act.objetivo, left_indent=120))
        body.append(_w_p_kv("Enunciado: ", act.enunciado, left_indent=120))
        for idx, p in enumerate(act.pasos, start=1):
            body.append(_w_p(f"{idx}. {p}", left_indent=320, space_after=50))
        if act.codigo_apoyo:
            body.append(
                _w_p(
                    act.codigo_apoyo.strip(),
                    font="Consolas",
                    size_half_pt=18,
                    fill="F3F4F6",
                    border_left="64748B",
                    left_indent=240,
                    space_before=60,
                    space_after=80,
                )
            )
        if act.entregable:
            body.append(_w_p_kv("Entregable: ", act.entregable, left_indent=120))

    # 6. Itinerario B (Ampliación)
    body.append(_w_p("6. Itinerario B · Actividades de Ampliación", style="Heading1"))
    body.append(
        _w_p(
            "Dirigido al alumnado que completó correctamente el ejercicio base y pasa a una variante más completa.",
            italic=True,
            color="166534",
            fill="F0FDF4",
            border_left="16A34A",
        )
    )
    for act in sda.itinerario_ampliacion:
        body.append(_w_p(act.titulo, style="Heading2"))
        body.append(_w_p_kv("Objetivo: ", act.objetivo, left_indent=120))
        body.append(_w_p_kv("Enunciado: ", act.enunciado, left_indent=120))
        for idx, p in enumerate(act.pasos, start=1):
            body.append(_w_p(f"{idx}. {p}", left_indent=320, space_after=50))
        if act.codigo_apoyo:
            body.append(
                _w_p(
                    act.codigo_apoyo.strip(),
                    font="Consolas",
                    size_half_pt=18,
                    fill="F3F4F6",
                    border_left="16A34A",
                    left_indent=240,
                    space_before=60,
                    space_after=80,
                )
            )
        if act.entregable:
            body.append(_w_p_kv("Entregable: ", act.entregable, left_indent=120))

    # 7. Secuenciación y DUA
    body.append(_w_p("7. Secuenciación por sesiones, metodología (Bandura) y atención a la diversidad", style="Heading1"))
    body.append(
        _w_tabla(
            ["Sesión", "Desarrollo en el aula (fases de Bandura)", "Recursos / organización"],
            [[s, d, r] for s, d, r in sda.secuenciacion_sesiones],
            anchos_dxa=[1700, 4860, 2800],
        )
    )
    body.append(_w_p("Metodología principal (Aprendizaje Social de Bandura) y medidas DUA", style="Heading2"))
    for m in sda.metodologia_dua:
        body.append(_w_p(f"- {m}", left_indent=240, space_after=60))

    # 8. Evaluación y rúbrica
    body.append(_w_p("8. Evaluación, evidencias y comprobación de autoría", style="Heading1"))
    body.append(_w_p("Evidencias exigibles", style="Heading2"))
    for ev in sda.evidencias_exigibles:
        body.append(_w_p(f"- {ev}", left_indent=240, space_after=50))

    body.append(_w_p(f"Rúbrica de evaluación (total: {sum(c.peso for c in sda.rubrica):.2f} puntos)", style="Heading2"))
    filas_rub: list[list[str]] = []
    for c in sda.rubrica:
        niv = "\n".join(f"{k}: {v}" for k, v in c.niveles.items())
        filas_rub.append([c.nombre, f"{c.peso:.2f}", c.ce_asociados, f"{c.descripcion}\n{niv}".strip()])
    body.append(_w_tabla(["Criterio", "Peso", "CEs", "Descripción y niveles"], filas_rub, [2100, 800, 1260, 5200]))

    body.append(_w_p("Verificación rápida de autoría en aula (3 preguntas orales · 1 min/alumno)", style="Heading2"))
    for idx, q in enumerate(sda.preguntas_orales, start=1):
        body.append(_w_p(f"{idx}. {q}", left_indent=240, space_after=60))

    return _escribir_docx_body(ruta_docx, body)


def exportar_rubrica_json(ruta_json: Path, sda: DatosSdA, ruta_enunciado_md: Path) -> Path:
    """Exporta la configuración lista para evaluar la SdA directamente con `evaluador.py --config`."""
    from constantes_dam import (
        DEFAULT_OLLAMA_KEEP_ALIVE,
        DEFAULT_OLLAMA_MODEL,
        DEFAULT_OLLAMA_NUM_CTX,
        DEFAULT_OLLAMA_TEMPERATURE,
    )

    cfg = {
        "modulo": sda.modulo_nombre,
        "titulo_ejercicio": sda.titulo_sda,
        "archivo_enunciado": ruta_enunciado_md.name,
        "nota_maxima": 10.0,
        "modelo": DEFAULT_OLLAMA_MODEL,
        "temperatura": DEFAULT_OLLAMA_TEMPERATURE,
        "pensamiento": False,
        "num_ctx": DEFAULT_OLLAMA_NUM_CTX,
        "keep_alive": DEFAULT_OLLAMA_KEEP_ALIVE,
        "max_chars_por_archivo": 24000,
        "max_chars_total": 48000,
        "max_imagenes": 8,
        "max_hojas_pdf": 6,
        "usar_imagenes": True,
        "ras_evaluados": sda.ras_etiqueta,
        "rubrica": [
            {
                "nombre": c.nombre,
                "peso": round(float(c.peso), 2),
                "descripcion": f"[{c.ce_asociados}] {c.descripcion}",
            }
            for c in sda.rubrica
        ],
        "instrucciones_extra": (
            f"Esta actividad es una Situación de Aprendizaje de Repaso (Itinerario A) y Ampliación (Itinerario B) "
            f"derivada de '{sda.titulo_ejercicio_origen}'. Evalúa según el itinerario entregado por el alumno, "
            "valorando especialmente que haya subsanado los fallos detectados en clase y que las explicaciones estén "
            "redactadas con sus propias palabras."
        ),
    }
    ruta_json.parent.mkdir(parents=True, exist_ok=True)
    ruta_json.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ruta_json


def guardar_sda_completa(carpeta_salida: Path, sda: DatosSdA) -> dict[str, Path]:
    """Escribe .md, .docx y .json de una SdA dentro de `<carpeta_salida>/<MODULO>/`."""
    dir_mod = carpeta_salida / sda.modulo_codigo.upper()
    dir_mod.mkdir(parents=True, exist_ok=True)
    base_name = f"SdA_{_slug(sda.titulo_ejercicio_origen, 54)}"

    ruta_md = dir_mod / f"{base_name}.md"
    ruta_docx = dir_mod / f"{base_name}.docx"
    ruta_json = dir_mod / f"{base_name}_rubrica.json"

    ruta_md.write_text(renderizar_markdown_sda(sda), encoding="utf-8")
    escribir_docx_sda(ruta_docx, sda)
    exportar_rubrica_json(ruta_json, sda, ruta_md)
    return {"md": ruta_md, "docx": ruta_docx, "json": ruta_json}


def generar_indice_maestro(carpeta_salida: Path, items: list[tuple[DatosSdA, dict[str, Path]]]) -> tuple[Path, Path]:
    """Genera el índice maestro en Markdown y Word ordenado por prioridad de refuerzo."""
    orden_prio = {"ALTA": 0, "MEDIA": 1, "ESTÁNDAR": 2}
    ordenados = sorted(
        items,
        key=lambda x: (
            orden_prio.get(x[0].prioridad.split()[0], 9),
            x[0].media,
            x[0].modulo_codigo,
        ),
    )

    md_lines = [
        f"# Índice Maestro de Situaciones de Aprendizaje · Repaso y Ampliación ({CURSO_ESCOLAR})",
        "",
        f"> **Centro:** {CENTRO_DEFECTO} · **Total SdA generadas:** {len(ordenados)} · **Fecha:** {datetime.now().strftime('%d/%m/%Y')}",
        "",
        "Las SdA están ordenadas por **prioridad de refuerzo en aula** (menor nota media / mayor número de suspensos primero).",
        "",
        "| Prioridad | Módulo | Ejercicio de origen | Alumnos | Media | Susp. | RAs 26-27 | Archivo Word |",
        "|---|---|---|---:|---:|---:|---|---|",
    ]
    filas_docx: list[list[str]] = []
    for sda, rutas in ordenados:
        rel_docx = rutas["docx"].relative_to(carpeta_salida).as_posix()
        md_lines.append(
            f"| {sda.prioridad.split()[0]} | `{sda.modulo_codigo}` | {sda.titulo_ejercicio_origen} | "
            f"{sda.num_alumnos} | {sda.media:.2f} | {sda.suspensos} | {sda.ras_etiqueta} | `{rel_docx}` |"
        )
        filas_docx.append(
            [
                sda.prioridad.split()[0],
                sda.modulo_codigo,
                sda.titulo_ejercicio_origen,
                f"{sda.media:.2f} ({sda.suspensos} susp.)",
                sda.ras_etiqueta or "-",
                rutas["docx"].name,
            ]
        )

    ruta_md = carpeta_salida / f"INDICE_SDAs_{CURSO_ESCOLAR}.md"
    ruta_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    body = [
        _w_p(
            f"{CENTRO_DEFECTO}  |  CURSO {CURSO_ESCOLAR}  |  ÍNDICE MAESTRO DE SdAs",
            bold=True,
            size_half_pt=18,
            color="FFFFFF",
            fill="1B3A66",
            space_after=80,
        ),
        _w_p(
            f"Situaciones de Aprendizaje de Repaso y Ampliación ({len(ordenados)} ejercicios)",
            bold=True,
            size_half_pt=28,
            color="1B3A66",
            space_after=120,
        ),
        _w_p(
            "Cada SdA se ha diseñado a partir de los fallos más frecuentes detectados en las entregas reales del grupo "
            "e incluye Itinerario A (repaso guiado), Itinerario B (ampliación), concreción curricular oficial 2026-2027, "
            "rúbrica de 10 puntos y 3 preguntas rápidas de comprobación de autoría en aula."
        ),
        _w_tabla(
            ["Prioridad", "Mód.", "Ejercicio origen", "Media (susp.)", "RAs 26-27", "Documento Word"],
            filas_docx,
            anchos_dxa=[1050, 700, 2600, 1300, 1510, 2200],
        ),
    ]
    ruta_docx = carpeta_salida / f"INDICE_SDAs_{CURSO_ESCOLAR}.docx"
    _escribir_docx_body(ruta_docx, body)
    return ruta_md, ruta_docx


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Genera Situaciones de Aprendizaje (SdA) de Repaso y Ampliación en .docx, .md y .json."
    )
    parser.add_argument("--tarea", type=str, help="Carpeta de una tarea evaluada concreta.")
    parser.add_argument("--modulo", type=str, default="", help="Clave de módulo (si se indica --tarea).")
    parser.add_argument(
        "--moodle-dir",
        type=str,
        default=str(BASE_DIR.parent / "evaluaciones_moodle"),
        help="Carpeta raíz de evaluaciones_moodle para generación en lote.",
    )
    parser.add_argument(
        "--mortadelo-dir",
        type=str,
        default="",
        help="Carpeta adicional de una práctica local evaluada fuera de Moodle (opcional).",
    )
    parser.add_argument(
        "--salida",
        type=str,
        default=str(BASE_DIR.parent / "SdAs_Repaso_Ampliacion"),
        help="Carpeta destino donde guardar las SdA generadas.",
    )
    args = parser.parse_args()

    carpeta_salida = Path(args.salida).resolve()
    carpeta_salida.mkdir(parents=True, exist_ok=True)
    generadas: list[tuple[DatosSdA, dict[str, Path]]] = []

    if args.tarea:
        tdir = Path(args.tarea).resolve()
        sda = construir_sda_desde_catalogo(tdir, modulo_hint=args.modulo)
        rutas = guardar_sda_completa(carpeta_salida, sda)
        generadas.append((sda, rutas))
        print(f"[OK] [{sda.modulo_codigo}] {sda.titulo_sda} -> {rutas['docx']}")
        return 0

    tareas: list[tuple[str, Path]] = []
    mroot = Path(args.moodle_dir).resolve()
    if mroot.is_dir():
        for rjson in sorted(mroot.rglob("informes_evaluacion/resumen_evaluaciones.json")):
            tareas.append((rjson.parents[2].name, rjson.parents[1]))

    if args.mortadelo_dir:
        mdir = Path(args.mortadelo_dir).resolve()
        if (mdir / "informes_evaluacion" / "resumen_evaluaciones.json").is_file():
            tareas.append(("SI", mdir))

    if not tareas:
        print(f"[AVISO] No se encontraron tareas evaluadas en {mroot}", file=sys.stderr)
        return 1

    for mod_hint, tdir in tareas:
        sda = construir_sda_desde_catalogo(tdir, modulo_hint=mod_hint)
        rutas = guardar_sda_completa(carpeta_salida, sda)
        generadas.append((sda, rutas))
        print(
            f"[OK] [{sda.modulo_codigo:4s}] {sda.titulo_ejercicio_origen[:46]:46s} "
            f"| media={sda.media:5.2f} | susp={sda.suspensos:2d} -> {rutas['docx'].name}"
        )

    idx_md, idx_docx = generar_indice_maestro(carpeta_salida, generadas)
    print(f"\n[COMPLETADO] {len(generadas)} SdA generadas en: {carpeta_salida}")
    print(f"  Índice MD:   {idx_md}")
    print(f"  Índice DOCX: {idx_docx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
