# Arquitectura del proyecto

## 1. Flujo general de datos

```mermaid
flowchart LR
    M["Moodle (Web / API)"] --> MA["moodle_auto.py"]
    L["Carpeta local / ZIP"] --> EV["evaluador.py"]
    MA -->|"descarga + organiza"| EV
    MA -.->|"Wake-on-LAN opcional"| WOL["wol_gpu.py"]

    EV --> LE["lector_entregas.py"]
    LE --> PDFE["pdf_extractor.py (PyMuPDF / puro)"]
    EV --> AN["analisis_entregas.py"]
    EV --> PR["programaciones.py (LOMLOE)"]
    EV <-->|"ficha + evaluación + auditoría"| OL["ollama_client.py"]
    OL <--> GPU["Ollama local (qwen2.5-coder:32b)"]

    EV --> PDFR["pdf_report.py (PDF + TXT plano)"]
    EV --> INF["informes_profesor.py (HTML + CSV + Cuaderno LOMLOE)"]
    EV --> MIO["moodle_io.py (ZIP + CSV Moodle)"]

    INF --> SDA["generador_sda.py (SdAs Bandura)"]
    INF --> DRV["sincronizar_drive.py (Google Drive)"]
    PW["panel_web.py + menu_central.html"] --> MA
    PW --> EV
    PW --> SDA
    PW --> DRV
```

## 2. Mapa de módulos Python

