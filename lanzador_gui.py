#!/usr/bin/env python3
"""Interfaz gráfica completa (tkinter, solo stdlib) para el Evaluador DAM + Moodle.

Incluye dos pestañas:
  1) Evaluar entregas: seleccionar módulo/enunciado/ZIP o carpeta de Moodle y lanzar evaluación
     (o sincronizar directamente desde Moodle).
  2) Revisar y ajustar notas: abrir cualquier tarea evaluada, modificar puntuaciones o
     comentarios de cualquier alumno en segundos y regenerar PDF + ZIP + CSV Moodle +
     Informe de clase + Cuaderno LOMLOE sin volver a ejecutar Ollama.
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any

from constantes_dam import MODULOS_DAM
from informes_profesor import regenerar_salidas_tarea

BASE_DIR = Path(__file__).resolve().parent

MODULOS = [
    (clave, desc)
    for clave, (_, desc) in MODULOS_DAM.items()
]


class EvaluadorApp(tk.Tk):
    """Ventana principal Tkinter para lanzar evaluaciones y revisar/editar calificaciones."""

    def __init__(self) -> None:
        super().__init__()
        self.title("Evaluador DAM · Moodle + Programaciones 2026-2027")
        self.geometry("980x760")
        self.minsize(860, 660)

        self._proceso: subprocess.Popen[str] | None = None
        self._lock_proceso = threading.Lock()
        self._cola_logs: queue.Queue[str | None] = queue.Queue()

        # Estado de la pestaña de revisión
        self._carpeta_rev: Path | None = None
        self._registros_rev: list[dict[str, Any]] = []
        self._idx_sel: int | None = None
        self._widgets_criterios: list[tuple[tk.StringVar, float, scrolledtext.ScrolledText]] = []

        self._construir_ui()
        self.protocol("WM_DELETE_WINDOW", self._al_cerrar)
        self.after(120, self._procesar_cola_logs)

    def _construir_ui(self) -> None:
        # Cabecera corporativa
        hdr = tk.Frame(self, bg="#173866", height=58)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="EVALUADOR DAM · MOODLE + PROGRAMACIONES 2026-2027",
            bg="#173866",
            fg="white",
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(
            hdr,
            text="SI · DASP · SASP · IPE I/II · SGE · DI   |   RA/CE LOMLOE · Similitudes · Revisión rápida antes de Moodle",
            bg="#173866",
            fg="#d0e2f8",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(0, 8))

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=8)

        self.tab_eval = ttk.Frame(self.tabs, padding=8)
        self.tab_rev = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.tab_eval, text="  1. Evaluar entregas  ")
        self.tabs.add(self.tab_rev, text="  2. Revisar y ajustar notas (antes de Moodle)  ")

        self._construir_tab_evaluacion()
        self._construir_tab_revision()

    # -----------------------------------------------------------------------
    # Pestaña 1 · Evaluar entregas
    # -----------------------------------------------------------------------

    def _construir_tab_evaluacion(self) -> None:
        pad = {"padx": 8, "pady": 4}
        cont = self.tab_eval

        frm_prac = ttk.LabelFrame(cont, text=" 1. Módulo y enunciado de la práctica ", padding=8)
        frm_prac.pack(fill="x", pady=(0, 8))
        frm_prac.columnconfigure(1, weight=1)

        ttk.Label(frm_prac, text="Módulo (plantilla + Prog. 26-27):").grid(row=0, column=0, sticky="w", **pad)
        self.var_modulo = tk.StringVar(value=MODULOS[0][1])
        ttk.Combobox(
            frm_prac,
            textvariable=self.var_modulo,
            values=[etq for _, etq in MODULOS],
            state="readonly",
        ).grid(row=0, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(frm_prac, text="Enunciado (.pdf/.docx/.md):").grid(row=1, column=0, sticky="w", **pad)
        self.var_enunciado = tk.StringVar()
        ttk.Entry(frm_prac, textvariable=self.var_enunciado).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(frm_prac, text="Elegir archivo...", command=self._elegir_enunciado).grid(row=1, column=2, **pad)

        ttk.Label(frm_prac, text="Config JSON (opcional):").grid(row=2, column=0, sticky="w", **pad)
        self.var_config = tk.StringVar()
        ttk.Entry(frm_prac, textvariable=self.var_config).grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(frm_prac, text="Elegir JSON...", command=self._elegir_config).grid(row=2, column=2, **pad)

        ttk.Label(frm_prac, text="Título / RAs manuales (opc.):").grid(row=3, column=0, sticky="w", **pad)
        fila_tr = ttk.Frame(frm_prac)
        fila_tr.grid(row=3, column=1, columnspan=2, sticky="ew", **pad)
        fila_tr.columnconfigure(0, weight=2)
        fila_tr.columnconfigure(2, weight=1)
        self.var_titulo = tk.StringVar()
        ttk.Entry(fila_tr, textvariable=self.var_titulo).grid(row=0, column=0, sticky="ew")
        ttk.Label(fila_tr, text="  RAs (ej. RA4.a,RA4.d): ").grid(row=0, column=1)
        self.var_ras = tk.StringVar()
        ttk.Entry(fila_tr, textvariable=self.var_ras, width=18).grid(row=0, column=2, sticky="ew")

        frm_moodle = ttk.LabelFrame(cont, text=" 2. Entregas y exportación para Moodle ", padding=8)
        frm_moodle.pack(fill="x", pady=(0, 8))
        frm_moodle.columnconfigure(1, weight=1)

        ttk.Label(frm_moodle, text="Entregas (ZIP o carpeta):").grid(row=0, column=0, sticky="w", **pad)
        self.var_entregas = tk.StringVar()
        ttk.Entry(frm_moodle, textvariable=self.var_entregas).grid(row=0, column=1, sticky="ew", **pad)
        btn_ent = ttk.Frame(frm_moodle)
        btn_ent.grid(row=0, column=2, **pad)
        ttk.Button(btn_ent, text="ZIP Moodle", command=self._elegir_zip_entregas).pack(side="left", padx=(0, 4))
        ttk.Button(btn_ent, text="Carpeta", command=self._elegir_carpeta_entregas).pack(side="left")

        ttk.Label(frm_moodle, text="Hoja CSV Moodle (opcional):").grid(row=1, column=0, sticky="w", **pad)
        self.var_csv_moodle = tk.StringVar()
        ttk.Entry(frm_moodle, textvariable=self.var_csv_moodle).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(frm_moodle, text="Elegir CSV...", command=self._elegir_csv_moodle).grid(row=1, column=2, **pad)

        ttk.Label(frm_moodle, text="Carpeta de salida:").grid(row=2, column=0, sticky="w", **pad)
        self.var_salida = tk.StringVar()
        ttk.Entry(frm_moodle, textvariable=self.var_salida).grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(frm_moodle, text="Elegir carpeta...", command=self._elegir_salida).grid(row=2, column=2, **pad)

        frm_opt = ttk.LabelFrame(cont, text=" 3. Opciones ", padding=8)
        frm_opt.pack(fill="x", pady=(0, 8))

        fila1 = ttk.Frame(frm_opt)
        fila1.pack(fill="x", pady=(0, 4))
        self.var_paquete_moodle = tk.BooleanVar(value=True)
        ttk.Checkbutton(fila1, text="Generar retroalimentacion_moodle.zip", variable=self.var_paquete_moodle).pack(
            side="left", padx=(4, 12)
        )
        self.var_omitir = tk.BooleanVar(value=False)
        ttk.Checkbutton(fila1, text="Omitir ya evaluados", variable=self.var_omitir).pack(side="left", padx=(0, 12))
        self.var_sin_imgs = tk.BooleanVar(value=False)
        ttk.Checkbutton(fila1, text="Solo texto (sin capturas)", variable=self.var_sin_imgs).pack(side="left")

        fila2 = ttk.Frame(frm_opt)
        fila2.pack(fill="x", pady=(4, 0))
        ttk.Label(fila2, text="Modelo:").pack(side="left", padx=(4, 4))
        from constantes_dam import obtener_config_ollama_entorno

        self.var_modelo = tk.StringVar(value=obtener_config_ollama_entorno()["modelo"])
        ttk.Entry(fila2, textvariable=self.var_modelo, width=16).pack(side="left", padx=(0, 12))
        ttk.Label(fila2, text="Solo alumno:").pack(side="left", padx=(0, 4))
        self.var_solo = tk.StringVar()
        ttk.Entry(fila2, textvariable=self.var_solo, width=20).pack(side="left", padx=(0, 12))
        ttk.Label(fila2, text="Excluir:").pack(side="left", padx=(0, 4))
        self.var_excluir = tk.StringVar()
        ttk.Entry(fila2, textvariable=self.var_excluir, width=16).pack(side="left")

        frm_btn = ttk.Frame(cont)
        frm_btn.pack(fill="x", pady=(2, 6))

        self.btn_inspeccionar = ttk.Button(
            frm_btn, text="Inspeccionar", command=lambda: self._lanzar(inspeccionar=True)
        )
        self.btn_inspeccionar.pack(side="left", padx=(0, 6))
        self.btn_evaluar = ttk.Button(
            frm_btn, text="Iniciar evaluación", command=lambda: self._lanzar(inspeccionar=False)
        )
        self.btn_evaluar.pack(side="left", padx=(0, 6))
        self.btn_sync = ttk.Button(
            frm_btn, text="Sincronizar Moodle ahora", command=self._lanzar_sync_moodle
        )
        self.btn_sync.pack(side="left", padx=(0, 6))
        self.btn_detener = ttk.Button(frm_btn, text="Detener", command=self._detener, state="disabled")
        self.btn_detener.pack(side="left", padx=(0, 6))

        ttk.Button(frm_btn, text="Revisar salida →", command=self._abrir_en_revision).pack(side="right", padx=(6, 0))
        ttk.Button(frm_btn, text="Abrir carpeta", command=self._abrir_salida).pack(side="right")

        frm_log = ttk.LabelFrame(cont, text=" Progreso ", padding=6)
        frm_log.pack(fill="both", expand=True)
        self.txt_log = scrolledtext.ScrolledText(
            frm_log, height=11, font=("Consolas", 9), state="disabled", wrap="word"
        )
        self.txt_log.pack(fill="both", expand=True)

    # -----------------------------------------------------------------------
    # Pestaña 2 · Revisión rápida del profesor (antes de subir a Moodle)
    # -----------------------------------------------------------------------

    def _construir_tab_revision(self) -> None:
        cont = self.tab_rev

        top = ttk.Frame(cont)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Carpeta de informes:").pack(side="left", padx=(0, 6))
        self.var_carpeta_rev = tk.StringVar()
        ttk.Entry(top, textvariable=self.var_carpeta_rev).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(top, text="Cargar tarea...", command=self._elegir_carpeta_revision).pack(side="left", padx=(0, 6))
        ttk.Button(top, text="Informe clase (HTML)", command=self._abrir_informe_html).pack(side="left", padx=(0, 6))
        ttk.Button(top, text="Alertas similitud", command=self._abrir_alertas_similitud).pack(side="left")

        panel = ttk.PanedWindow(cont, orient="horizontal")
        panel.pack(fill="both", expand=True)

        # Izquierda: lista de alumnos
        frm_izq = ttk.Frame(panel, padding=4)
        panel.add(frm_izq, weight=2)
        cols = ("alumno", "nota", "valoracion")
        self.tree_alumnos = ttk.Treeview(frm_izq, columns=cols, show="headings", selectmode="browse")
        self.tree_alumnos.heading("alumno", text="Alumno/a")
        self.tree_alumnos.heading("nota", text="Nota")
        self.tree_alumnos.heading("valoracion", text="Valoración")
        self.tree_alumnos.column("alumno", width=190)
        self.tree_alumnos.column("nota", width=55, anchor="e")
        self.tree_alumnos.column("valoracion", width=95)
        self.tree_alumnos.pack(fill="both", expand=True)
        self.tree_alumnos.bind("<<TreeviewSelect>>", self._al_seleccionar_alumno)

        # Derecha: editor scrollable del alumno
        frm_der = ttk.Frame(panel, padding=4)
        panel.add(frm_der, weight=4)

        cab_ed = ttk.Frame(frm_der)
        cab_ed.pack(fill="x", pady=(0, 6))
        self.lbl_alumno_ed = ttk.Label(
            cab_ed, text="Selecciona una carpeta de informes y un alumno", font=("Segoe UI", 11, "bold")
        )
        self.lbl_alumno_ed.pack(side="left")
        self.lbl_nota_ed = ttk.Label(cab_ed, text="", font=("Segoe UI", 12, "bold"), foreground="#173866")
        self.lbl_nota_ed.pack(side="right")

        canvas = tk.Canvas(frm_der, highlightthickness=0)
        sb = ttk.Scrollbar(frm_der, orient="vertical", command=canvas.yview)
        self.frm_editor_inner = ttk.Frame(canvas)
        self.frm_editor_inner.bind(
            "<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        self._canvas_win = canvas.create_window((0, 0), window=self.frm_editor_inner, anchor="nw")
        canvas.bind(
            "<Configure>", lambda e: canvas.itemconfigure(self._canvas_win, width=e.width)
        )
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        ttk.Label(self.frm_editor_inner, text="Valoración general:", font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(2, 2)
        )
        self.txt_resumen_ed = scrolledtext.ScrolledText(self.frm_editor_inner, height=4, wrap="word", font=("Segoe UI", 9))
        self.txt_resumen_ed.pack(fill="x", pady=(0, 6))

        ttk.Label(self.frm_editor_inner, text="Criterios de rúbrica (edita nota o comentario):", font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(2, 2)
        )
        self.frm_criterios_ed = ttk.Frame(self.frm_editor_inner)
        self.frm_criterios_ed.pack(fill="x", pady=(0, 6))

        ttk.Label(self.frm_editor_inner, text="Puntos fuertes (uno por línea):", font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(2, 2)
        )
        self.txt_fuertes_ed = scrolledtext.ScrolledText(self.frm_editor_inner, height=3, wrap="word", font=("Segoe UI", 9))
        self.txt_fuertes_ed.pack(fill="x", pady=(0, 6))

        ttk.Label(self.frm_editor_inner, text="Aspectos a mejorar (uno por línea):", font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(2, 2)
        )
        self.txt_mejorar_ed = scrolledtext.ScrolledText(self.frm_editor_inner, height=3, wrap="word", font=("Segoe UI", 9))
        self.txt_mejorar_ed.pack(fill="x", pady=(0, 6))

        ttk.Label(self.frm_editor_inner, text="Recomendaciones (una por línea):", font=("Segoe UI", 9, "bold")).pack(
            anchor="w", pady=(2, 2)
        )
        self.txt_recom_ed = scrolledtext.ScrolledText(self.frm_editor_inner, height=3, wrap="word", font=("Segoe UI", 9))
        self.txt_recom_ed.pack(fill="x", pady=(0, 6))

        # Barra inferior de guardado y regeneración
        bot = ttk.Frame(cont)
        bot.pack(fill="x", pady=(8, 0))
        self.btn_guardar_rev = ttk.Button(
            bot,
            text="Guardar cambios y regenerar PDF + ZIP + CSV Moodle",
            command=self._guardar_y_regenerar,
        )
        self.btn_guardar_rev.pack(side="left", padx=(0, 8))
        ttk.Button(bot, text="Abrir PDF del alumno", command=self._abrir_pdf_actual).pack(side="left")
        self.lbl_estado_rev = ttk.Label(bot, text="", foreground="#15803d")
        self.lbl_estado_rev.pack(side="right")

    # --- Lógica de la pestaña de revisión ---
    def _elegir_carpeta_revision(self) -> None:
        ruta = filedialog.askdirectory(title="Seleccionar carpeta informes_evaluacion")
        if ruta:
            self._cargar_carpeta_revision(Path(ruta))

    def _abrir_en_revision(self) -> None:
        salida = self.var_salida.get().strip()
        if salida and Path(salida).is_dir():
            self._cargar_carpeta_revision(Path(salida))
        self.tabs.select(self.tab_rev)

    def _cargar_carpeta_revision(self, carpeta: Path) -> None:
        ruta_json = carpeta / "resumen_evaluaciones.json"
        if not ruta_json.is_file():
            # Si eligió la carpeta padre de la tarea, buscar informes_evaluacion dentro
            sub = carpeta / "informes_evaluacion" / "resumen_evaluaciones.json"
            if sub.is_file():
                carpeta = carpeta / "informes_evaluacion"
                ruta_json = sub
            else:
                messagebox.showwarning(
                    "Sin evaluaciones",
                    f"No se encontró resumen_evaluaciones.json en:\n{carpeta}",
                )
                return

        self._carpeta_rev = carpeta
        self.var_carpeta_rev.set(str(carpeta))
        self._registros_rev = json.loads(ruta_json.read_text(encoding="utf-8"))
        self._idx_sel = None
        self._refrescar_tabla_revision()
        self.lbl_estado_rev.configure(text=f"Cargados {len(self._registros_rev)} alumno(s).")
        if self._registros_rev:
            first_id = self.tree_alumnos.get_children()[0]
            self.tree_alumnos.selection_set(first_id)
            self._cargar_alumno_en_editor(0)

    def _refrescar_tabla_revision(self) -> None:
        for item in self.tree_alumnos.get_children():
            self.tree_alumnos.delete(item)
        for idx, r in enumerate(self._registros_rev):
            self.tree_alumnos.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    r.get("nombre_alumno", ""),
                    f"{float(r.get('calificacion_final', 0.0)):.2f}",
                    r.get("calificacion_cualitativa", ""),
                ),
            )

    def _al_seleccionar_alumno(self, _event: Any) -> None:
        sel = self.tree_alumnos.selection()
        if not sel:
            return
        idx = int(sel[0])
        if self._idx_sel is not None and self._idx_sel != idx:
            self._volcar_editor_a_registro()
        if idx != self._idx_sel:
            self._cargar_alumno_en_editor(idx)

    def _cargar_alumno_en_editor(self, idx: int) -> None:
        self._idx_sel = idx
        reg = self._registros_rev[idx]
        ev = reg.get("evaluacion", {})
        ras = reg.get("ras_etiqueta", "")
        titulo = reg.get("nombre_alumno", "")
        if ras:
            titulo += f"  [{ras}]"
        self.lbl_alumno_ed.configure(text=titulo)

        self.txt_resumen_ed.delete("1.0", "end")
        self.txt_resumen_ed.insert("1.0", ev.get("comentario_alumno") or ev.get("resumen_general", ""))

        for w in self.frm_criterios_ed.winfo_children():
            w.destroy()
        self._widgets_criterios.clear()

        for c in ev.get("criterios", []):
            box = ttk.Frame(self.frm_criterios_ed)
            box.pack(fill="x", pady=3)
            cab = ttk.Frame(box)
            cab.pack(fill="x")
            ttk.Label(cab, text=c.get("nombre", ""), font=("Segoe UI", 9, "bold")).pack(side="left")
            p_max = float(c.get("puntuacion_maxima", 0.0))
            var_p = tk.StringVar(value=f"{float(c.get('puntuacion', 0.0)):.2f}")
            var_p.trace_add("write", lambda *_a: self._actualizar_suma_nota())
            ttk.Label(cab, text=f" / {p_max:.2f}").pack(side="right")
            ttk.Entry(cab, textvariable=var_p, width=6, justify="right").pack(side="right")
            txt_c = scrolledtext.ScrolledText(box, height=2, wrap="word", font=("Segoe UI", 8))
            txt_c.insert("1.0", c.get("comentario", ""))
            txt_c.pack(fill="x", pady=(2, 0))
            self._widgets_criterios.append((var_p, p_max, txt_c))

        for widget, lista in (
            (self.txt_fuertes_ed, ev.get("puntos_fuertes", [])),
            (self.txt_mejorar_ed, ev.get("aspectos_a_mejorar", [])),
            (self.txt_recom_ed, ev.get("recomendaciones", [])),
        ):
            widget.delete("1.0", "end")
            widget.insert("1.0", "\n".join(str(x) for x in lista))

        self._actualizar_suma_nota()

    def _actualizar_suma_nota(self) -> None:
        total = 0.0
        maximo = 0.0
        for var_p, p_max, _ in self._widgets_criterios:
            maximo += p_max
            try:
                val = float(var_p.get().replace(",", "."))
                total += max(0.0, min(val, p_max))
            except ValueError:
                pass
        self.lbl_nota_ed.configure(text=f"Nota: {total:.2f} / {maximo or 10.0:.2f}")

    def _volcar_editor_a_registro(self) -> None:
        """Guarda en memoria los cambios del editor actual antes de cambiar de alumno o exportar."""
        if self._idx_sel is None or self._idx_sel >= len(self._registros_rev):
            return
        reg = self._registros_rev[self._idx_sel]
        ev = reg.setdefault("evaluacion", {})
        texto_editado = self.txt_resumen_ed.get("1.0", "end").strip()
        ev["resumen_general"] = texto_editado
        ev["comentario_alumno"] = texto_editado

        criterios = ev.get("criterios", [])
        suma = 0.0
        for idx_c, (var_p, p_max, txt_c) in enumerate(self._widgets_criterios):
            if idx_c < len(criterios):
                try:
                    val = float(var_p.get().replace(",", "."))
                except ValueError:
                    val = float(criterios[idx_c].get("puntuacion", 0.0))
                p_lim = round(max(0.0, min(val, p_max)), 2)
                criterios[idx_c]["puntuacion"] = p_lim
                criterios[idx_c]["comentario"] = txt_c.get("1.0", "end").strip()
                suma += p_lim

        if criterios:
            nota_max = float(reg.get("calificacion_maxima", ev.get("calificacion_maxima", 10.0)) or 10.0)
            nota_final = round(max(0.0, min(suma, nota_max)), 2)
            ev["calificacion_final"] = nota_final
            reg["calificacion_final"] = nota_final
            iid = str(self._idx_sel)
            if self.tree_alumnos.exists(iid):
                self.tree_alumnos.item(
                    iid,
                    values=(
                        reg.get("nombre_alumno", ""),
                        f"{nota_final:.2f}",
                        reg.get("calificacion_cualitativa", ""),
                    ),
                )

        ev["puntos_fuertes"] = [
            ln.strip() for ln in self.txt_fuertes_ed.get("1.0", "end").splitlines() if ln.strip()
        ]
        ev["aspectos_a_mejorar"] = [
            ln.strip() for ln in self.txt_mejorar_ed.get("1.0", "end").splitlines() if ln.strip()
        ]
        ev["recomendaciones"] = [
            ln.strip() for ln in self.txt_recom_ed.get("1.0", "end").splitlines() if ln.strip()
        ]

    def _guardar_y_regenerar(self) -> None:
        if self._carpeta_rev is None or self._idx_sel is None:
            return
        self._volcar_editor_a_registro()
        carpeta = self._carpeta_rev
        registros_copia = self._registros_rev
        sel_actual = self._idx_sel

        self.btn_guardar_rev.configure(state="disabled")
        self.lbl_estado_rev.configure(text="Regenerando PDFs y paquete Moodle...")

        def _worker_regen() -> None:
            try:
                info = regenerar_salidas_tarea(carpeta, registros_copia)
            except Exception as exc:
                self.after(0, lambda: self._fin_regenerar_error(str(exc)))
                return
            self.after(0, lambda: self._fin_regenerar_ok(info, sel_actual))

        threading.Thread(target=_worker_regen, daemon=True).start()

    def _fin_regenerar_ok(self, info: dict[str, Any], sel_actual: int) -> None:
        self.btn_guardar_rev.configure(state="normal")
        self._refrescar_tabla_revision()
        if self.tree_alumnos.exists(str(sel_actual)):
            self.tree_alumnos.selection_set(str(sel_actual))
        self.lbl_estado_rev.configure(
            text=f"Guardado: {info['pdfs']} PDFs + ZIP Moodle regenerados."
        )

    def _fin_regenerar_error(self, msg: str) -> None:
        self.btn_guardar_rev.configure(state="normal")
        self.lbl_estado_rev.configure(text="Error al regenerar.")
        messagebox.showerror("Error al regenerar", msg)

    def _abrir_pdf_actual(self) -> None:
        if self._carpeta_rev is None or self._idx_sel is None:
            return
        ruta = Path(self._registros_rev[self._idx_sel].get("ruta_pdf", ""))
        if not ruta.is_file():
            ruta = self._carpeta_rev / ruta.name
        if ruta.is_file():
            self._abrir_archivo_sistema(ruta)

    def _abrir_informe_html(self) -> None:
        if self._carpeta_rev is None:
            return
        ruta = self._carpeta_rev / "informe_grupo_profesor.html"
        if ruta.is_file():
            webbrowser.open(ruta.as_uri())
        else:
            messagebox.showinfo("No encontrado", "Aún no existe informe_grupo_profesor.html en esta carpeta.")

    def _abrir_alertas_similitud(self) -> None:
        if self._carpeta_rev is None:
            return
        ruta = self._carpeta_rev / "alertas_similitud_profesor.md"
        if ruta.is_file():
            self._abrir_archivo_sistema(ruta)
        else:
            messagebox.showinfo("Sin informe", "No existe alertas_similitud_profesor.md en esta carpeta.")

    # --- Selectores y ejecución de Pestaña 1 ---
    def _elegir_enunciado(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Seleccionar enunciado de la práctica",
            filetypes=[("Documentos", "*.pdf *.docx *.odt *.md *.txt"), ("Todos", "*.*")],
        )
        if ruta:
            self.var_enunciado.set(ruta)
            if not self.var_titulo.get().strip():
                self.var_titulo.set(Path(ruta).stem.replace("_", " ").replace("-", " ").strip())

    def _elegir_config(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Seleccionar archivo config JSON",
            filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        )
        if ruta:
            self.var_config.set(ruta)

    def _elegir_zip_entregas(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Seleccionar ZIP descargado de Moodle",
            filetypes=[("ZIP de Moodle", "*.zip"), ("Todos", "*.*")],
        )
        if ruta:
            self.var_entregas.set(ruta)
            if not self.var_salida.get().strip():
                self.var_salida.set(str(Path(ruta).parent / "informes_evaluacion"))

    def _elegir_carpeta_entregas(self) -> None:
        ruta = filedialog.askdirectory(title="Seleccionar carpeta de entregas")
        if ruta:
            self.var_entregas.set(ruta)
            if not self.var_salida.get().strip():
                self.var_salida.set(str(Path(ruta).parent / "informes_evaluacion"))

    def _elegir_csv_moodle(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Seleccionar Hoja de calificaciones CSV de Moodle",
            filetypes=[("CSV", "*.csv"), ("Todos", "*.*")],
        )
        if ruta:
            self.var_csv_moodle.set(ruta)

    def _elegir_salida(self) -> None:
        ruta = filedialog.askdirectory(title="Seleccionar carpeta de salida")
        if ruta:
            self.var_salida.set(ruta)

    def _clave_modulo_actual(self) -> str:
        sel = self.var_modulo.get()
        for clave, etq in MODULOS:
            if etq == sel:
                return clave
        return "si"

    def _log(self, texto: str) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", texto)
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def _ejecutar_subproceso(self, cmd: list[str], cabecera: str) -> None:
        with self._lock_proceso:
            if self._proceso is not None:
                return
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self._log(f">>> {cabecera}\n\n")

        self.btn_evaluar.configure(state="disabled")
        self.btn_inspeccionar.configure(state="disabled")
        self.btn_sync.configure(state="disabled")
        self.btn_detener.configure(state="normal")

        def _worker() -> None:
            proc_local: subprocess.Popen[str] | None = None
            try:
                env = os.environ.copy()
                env["PYTHONIOENCODING"] = "utf-8"
                popen_kwargs: dict[str, Any] = {
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.STDOUT,
                    "text": True,
                    "encoding": "utf-8",
                    "errors": "replace",
                    "env": env,
                }
                if sys.platform.startswith("win"):
                    popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                else:
                    popen_kwargs["start_new_session"] = True

                proc_local = subprocess.Popen(cmd, **popen_kwargs)
                with self._lock_proceso:
                    self._proceso = proc_local
                assert proc_local.stdout is not None
                for linea in proc_local.stdout:
                    self._cola_logs.put(linea)
                rc = proc_local.wait()
                self._cola_logs.put(f"\n>>> Proceso finalizado (código {rc}).\n")
            except Exception as exc:
                self._cola_logs.put(f"\n[ERROR] {exc}\n")
            finally:
                with self._lock_proceso:
                    if self._proceso is proc_local:
                        self._proceso = None
                self._cola_logs.put(None)

        threading.Thread(target=_worker, daemon=True).start()

    def _lanzar_sync_moodle(self) -> None:
        cmd = [sys.executable, "-u", str(BASE_DIR / "moodle_auto.py")]
        self._ejecutar_subproceso(cmd, "Sincronizando y evaluando tareas vencidas de Moodle...")

    def _lanzar(self, inspeccionar: bool) -> None:
        entregas = self.var_entregas.get().strip()
        if not entregas:
            messagebox.showwarning("Faltan datos", "Selecciona primero el ZIP o la carpeta de entregas.")
            return
        config = self.var_config.get().strip()
        enunciado = self.var_enunciado.get().strip()
        if not inspeccionar and not config and not enunciado:
            messagebox.showwarning("Falta enunciado", "Selecciona el enunciado o un archivo config JSON.")
            return

        salida = self.var_salida.get().strip() or str(Path(entregas).parent / "informes_evaluacion")
        self.var_salida.set(salida)

        cmd = [
            sys.executable,
            "-u",
            str(BASE_DIR / "evaluador.py"),
            "--entregas",
            entregas,
            "--salida",
            salida,
        ]
        if config:
            cmd.extend(["--config", config])
        else:
            cmd.extend(["--plantilla", self._clave_modulo_actual()])
        if enunciado:
            cmd.extend(["--enunciado", enunciado])
        if self.var_titulo.get().strip():
            cmd.extend(["--titulo", self.var_titulo.get().strip()])
        if self.var_ras.get().strip():
            cmd.extend(["--ras", self.var_ras.get().strip()])
        if self.var_modelo.get().strip():
            cmd.extend(["--modelo", self.var_modelo.get().strip()])
        if self.var_solo.get().strip():
            cmd.extend(["--solo", self.var_solo.get().strip()])
        if self.var_excluir.get().strip():
            cmd.extend(["--excluir", self.var_excluir.get().strip()])
        if self.var_omitir.get():
            cmd.append("--omitir-existentes")
        if self.var_sin_imgs.get():
            cmd.append("--sin-imagenes")
        if self.var_paquete_moodle.get() and not inspeccionar:
            cmd.append("--paquete-moodle")
        if self.var_csv_moodle.get().strip() and not inspeccionar:
            cmd.extend(["--csv-moodle", self.var_csv_moodle.get().strip()])
        if inspeccionar:
            cmd.append("--inspeccionar")

        self._ejecutar_subproceso(cmd, "Inspeccionando entregas..." if inspeccionar else "Evaluando entregas...")

    def _detener(self) -> None:
        with self._lock_proceso:
            proc = self._proceso
        if proc is None:
            return
        try:
            if sys.platform.startswith("win"):
                res = subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    capture_output=True,
                    check=False,
                )
                if res.returncode != 0:
                    proc.terminate()
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            self._log("\n>>> Deteniendo proceso...\n")
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

    def _al_cerrar(self) -> None:
        with self._lock_proceso:
            hay_proc = self._proceso is not None
        if hay_proc:
            self._detener()
        self.destroy()

    def _procesar_cola_logs(self) -> None:
        try:
            while True:
                item = self._cola_logs.get_nowait()
                if item is None:
                    self.btn_evaluar.configure(state="normal")
                    self.btn_inspeccionar.configure(state="normal")
                    self.btn_sync.configure(state="normal")
                    self.btn_detener.configure(state="disabled")
                else:
                    self._log(item)
        except queue.Empty:
            pass
        self.after(120, self._procesar_cola_logs)

    @staticmethod
    def _abrir_archivo_sistema(ruta: Path) -> None:
        if sys.platform.startswith("win"):
            os.startfile(str(ruta))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(ruta)])

    def _abrir_salida(self) -> None:
        salida = self.var_salida.get().strip()
        if not salida or not Path(salida).exists():
            messagebox.showinfo("Carpeta no disponible", "Aún no existe la carpeta de salida.")
            return
        self._abrir_archivo_sistema(Path(salida))


if __name__ == "__main__":
    app = EvaluadorApp()
    app.mainloop()
