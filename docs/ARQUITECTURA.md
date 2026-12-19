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
| `evaluador.py` | Orquestador CLI: perfiles `rapido`/`profundo`, generación/carga de `rubrica_tarea.json`, auditoría selectiva de 2ª pasada y generación de salidas. |
| `ollama_client.py` | Cliente HTTP sin dependencias para `/api/chat` y `/api/tags`, `keep_alive` en raíz del payload, presupuesto estricto de `num_ctx` (`8192` por defecto; `12288` en perfil `profundo`), `timeout=600s`, auto-escalado ante OOM/timeout y fallback de visión (`OLLAMA_VISION_MODEL`). |
| `lector_entregas.py` | Recorre entregas de alumnos (código, `.pdf`, `.docx`, `.odt`, imágenes, `.zip`, `.rar`/`.7z`) con protección contra *ZIP-slip*, *ZIP-bombs* y enlaces simbólicos. |
| `pdf_extractor.py` | Extracción híbrida de PDFs: `PyMuPDF (fitz)` opcional (texto ordenado + renderizado selectivo a PNG) con parser completo en Python puro como respaldo. |
| `pdf_report.py` | Generador de PDFs en Python puro (formato por defecto `texto_plano` limpio para el alumno) y guardado del archivo hermano `*_retroalimentacion.txt`. |
| `moodle_auto.py` | Sincronización automática de los módulos DAM con Moodle (sesión web `MoodleSession` o API REST), detección de reentregas por hash y ejecución incremental. |
| `moodle_io.py` | Lectura de enunciados (`.pdf`, `.docx`, `.odt`, `.html`, `.md`, `.txt`), empaquetado `retroalimentacion_moodle.zip` y relleno de `calificaciones_moodle_relleno.csv`. |
| `constantes_dam.py` | Catálogo oficial de módulos DAM, saneamiento anti-inyección CSV, escritura atómica de JSON y guardado de `resumen_calificaciones.csv` (con columna `Estado Revisión`). |
| `informes_profesor.py` | Genera `informe_grupo_profesor.html`/`.md` (con bloque superior de revisiones docentes) y consolida `cuaderno_LOMLOE_<MODULO>.csv`. |
| `analisis_entregas.py` | Validación sintáctica previa (Python/JSON/XML/HTML/SQL/Java) y detección privada de similitudes textuales y de capturas duplicadas entre entregas. |
| `programaciones.py` | Indexa programaciones didácticas `.docx` en el archivo local `programaciones_dam.json` (generado por cada centro con `--reindexar`) y detecta automáticamente los RAs y CEs evaluados en cada tarea. |
| `generador_sda.py` | Genera Situaciones de Aprendizaje de repaso y ampliación (`.docx` OOXML puro, `.md`, `_rubrica.json` e índice maestro) con metodología Bandura. |
| `panel_web.py` / `menu_central.html` | Servidor HTTP local/remoto del Panel Central con CSRF, HTTP Basic Auth obligatoria fuera de loopback, consola en vivo, alertas de revisión y editor de `rubrica_tarea.json`. |
| `lanzador_gui.py` | Aplicación de escritorio Tkinter para revisar/editar notas y comentarios manualmente y regenerar PDFs/TXTs/ZIP. |
| `wol_gpu.py` | Módulo Wake-on-LAN en Python estándar para despertar el PC con GPU y esperar a que Ollama responda. |
| `seguridad_windows.py` | Cifrado local de credenciales con Windows DPAPI (`CryptProtectData`). |
| `programar_tarea_windows.py` | Registro y consulta de la tarea diaria `EvaluadorDAM_Moodle` en Windows Task Scheduler. |
| `sincronizar_drive.py` | Copia incremental a Google Drive mediante el CLI `gdrive` excluyendo credenciales y cachés. |
| `preparar_practica.py` | Crea `config_practica.json` y lanzador `.bat` para prácticas locales fuera de Moodle. |
| `smoke_test_ollama.py` | Script de diagnóstico sin modificar datos reales: verifica conectividad `/api/tags`, disponibilidad del modelo objetivo, latencia y `tok/s` en `/api/chat` con salida JSON válida. |
| `generar_docs_html.py` | Generador sin dependencias del sitio estático navegable `docs/html/` (guías Markdown, API Python vía `ast`, JSDoc y Javadoc con buscador offline). |
| `test_evaluador.py` | Suite de 32 pruebas unitarias e integración con servidores mock locales (Moodle y Ollama). |

## 3. Contratos de archivos principales

- **`rubrica_tarea.json`** (en la carpeta de cada tarea):
  - `modalidad`: `"codigo" | "practica_erp_sistema" | "memoria_analisis" | "mixta"`
  - `exige_codigo`: `bool`
  - `rubrica`: lista de `{nombre, peso, descripcion}` cuya suma coincide con `nota_maxima`.
  - `checklist_enunciado`: puntos verificables extraídos del enunciado.
  - `instrucciones_especificas`: reglas de corrección concretas de esa tarea.
- **`resumen_evaluaciones.json`** (en `informes_evaluacion/`): almacena cada evaluación completa, `estado_revision` (`""`, `"REVISAR"` o `"REVISION_MANUAL"`), `motivo_revision`, hashes de imágenes y, cuando hubo segunda pasada, el objeto privado `auditoria` (`nota_primera_pasada`, `nota_segunda_pasada`, `diferencia`).
- **`resumen_calificaciones.csv`**: delimitado por `;` con BOM UTF-8 (compatible con Excel en español) y columna `Estado Revisión`.

## 4. Seguridad y pruebas

- **Aislamiento de entradas no confiables:** las entregas del alumnado se envuelven en delimitadores con *nonce* aleatorio para mitigar *prompt injection*; las celdas CSV neutralizan prefijos de fórmula (`=`, `+`, `-`, `@`); la lectura de ZIP/RAR bloquea rutas con `..`, enlaces simbólicos y bombas de descompresión.
- **Acceso remoto al panel:** `crear_servidor()` lanza `ValueError` si se intenta enlazar fuera de `127.0.0.1`/`::1` sin `--auth-usuario` y `PANEL_DAM_PASSWORD`.
- **Verificación continua:** `python3 test_evaluador.py` valida de extremo a extremo extracción PDF, presupuesto de contexto, reintentos OOM, auditor selectivo, generación de SdAs, Wake-on-LAN y endpoints del panel web.