| Archivo | Responsabilidad principal |
|---|---|
| `evaluador.py` | Orquestador CLI: perfiles `rapido`/`profundo`, generación/carga de `rubrica_tarea.json`, detección de *prompt injection* (`detectar_posible_inyeccion_prompt()`, fuerza `REVISION_MANUAL`), auditoría selectiva de 2ª pasada y generación de salidas. |
| `ollama_client.py` | Cliente HTTP sin dependencias para `/api/chat` y `/api/tags`, `keep_alive` en raíz del payload, presupuesto estricto de `num_ctx` (`8192` por defecto; `12288` en perfil `profundo`), clamp estricto de `puntuacion_maxima` al peso de rúbrica, `timeout=600s`, auto-escalado ante OOM/timeout y fallback de visión (`OLLAMA_VISION_MODEL`). |
| `lector_entregas.py` | Recorre entregas de alumnos (código, `.pdf`, `.docx`, `.odt`, imágenes, `.zip`, `.rar`/`.7z`) con pre-validación *fail-closed* (`LC_ALL=C`, `lsar -l --` para `unar`), ratio máximo `100x` sobre `4 MB`, bloqueo de *ZIP-slip*/symlinks/hardlinks (sin `-snl`) y límites `MAX_ZIP_ENTRADAS`/`MAX_BYTES_TOTAL_ZIP`. |
| `pdf_extractor.py` | Extracción híbrida de PDFs: `PyMuPDF (fitz)` opcional (texto ordenado + renderizado selectivo a PNG) con parser completo en Python puro como respaldo. |
| `pdf_report.py` | Generador de PDFs en Python puro (formato por defecto `texto_plano` limpio, metadatos `/Info` neutros sin rutas locales) y guardado del archivo hermano `*_retroalimentacion.txt`. |
| `moodle_auto.py` | Sincronización automática de los módulos DAM con Moodle (sesión web `MoodleSession` o API REST), rotación de `moodle_auto.log` (`5 MB` -> `.log.1`), detección de reentregas por hash y ejecución incremental. |
| `moodle_io.py` | Lectura de enunciados (`.pdf`, `.docx`, `.odt`, `.html`, `.md`, `.txt`), descompresión segura con control de ratio `100x` sobre `4 MB` (`preparar_fuente_entregas`), empaquetado `retroalimentacion_moodle.zip` y relleno de `calificaciones_moodle_relleno.csv`. |
| `constantes_dam.py` | Catálogo oficial de módulos DAM, saneamiento anti-inyección CSV, escritura atómica de JSON y guardado de `resumen_calificaciones.csv` (con columna `Estado Revisión`). |
| `informes_profesor.py` | Genera `informe_grupo_profesor.html`/`.md` (con bloque superior de revisiones docentes, `html.escape` completo y saneamiento de clases CSS) y consolida `cuaderno_LOMLOE_<MODULO>.csv`. |
| `analisis_entregas.py` | Validación sintáctica previa (Python/JSON/XML/HTML/SQL/Java) y detección privada de similitudes textuales y de capturas duplicadas entre entregas. |
| `programaciones.py` | Indexa programaciones didácticas `.docx` en el archivo local `programaciones_dam.json` (generado por cada centro con `--reindexar`) y detecta automáticamente los RAs y CEs evaluados en cada tarea. |
| `generador_sda.py` | Genera Situaciones de Aprendizaje de repaso y ampliación (`.docx` OOXML puro, `.md`, `_rubrica.json` e índice maestro) con metodología Bandura. |
| `panel_web.py` / `menu_central.html` | Servidor HTTP local/remoto del Panel Central con control de red loopback/Tailscale (`--permitir-http-lan` explícito en LAN), CSRF (`hmac.compare_digest`), cabeceras de seguridad (CSP, `X-Frame-Options`, `nosniff`, `Referrer-Policy`), validación `Host`/`Origin`/`Sec-Fetch-Site`, límites `413`, rate-limit `429` en Basic Auth, validación de `alumno`/`mod_clave`, `cwd=base_dir`, consola en vivo (`smoke_test_ollama.py --solo-verificar`), alertas y editor de `rubrica_tarea.json`. |
| `lanzador_gui.py` | Aplicación de escritorio Tkinter para revisar/editar notas y comentarios manualmente y regenerar PDFs/TXTs/ZIP. |
| `wol_gpu.py` | Módulo Wake-on-LAN en Python estándar para despertar el PC con GPU y esperar a que Ollama responda. |
| `seguridad_windows.py` | Gestión de secretos *fail-closed*: cifrado nativo Windows DPAPI (`dpapi:...`) y fallback Base64 (`b64:`) solo con opt-in explícito (`EVALUADOR_PERMITIR_SECRETO_B64=1`), emitiendo `RuntimeWarning` al decodificar `b64:` o formatos heredados. |
| `programar_tarea_windows.py` | Registro y consulta de la tarea diaria `EvaluadorDAM_Moodle` en Windows Task Scheduler. |
| `sincronizar_drive.py` | Copia incremental a Google Drive mediante el CLI `gdrive` con opt-in explícito LOPDGDD (`--incluir-datos-alumnado`, `EVALUADOR_DRIVE_BACKUP_ALUMNADO=1` / `EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1`, `--solo-codigo`, `--dry-run`) y exclusión estricta (`_archivo_excluido_backup_codigo`, paridad con `auditar_repo.py`) en `evaluador-dam_ultimo.zip`. |
| `limpiar_datos.py` | Utilidad de retención LOPDGDD (`--raiz`, `--dias 365`, `--dry-run` por defecto, `--confirmar` para borrar) sobre datos antiguos de alumnado sin tocar código ni `config_moodle.json`. |
| `preparar_practica.py` | Crea `config_practica.json` y lanzador `.bat` para prácticas locales fuera de Moodle. |
| `smoke_test_ollama.py` | Script de diagnóstico sin modificar datos reales: verifica conectividad `/api/tags` y modelo (`--solo-verificar`), y opcionalmente latencia/`tok/s` en `/api/chat` con JSON Schema. |
| `generar_docs_html.py` | Generador sin dependencias del sitio estático navegable `docs/html/` (guías Markdown, API Python vía `ast`, JSDoc y Javadoc con buscador offline). |
| `test_evaluador.py` | Suite de 48 pruebas unitarias e integración con servidores mock locales (Moodle y Ollama), seguridad HTTP/CSP/red/secretos, accesibilidad WCAG/ARIA, validación `.rar`/`.7z`/`.tar`/ZIP ratio `100x`, rotación de log, clamp de rúbrica, *prompt injection*, opt-in/paridad Drive, limpieza LOPDGDD, metadatos PDF neutros, escape XSS y auditores con historial Git. |

