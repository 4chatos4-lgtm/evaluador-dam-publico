# Historial de cambios (Changelog)

Todas las novedades relevantes de este proyecto se documentan siguiendo el formato [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y versionado semántico.

## [1.3.0] - 2026-12-21

### Añadido
- **Rediseño visual intranet institucional 2015 (`menu_central.html`):** estética clásica estilo Bootstrap 3 (cabecera azul sólido `#1b406e` con franja ocre `#c29200`, paneles `.section-card` con `.section-head` gris suave y `.section-body`, esquinas nítidas `2px–3px`, botones con bisel vertical sutil, badges cuadrados, pestañas horizontales `<nav class="nav-tabs">`, `<footer class="site-footer">` y tabla modal con bordes completos), eliminando gradientes diagonales, botones translúcidos, sombras difusas y microinteracciones `translateY`.
- **Cinta de avisos (ticker) y banner/carrusel institucional (`menu_central.html`):** ticker continuo por CSS (sin `<marquee>`) bajo la cabecera y banner compacto de 3 diapositivas con barra de progreso animada y controles `Anterior / Pausar-Reanudar / Siguiente` e indicadores cuadrados (`addEventListener`, sin `onclick=` inline). Cumple WCAG 2.2.2 (pausa por hover, foco y botón explícito con `aria-pressed`) y `prefers-reduced-motion: reduce` con opt-in manual (`.user-play`).

### Corregido
- **Conexión local a Ollama en Windows (`constantes_dam.py`, `panel_web.py`):** `obtener_config_ollama_entorno()` normaliza direcciones de escucha (`0.0.0.0` y `::`) a `127.0.0.1` conservando el puerto (`11434` por defecto si se omite), y `_comprobar_ollama()` antepone `http://127.0.0.1:<puerto>` cuando la URL configurada usa `0.0.0.0`, `[::]` o `localhost` para evitar errores de socket y timeouts IPv6 (`::1`) en Windows.
- **Prueba de documentación JSDoc (`test_evaluador.py`):** actualizado el aserto `funciones_jsdoc` de `18` a `23` tras añadir `initTicker()`, `initBanner()` y sus helpers internos documentados en español.

## [1.2.3] - 2026-12-21

### Añadido
- **Skill `accesibilidad-proyecto` (`.agents/skills/accesibilidad-proyecto/`):** especialista de accesibilidad y usabilidad basado en el *Curso UI-UX / IPO* (Toni Granollers, CC BY-NC 4.0), *WCAG 2.1/2.2 y WAI-ARIA*, *ICT Mobile/Native Critical Test Cases* y *No me hagas pensar* (Steve Krug). Incluye referencias bajo demanda (`references/wcag_aria_y_movil.md`, `references/usabilidad_krug_y_ui.md`) y el auditor automático sin dependencias `scripts/auditar_accesibilidad.py` (`html.parser.HTMLParser`, compatible con Python 3.10/3.11+).
- **Pruebas de accesibilidad (`test_evaluador.py`):** ampliada la suite de 47 a **48 pruebas** con `test_accesibilidad_auditor_y_ui_proyecto`.

### Mejorado
- **Accesibilidad en `menu_central.html`:** enlace de salto (`skip-link`), landmark `<main id="contenido-principal">`, `<nav aria-label="Accesos rápidos">`, contraste AA reforzado (`--muted: #475569`, `--amber: #92400e`), `:focus-visible`, `@media (prefers-reduced-motion: reduce)`, `<label class="sr-only">` en `txtTareaIdManual`, `role="alert"` / `role="status"` / `role="log"` en regiones dinámicas, modal con `role="dialog"` + `aria-modal="true"` y `<th scope="col">` en tablas generadas.
- **Accesibilidad en `informes_profesor.py` y `generar_docs_html.py`:** `skip-link`, `<main id="contenido-principal">`, `<header>`/`<nav>` semánticos, `aria-current="page"`, etiqueta accesible y `aria-live="polite"` en el buscador de API, `:focus-visible`, `prefers-reduced-motion`, contraste `--muted: #475569` y `<th scope="col">` en todas las tablas.
- **CI (incluido desde `b225adb` y `8aea119`):** eliminadas las barras invertidas en *f-strings* de `generar_docs_html.py` (Python 3.10/3.11) y añadidos permisos `read-only` (`contents`, `pull-requests`) en `.github/workflows/ci.yml`.

## [1.2.2] - 2026-12-20

### Seguridad
- **Opt-in LOPDGDD y exclusiones estrictas en `sincronizar_drive.py`:** añadidos `--incluir-datos-alumnado`, `--solo-codigo` (anula las variables de entorno), `--dry-run` (sin invocar `gdrive` ni escribir `.estado_drive_sync.json`), y soporte de **`EVALUADOR_DRIVE_BACKUP_ALUMNADO=1`** (alias compatible `EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1`), desactivados por defecto. Sin opt-in se omiten los bloques 1 (informes y cuadernos LOMLOE de Moodle), 2 (informes locales opcionales) y 3b (`evaluaciones_moodle_informes_ultimo.zip`) con aviso LOPDGDD; con opt-in recuerda verificar el acuerdo de encargado de tratamiento / cuenta institucional. Nuevo helper `_archivo_excluido_backup_codigo()` (alias `_esta_excluido`) con paridad completa respecto a `auditar_repo.NOMBRES_PROHIBIDOS` y `EXTENSIONES_PROHIBIDAS` —incluyendo `programaciones_dam.json`, `.env.local` y `.env.production`— para filtrar `evaluador-dam_ultimo.zip`.
- **Pre-validación *fail-closed*, ratio `100x` y bloqueo de enlaces en `lector_entregas.py` y `moodle_io.py`:** añadidas `MAX_RATIO_COMPRESION = 100` y `UMBRAL_MIN_RATIO_BYTES = 4 * 1024 * 1024` (`4 MB`) en `lector_entregas.py` (`_leer_zip()` y `_validar_listado_archivo_externo()` con `LC_ALL=C`/`LANG=C`, `lsar -l --` para `unar`, error explícito si no se puede verificar o si `entradas == 0`, bloqueo de symlinks/hardlinks y retirada de `-snl` en `7z`/`7zz`) y también en `moodle_io.py` (`preparar_fuente_entregas()`).
- **CSP ampliada en `panel_web.py`:** añadidos `object-src 'none'`, `base-uri 'none'` y `form-action 'self'` a `Content-Security-Policy` (con `# TODO` para extraer el JS inline a `panel.js` y usar *nonce* por sesión).
- **Rotación de log en `moodle_auto.py`:** añadidos `MAX_BYTES_LOG = 5 * 1024 * 1024` (`5 MB`) y `_rotar_log_si_excede()` que rota `moodle_auto.log` a `.log.1` al alcanzar el límite.
- **Metadatos PDF neutros en `pdf_report.py`:** `compilar_pdf()` añade un diccionario `/Info` explícito y neutro (`<< /Author () /Creator (Evaluador DAM) /Producer (Evaluador DAM) >>`) referenciado en el `trailer`, sin rutas locales ni nombre de usuario.
- **Clamp estricto de rúbrica (`ollama_client.py`):** en `_construir_resultado()`, cuando `peso_defecto > 0` se impone `p_max = peso_defecto` (ignorando `puntuacion_maxima` alucinada por el modelo), con `p_obt` acotado a `[0.0, p_max]` y `calificacion_final` en `[0.0, nota_maxima]`.
- **Detección de *prompt injection* (`evaluador.py`):** añadido `detectar_posible_inyeccion_prompt(texto)`; si hay coincidencia en la entrega o si `aspectos_a_mejorar` menciona intento de inyección/manipulación, fuerza `estado_revision = "REVISION_MANUAL"` y registra el motivo en `motivo_revision`.
- **Acciones de CI fijadas por commit SHA-1 (`.github/workflows/ci.yml`):** `actions/checkout` (`# v4`), `gitleaks/gitleaks-action` (`# v2`) y `actions/setup-python` (`# v5`) fijados a su commit SHA-1 completo.

### Añadido
- **Política de seguridad (`SECURITY.md`):** versiones soportadas (`1.2.x`), reporte privado de vulnerabilidades y modelo de amenazas docente.
- **Retención y limpieza de datos (`limpiar_datos.py`):** localiza datos de alumnado antiguos (`evaluaciones_moodle/`, `informes_evaluacion/`, `cuaderno_LOMLOE_*.csv`) con `--raiz`, `--dias` (por defecto `365`), modo seguro `--dry-run` por defecto y borrado definitivo únicamente con `--confirmar` (nunca toca código fuente ni `config_moodle.json`).
- **Dependabot (`.github/dependabot.yml`):** actualización semanal automática de los ecosistemas `github-actions` y `pip`.
- **Pruebas de seguridad `v1.2.2` (`test_evaluador.py`):** ampliada la suite de 39 a **47 pruebas** (`test_v122_sincronizar_drive_exclusiones_y_opt_in`, `test_v122_lector_fail_closed_symlinks_y_ratio`, `test_v122_clamp_rubrica_e_inyeccion_prompt`, `test_v122_limpiar_datos_y_metadatos_pdf`, `test_v122_delta_drive_paridad_dry_run_solo_codigo_y_zip`, `test_v122_delta_tar_symlink_real_y_zip_ratio_5mb`, `test_v122_delta_rotacion_log_moodle` y `test_v122_delta_panel_csp_completa`), ajustando 2 comprobaciones existentes al clamp estricto de rúbrica.

## [1.2.1] - 2026-12-20

### Seguridad
- **Control de exposición de red y `cwd` en `panel_web.py`:** añadido `_es_ip_tailscale()` (`100.64.0.0/10`) y parámetro/flag `--permitir-http-lan` en `crear_servidor()` y `main()`. Fuera de loopback (`127.0.0.1`/`::1`) y Tailscale se bloquea con `ValueError` porque HTTP Basic Auth viajaría en claro; con opt-in explícito emite `RuntimeWarning` y aviso por `stderr`. Fijado `cwd=base_dir` en `_construir_accion` (incluido `evaluar_mortadelo`).
- **Validación pre-extracción de `.rar`/`.7z` (`lector_entregas.py`):** comprobación de tamaño `stat().st_size > MAX_BYTES_ARCHIVO`, nuevos helpers `_ruta_archivo_insegura()` y `_validar_listado_archivo_externo()` (`7z`/`7zz l -slt --`, `unrar lt --`, `tar`/`bsdtar -tf`) que rechazan rutas absolutas, unidades Windows, `..`, exceso de entradas (`MAX_ZIP_ENTRADAS`) o exceso de bytes totales (`MAX_BYTES_TOTAL_ZIP`). Uso de `ruta_archivo.resolve()` y separador `--` antes del argumento de ruta en `7z`, `7zz`, `unrar` y `unar`.
- **Blindaje XSS en informes de grupo (`informes_profesor.py`):** en `generar_informe_grupo()` se valida la clase CSS de `al["nivel"]` contra `{"alto", "medio", "bajo"}` (fallback `"medio"`, estilo `.alerta-bajo`) y se aplica `html.escape(str(...))` a `nivel`, `motivos`, `alumno_a`/`alumno_b`, `peso_pct`, `fecha_str`, `escala_txt` y demás campos interpolados.
- **Regla `_auditar_config_json()` en auditores (`auditar_seguridad.py`, `auditar_repo.py`):** marca como hallazgo crítico/bloqueante cualquier archivo `config_*.json` (excluyendo `*.ejemplo.json` y `config_ejemplo.json`) que contenga claves sensibles no vacías (`token`, `token_protegido`, `password`, `password_cifrada`, `password_protegida`, `password_b64`, `usuario`, `wol_mac`, `drive_root_folder_id`) o `moodle_url` real; `config_mortadelo_filemon.json` queda validado limpio.
- **Escaneo de secretos en CI (`.github/workflows/ci.yml`):** añadido paso `gitleaks/gitleaks-action@v2` (`if: runner.os == 'Linux'`, `continue-on-error: false`, `GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}`) sobre el historial completo (`fetch-depth: 0`).

### Añadido
- **Pruebas de seguridad `v1.2.1` (`test_evaluador.py`):** ampliada la suite de 35 a **39 pruebas** (`test_v121_panel_lan_tailscale_y_cwd`, `test_v121_validar_listado_archivo_externo`, `test_v121_informe_grupo_escapa_xss` y `test_v121_auditores_bloquean_config_secreto_json`).

## [1.2.0] - 2026-12-20

### Seguridad
- **Gestión de secretos fail-closed (`seguridad_windows.py`, `moodle_auto.py`):** `proteger_secreto()` exige cifrado DPAPI en Windows u opt-in explícito (`permitir_b64=True` o `EVALUADOR_PERMITIR_SECRETO_B64=1`) para guardar en Base64 (`b64:`), lanzando `RuntimeError` si no se habilita; `desproteger_secreto(..., permitir_b64=False)` rechaza `b64:` y formatos heredados sin prefijo y emite `RuntimeWarning` al leerlos.
- **Prioridad de variables de entorno de Moodle (`moodle_auto.py`):** `MOODLE_TOKEN` y `MOODLE_PASSWORD` tienen prioridad sobre `config_moodle.json` tanto en API REST como en sesión web; `--configurar` avisa cuando no hay DPAPI y solicita opt-in explícito (o permite dejar vacío el campo para usar variable de entorno) protegiendo el fichero con `chmod 0600`.
- **Endurecimiento HTTP y de subprocesos en el Panel Central (`panel_web.py`):**
  - Verificación CSRF con `hmac.compare_digest`.
  - Cabeceras de seguridad en todas las respuestas (incluidos errores): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` y `Content-Security-Policy`.
  - Validación de cabecera `Host` (anti-DNS-rebinding), `Origin` y rechazo de `Sec-Fetch-Site: cross-site` en `POST`.
  - Validación de `Content-Length` (`400` inválido/negativo, `413` si supera `262144` bytes en `/api/rubrica` o `65536` bytes en `/api/ejecutar`) y exigencia de objeto JSON (`dict`).
  - Límite de intentos (*rate limiting*) por IP en HTTP Basic Auth: `429 Too Many Requests` con `Retry-After` tras 5 fallos en 60 s.
  - Validación estricta de `alumno` (sin `-` inicial, `/`, `\`, `..`, `\n`, `\r`, `\x00`) y de `mod_clave` (`^[a-z0-9_]+$` con `resolve()` dentro de `plantillas_dam`).
  - Sustitución de `python -c` en `probar_ollama` por invocación directa de `smoke_test_ollama.py --solo-verificar`.
- **Auditoría de historial Git y ciberseguridad (`.agents/skills/ciberseguridad-proyecto/`, `auditar_repo.py`):** añadida la skill `ciberseguridad-proyecto` (`SKILL.md`, `scripts/auditar_seguridad.py` con `--auditar-historial` y `--estricto-pii`, `references/checklist_hardening.md`) y el flag `--auditar-historial` en `auditar_repo.py` para inspeccionar `git log --all`.

### Añadido
- **Flag `--solo-verificar` en `smoke_test_ollama.py`:** ejecuta únicamente los pasos 1 y 2 (`/api/tags` y `verificar_modelo()`) sin lanzar inferencia en `/api/chat`.
- **Licencia MIT (`LICENSE`, `pyproject.toml`):** añadido archivo `LICENSE` (MIT, 2026, `4chatos4-lgtm`) y campo `license = { file = "LICENSE" }` en `pyproject.toml`.
- **Integración continua multiplataforma (`.github/workflows/ci.yml`):** matriz `ubuntu-latest` y `windows-latest` con Python `3.11` y `3.12` (`fetch-depth: 0`) ejecutando `unittest`, `auditar_repo.py --exigir-docs --comprobar-doc-codigo --auditar-historial`, `auditar_seguridad.py --repo . --auditar-historial` y `generar_docs_html.py`.
- **Lanzador Linux/macOS (`abrir_panel_dam.sh`):** script ejecutable para iniciar `panel_web.py`.
- **Pruebas de seguridad (`test_evaluador.py`):** ampliada la suite de 32 a **35 pruebas** cubriendo fail-closed de secretos, prioridad de `MOODLE_TOKEN`/`MOODLE_PASSWORD`, cabeceras/validaciones/`413`/`429` en `panel_web.py`, `smoke_test_ollama.py --solo-verificar` y ejecución de ambos auditores con `--auditar-historial`.

## [1.1.0] - 2026-12-19

### Cambiado
- **Migración a `qwen2.5-coder:32b` híbrido GPU/RAM (`constantes_dam.py`, `ollama_client.py`, `evaluador.py`, `moodle_auto.py`, `plantillas_dam/*.json`):** modelo principal centralizado en `DEFAULT_OLLAMA_MODEL="qwen2.5-coder:32b"` con `num_ctx=8192`, `keep_alive="15m"`, `timeout=600` y `temperatura=0.15`, manteniendo compatibilidad hacia atrás con modelos 14B/MoE o multimodales.
- **Auditor de 2ª pasada y perfiles (`evaluador.py`):** perfil `rapido` ajustado a `8192` tokens y `profundo` a `12288` tokens; eliminada la imposición fija de `16384` en la segunda pasada para no saturar la RAM DDR3-1600.
- **Panel Central y GUI (`panel_web.py`, `menu_central.html`, `lanzador_gui.py`):** leen el modelo activo desde `config_moodle.json` o `OLLAMA_MODEL` en lugar de usar un nombre fijo.

### Añadido
- **Variables de entorno centralizadas (`constantes_dam.py`):** `OLLAMA_HOST`, `OLLAMA_MODEL`, `OLLAMA_NUM_CTX`, `OLLAMA_KEEP_ALIVE`, `OLLAMA_TIMEOUT`, `OLLAMA_TEMPERATURE` y `OLLAMA_VISION_MODEL` (helper `obtener_config_ollama_entorno()`).
- **Gestión de modelos solo-texto ante capturas (`ollama_client.py`):** enrutado automático a `OLLAMA_VISION_MODEL` si está configurado o degradación controlada a solo texto con aviso técnico cuando el modelo no soporta imágenes.
- **Manejo explícito de timeouts y logging inmediato (`ollama_client.py`, `evaluador.py`):** captura `TimeoutError`/`socket.timeout` con mensaje claro y reduce `num_ctx` antes de reintentar; añadido `flush=True` al progreso por alumno junto al guardado incremental existente.
- **Smoke test de rendimiento (`smoke_test_ollama.py`):** verifica conectividad `/api/tags`, presencia del modelo y latencia/`tok/s` en `/api/chat` con salida JSON válida sin tocar datos reales.

## [1.0.1] - 2026-12-18

### Añadido
- **Documentación navegable en HTML (`generar_docs_html.py`, `docs/html/index.html`):** generador sin dependencias externas que construye un sitio estático multi-página con todas las guías Markdown, referencia de API Python (AST + docstrings), referencia JSDoc de `menu_central.html`, Javadoc de los ejemplos Java y buscador instantáneo offline.

### Cambiado
- **`.gitignore`:** añadido `ejecutar_tarea_programada.bat` (script local con rutas absolutas generado por el Programador de Tareas de Windows).

## [1.0.0] - 2026-12-18

### Añadido
- **Motor PDF híbrido con `PyMuPDF (fitz)` opcional (`pdf_extractor.py`):** texto limpio en orden de lectura y renderizado selectivo a PNG (~165 DPI, máx. 1400 px) de páginas con imágenes, diagramas o texto no seleccionable, manteniendo respaldo automático en Python puro.
- **Perfiles de corrección Día / Noche (`evaluador.py`, `moodle_auto.py`, `ollama_client.py`):** perfil `rapido` (`num_ctx=16384`, sin pensamiento) y perfil `profundo` (`num_ctx=20480`, `pensamiento=True`, soporte de `modelo_profundo` opcional en `config_moodle.json`).
- **Ficha de corrección automática por tarea (`rubrica_tarea.json`):** adaptación automática del enunciado y la plantilla del módulo para detectar modalidad (`codigo`, `practica_erp_sistema`, `memoria_analisis`, `mixta`) y checklist antes de corregir al primer alumno.
- **Auditor selectivo y columna de revisión (`evaluador.py`, `constantes_dam.py`, `informes_profesor.py`):** segunda pasada automática con razonamiento y renderizado completo en suspensos (`< 5,0`) o PDFs parcialmente fallidos, etiquetas `REVISAR` / `REVISION_MANUAL` en `resumen_calificaciones.csv` e `informe_grupo_profesor.html` manteniendo a todo el alumnado en el ZIP y CSV de Moodle.
- **Panel Central HTML (`panel_web.py`, `menu_central.html`, `Abrir_Panel_DAM.bat`):** consola en directo, token CSRF por sesión, HTTP Basic Auth obligatoria fuera de `localhost`, selector de perfil, tarjeta de estado de `PyMuPDF`, lista de alertas con botón de reevaluación individual (`--solo`) y editor modal de `rubrica_tarea.json`.
- **Modo servidor híbrido y Wake-on-LAN (`wol_gpu.py`, `GUIA_SERVIDOR_OPTIPLEX_7050.md`):** encendido remoto del PC con GPU y espera automática hasta que Ollama responda.
- **Retroalimentación natural en texto plano (`pdf_report.py`, `ollama_client.py`):** generación simultánea de PDF limpio y `<Alumno>_retroalimentacion.txt` sin marcas Markdown ni rastros de automatización.
- **Programaciones LOMLOE y generador de SdAs (`programaciones.py`, `generador_sda.py`):** detección automática de RAs/CEs, `cuaderno_LOMLOE_<MODULO>.csv` y generación de Situaciones de Aprendizaje `.docx`/`.md`/`.json` con metodología de Albert Bandura (cada docente indexa localmente sus `.docx` en `programaciones_dam.json`).
- **Sincronización con Moodle y Google Drive (`moodle_auto.py`, `moodle_io.py`, `sincronizar_drive.py`, `programar_tarea_windows.py`):** soporte de sesión web y API REST, detección de reentregas por hash, programación de tarea diaria en Windows y copia incremental a Google Drive sin credenciales.
- **Documentación completa y auditoría previa a GitHub:** `README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `docs/INSTALACION.md`, `docs/MANUAL_USUARIO.md`, `docs/ARQUITECTURA.md`, JSDoc en `menu_central.html`, Javadoc en ejemplos Java y docstrings estructurados en Python.

### Corregido
- **Pico de memoria de 50 MB por stream PDF en Windows (`pdf_extractor.py`):** eliminado el parámetro de tamaño máximo en `zlib.decompressobj().flush()`, que disparaba `MemoryError` con Ollama cargado y provocaba falsos ceros o pérdida de capturas.
- **Recuperación automática ante OOM de VRAM (`ollama_client.py`):** reducción escalonada de `num_ctx` y corrección de alcance de variables en reintentos.
- **Calibración de rúbricas (`plantillas_dam/sge.json`, `di.json`, `ipe.json`):** evitada la penalización por ausencia de archivos de código en prácticas funcionales de interfaz ERP/CRM.
- **Ejecución de tarea programada en Windows (`moodle_auto.py`):** restaurado el punto de entrada `if __name__ == "__main__":` y corregido el registro de `EvaluadorDAM_Moodle`.

### Seguridad
- Protección contra *ZIP-slip*, bombas de descompresión, enlaces simbólicos, inyección de fórmulas en CSV y *prompt injection* mediante delimitadores con *nonce* aleatorio.
- Cifrado de credenciales de Moodle con Windows DPAPI (`seguridad_windows.py`) o permisos `0600` en Linux, y bloqueo explícito de exposición sin Basic Auth en `panel_web.py`.