## 3. Contratos de archivos principales

- **`rubrica_tarea.json`** (en la carpeta de cada tarea):
  - `modalidad`: `"codigo" | "practica_erp_sistema" | "memoria_analisis" | "mixta"`
  - `exige_codigo`: `bool`
  - `rubrica`: lista de `{nombre, peso, descripcion}` cuya suma coincide con `nota_maxima`.
  - `checklist_enunciado`: puntos verificables extraídos del enunciado.
  - `instrucciones_especificas`: reglas de corrección concretas de esa tarea.
- **`resumen_evaluaciones.json`** (en `informes_evaluacion/`): almacena cada evaluación completa, `estado_revision` (`""`, `"REVISAR"` o `"REVISION_MANUAL"`), `motivo_revision`, hashes de imágenes y, cuando hubo segunda pasada, el objeto privado `auditoria` (`nota_primera_pasada`, `nota_segunda_pasada`, `diferencia`).
- **`resumen_calificaciones.csv`**: delimitado por `;` con BOM UTF-8 (compatible con Excel en español) y columna `Estado Revisión`.

## 4. Seguridad, modelo de secretos y pruebas

- **Defensas ante contenido del alumnado:** las entregas se envuelven en delimitadores con *nonce* aleatorio para mitigar *prompt injection* (`ollama_client.py`) y `detectar_posible_inyeccion_prompt()` (`evaluador.py`) fuerza `REVISION_MANUAL` ante indicios de manipulación; `_construir_resultado()` impone clamp estricto de `puntuacion_maxima` al peso real de la rúbrica (`[0.0, p_max]`); las celdas CSV neutralizan prefijos de fórmula (`=`, `+`, `-`, `@`); la lectura de `.zip`/`.rar`/`.7z` (`lector_entregas.py`) aplica pre-validación *fail-closed* (`LC_ALL=C`, `lsar -l --` para `unar`, error si no verificable o `entradas == 0`), ratio máximo `100x` sobre `4 MB` (también en `moodle_io.preparar_fuente_entregas`), bloqueo de rutas absolutas, unidades Windows, `..`, symlinks/hardlinks (sin `-snl`) y separador `--`; `pdf_report.compilar_pdf()` emite metadatos `/Info` neutros (`/Author ()`, `/Creator (Evaluador DAM)`, `/Producer (Evaluador DAM)`); y `generar_informe_grupo()` (`informes_profesor.py`) aplica `html.escape` completo y restringe clases CSS de nivel a `{"alto", "medio", "bajo"}`.
- **LOPDGDD, retención y copia en Drive:** `sincronizar_drive.py` omite por defecto datos de alumnado (opt-in explícito con `--incluir-datos-alumnado`, `EVALUADOR_DRIVE_BACKUP_ALUMNADO=1` o alias `EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1`; `--solo-codigo` anula el entorno y `--dry-run` simula sin red ni estado) y filtra `evaluador-dam_ultimo.zip` mediante `_archivo_excluido_backup_codigo()` (paridad con `auditar_repo.py`, incluyendo `programaciones_dam.json`); `moodle_auto.py` rota `moodle_auto.log` a `.log.1` al alcanzar `5 MB`; `limpiar_datos.py` facilita la retención anual (`--dias 365`, `--dry-run` por defecto, `--confirmar`). La política de seguridad y reporte privado reside en `SECURITY.md`.
- **Aislamiento de Ollama:** mantén Ollama en `127.0.0.1` o restringido por firewall exclusivamente a Tailscale / IP fija del OptiPlex (nunca expuesto en `0.0.0.0` a la red del centro).
- **Modelo de secretos:**
  - **Windows:** cifrado nativo **DPAPI** (`dpapi:...`) ligado a la cuenta del sistema.
  - **Linux / Ubuntu Server:** variables de entorno `MOODLE_TOKEN` / `MOODLE_PASSWORD` (o `EnvironmentFile` `0600`) con prioridad sobre `config_moodle.json` en `moodle_auto.py`.
  - **Fallback Base64 (`b64:`):** desactivado por defecto (*fail-closed*). Exige opt-in explícito (`EVALUADOR_PERMITIR_SECRETO_B64=1` o confirmación en `--configurar`) y `chmod 0600`. Base64 es codificación reversible, **no cifrado**.
- **Endurecimiento del Panel Central (`panel_web.py`):**
  - `crear_servidor()` exige `--auth-usuario` y `PANEL_DAM_PASSWORD` fuera de loopback (`127.0.0.1`/`::1`). Además, solo permite escucha sin TLS en loopback y en direcciones **Tailscale** (`100.64.0.0/10`); cualquier otra IP requiere `--permitir-http-lan` explícito (emite `RuntimeWarning` y aviso en `stderr` porque HTTP Basic Auth viajaría en claro).
  - Verificación CSRF en tiempo constante (`hmac.compare_digest`).
  - Cabeceras HTTP en todas las respuestas (incluidos errores): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` y `Content-Security-Policy` (incluyendo `object-src 'none'`, `base-uri 'none'`, `form-action 'self'` y `frame-ancestors 'none'`).
  - Validación de `Host` (anti-DNS-rebinding), `Origin` y rechazo de `Sec-Fetch-Site: cross-site` en `POST`.
  - Validación de `Content-Length` (`400` inválido/negativo, `413` > `262144` bytes en `/api/rubrica` o > `65536` bytes en `/api/ejecutar`) y exigencia de cuerpo JSON objeto (`dict`).
  - Rate-limiting por IP en HTTP Basic Auth: `429 Too Many Requests` con `Retry-After` tras 5 fallos en 60 s.
  - Validación de `alumno` (rechaza `-` inicial, `/`, `\`, `..`, `\n`, `\r`, `\x00`) y de `mod_clave` (`^[a-z0-9_]+$` con `resolve()` acotado a `plantillas_dam`); `cwd=base_dir` fijo en `_construir_accion`.
  - Acción `probar_ollama` mediante invocación directa de `smoke_test_ollama.py --solo-verificar` (sin `python -c`).
- **Auditorías, CI y licencia:**
  - `.agents/skills/ciberseguridad-proyecto/scripts/auditar_seguridad.py --repo . --auditar-historial` (análisis estático AST/regex, regla `_auditar_config_json()`, permisos `0600`, secretos e historial `git log --all`; opción `--estricto-pii`).
  - `.agents/skills/publicar-github-docs/scripts/auditar_repo.py --repo . --exigir-docs --comprobar-doc-codigo --auditar-historial` (incluye regla `_auditar_config_json()`).
  - `.agents/skills/accesibilidad-proyecto/scripts/auditar_accesibilidad.py --repo .` (auditoría WCAG 2.1/2.2, WAI-ARIA, ICT móvil y usabilidad básica en HTML/CSS).
  - `.github/workflows/ci.yml`: matriz `ubuntu-latest`/`windows-latest` con Python `3.11` y `3.12` con acciones fijadas por commit SHA-1 ejecutando `gitleaks/gitleaks-action` (Linux, `fetch-depth: 0`), `unittest` (48 tests), ambos auditores y `generar_docs_html.py`; `.github/dependabot.yml` actualiza semanalmente `github-actions` y `pip`. Se recomienda activar **GitHub Secret Scanning + Push Protection**, **CodeQL Default setup** y **Branch Protection** en `main` (*Require status checks*: `verificar`).
  - Licencia **MIT** (`LICENSE` y `pyproject.toml`). Lanzador Linux/macOS: `abrir_panel_dam.sh`.
