# Evaluador DAM · Corrección local con Ollama, Moodle y LOMLOE

Sistema local en Python (sin dependencias obligatorias) para descargar, corregir y calificar entregas del alumnado de **1º y 2º de DAM** de forma automática, con modelos locales de Ollama (`qwen2.5-coder:32b` por defecto, con soporte de `OLLAMA_MODEL` y modelo multimodal opcional para capturas), generando informes PDF en texto plano natural, retroalimentación lista para subir a Moodle, cuadernos acumulados LOMLOE (RA/CE) y Situaciones de Aprendizaje (SdA) de repaso y ampliación.

## Características principales

- **Evaluación local de código, documentos e imágenes:** analiza código fuente (Java, Python, SQL, HTML/CSS/JS, XML, Bash), documentos `.pdf`, `.docx`, `.odt`, imágenes sueltas (con modelo multimodal opcional vía `OLLAMA_VISION_MODEL`) y archivos `.zip`/`.rar`/`.7z`.
- **Lectura híbrida de PDFs:** usa `PyMuPDF (fitz)` opcionalmente (texto en orden de lectura + renderizado selectivo a PNG de páginas con capturas o diagramas) con respaldo automático en Python puro.
- **Perfiles de inferencia:** perfil `rapido` (`8K ctx`, sin pensamiento, optimizado para `qwen2.5-coder:32b` híbrido) y perfil `profundo` (`12K ctx` + razonamiento) para la tarea programada nocturna.
- **Ficha de corrección por tarea (`rubrica_tarea.json`):** adapta automáticamente la rúbrica del módulo al enunciado concreto antes de corregir al primer alumno y permite editarla desde el Panel HTML.
- **Red de seguridad docente:** auditor selectivo de segunda pasada en suspensos (`< 5,0`) o entregas dudosas, etiqueta `REVISION_MANUAL` ante PDFs corruptos/ilegibles y columna `Estado Revisión` en `resumen_calificaciones.csv` e `informe_grupo_profesor.html`.
- **Integración con Moodle:** sincronización por sesión web o API REST, descarga por `Módulo/Tarea`, generación de `retroalimentacion_moodle.zip`, relleno automático de `calificaciones_moodle_relleno.csv` y detección de reentregas.
- **Retroalimentación natural y transparente:** PDFs y archivos `.txt` redactados en texto plano sin marcas artificiales ni menciones a IA o herramientas de corrección.
- **Programaciones LOMLOE y SdAs:** vinculación automática con RAs y CEs oficiales (`cuaderno_LOMLOE_<MODULO>.csv`) y generador de Situaciones de Aprendizaje `.docx`/`.md`/`.json` bajo la metodología de aprendizaje social de Albert Bandura.
- **Panel Central HTML y soporte remoto:** servidor local (`panel_web.py`) endurecido con CSRF (`hmac.compare_digest`), cabeceras CSP/`X-Frame-Options: DENY`/`nosniff`/`Referrer-Policy`, validación `Host`/`Origin`/`Sec-Fetch-Site`, límites de payload (`413`), HTTP Basic Auth obligatoria fuera de `localhost` con rate-limit (`429`), Wake-on-LAN (`wol_gpu.py`) y copia incremental a Google Drive (`sincronizar_drive.py`).

## Requisitos

- **Python 3.11+** (funciona con biblioteca estándar; `pip install pymupdf` recomendado para lectura óptima de PDFs).
- **Ollama** instalado en local o accesible en red LAN/VPN con **`qwen2.5-coder:32b`** (o cualquier otro modelo de 14B/MoE/multimodal configurado vía `OLLAMA_MODEL` o `config_moodle.json`).
- **Hardware orientativo (híbrido GPU/RAM):** GPU NVIDIA con 12 GB de VRAM (p. ej. RTX 3060) + **32 GB de RAM DDR3-1600**.
- **Opcional:** `7-Zip` / `unrar` para descomprimir `.rar`/`.7z`, `gemma4:12b` vía `OLLAMA_VISION_MODEL` para entregas basadas en capturas y CLI `gdrive` para copia diaria a Google Drive.

### Modelos recomendados según hardware (VRAM / RAM)

| Hardware disponible | Modelo recomendado | Notas | Comando de arranque |
|---|---|---|---|
| **8 GB VRAM** | `qwen2.5-coder:7b` | Cabe íntegro en VRAM; opción ligera para equipos modestos | `OLLAMA_MODEL=qwen2.5-coder:7b python3 panel_web.py` |
| **12 GB VRAM** | `qwen2.5-coder:14b` *(o `gemma4:12b` con visión)* | Buen equilibrio en VRAM; `gemma4:12b` si se requieren capturas | `OLLAMA_MODEL=qwen2.5-coder:14b python3 panel_web.py` |
| **12 GB VRAM + 32 GB RAM (híbrido)** | `qwen2.5-coder:32b` *(por defecto)* | `Q4_K_M` (~20 GB repartidos GPU/RAM); `num_ctx=8192`, `keep_alive=15m`, `timeout=600` | `OLLAMA_MODEL=qwen2.5-coder:32b python3 panel_web.py` |
| **24+ GB VRAM** | `qwen2.5-coder:32b` | Cabe completo en VRAM; admite contexto ampliado sin reparto a RAM | `OLLAMA_MODEL=qwen2.5-coder:32b OLLAMA_NUM_CTX=12288 python3 panel_web.py` |

> **Nota sobre rendimiento híbrido VRAM/RAM (`qwen2.5-coder:32b`):** el modelo en `Q4_K_M` ocupa ~20 GB, por lo que reparte capas entre los 12 GB de VRAM de la RTX 3060 y la RAM DDR3-1600. La generación se sitúa aproximadamente en **2–4 tok/s** y la carga inicial tarda varios segundos. Por eso se fija `num_ctx=8192` (evita saturar la RAM con la KV-cache), `keep_alive=15m` (mantiene el modelo residente entre alumnos) y `timeout=600` s. Puedes verificar el reparto GPU/RAM en vivo con `ollama ps` o cambiar en cualquier momento de modelo ajustando `OLLAMA_MODEL`.

## Variables de entorno soportadas

| Variable | Valor por defecto | Descripción |
|---|---|---|
| `OLLAMA_HOST` | `http://localhost:11434` | URL base del servidor Ollama |
| `OLLAMA_MODEL` | `qwen2.5-coder:32b` | Modelo principal de evaluación (sobrescribe plantillas y JSON) |
| `OLLAMA_NUM_CTX` | `8192` | Ventana de contexto máxima en tokens (mínimo `2048`) |
| `OLLAMA_KEEP_ALIVE` | `15m` | Tiempo que Ollama mantiene cargado el modelo entre alumnos |
| `OLLAMA_TIMEOUT` | `600` | Timeout HTTP de petición en segundos (mínimo `30`) |
| `OLLAMA_TEMPERATURE` | `0.15` | Temperatura determinista para evaluación con rúbrica (`0.0`–`2.0`) |
| `OLLAMA_VISION_MODEL` | `""` (vacío) | Modelo multimodal opcional (ej. `gemma4:12b`) si una entrega trae capturas |
| `MOODLE_TOKEN` | `""` (vacío) | Token API REST de Moodle (prioridad sobre `config_moodle.json`) |
| `MOODLE_PASSWORD` | `""` (vacío) | Contraseña de sesión web Moodle (prioridad sobre `config_moodle.json`) |
| `EVALUADOR_PERMITIR_SECRETO_B64` | `""` (desactivado) | Opt-in explícito (`1`) para permitir guardar secretos `b64:` sin DPAPI (NO es cifrado) |
| `EVALUADOR_DRIVE_BACKUP_ALUMNADO` | `""` (desactivado) | Opt-in explícito (`1`) en `sincronizar_drive.py` para incluir datos de alumnado (alias: `EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1`) |
| `EVALUADOR_DAM_CENTRO` | `"Centro Educativo (FP · DAM)"` | Nombre del centro mostrado en el Panel Central y en las SdA generadas |
| `EVALUADOR_DAM_DATA_DIR` | `""` (vacío) | Carpeta raíz opcional de datos (`evaluaciones_moodle`, `SdAs_Repaso_Ampliacion`, etc.) |
| `EVALUADOR_DRIVE_ROOT_ID` | `""` (vacío) | ID de carpeta raíz en Google Drive (alternativa a `drive_root_folder_id` en `config_moodle.json`) |
| `EVALUADOR_DRIVE_INFORMES_ID` | `""` (vacío) | ID de carpeta de informes en Google Drive (alternativa a `drive_informes_folder_id`) |
| `EVALUADOR_DRIVE_SDAS_ID` | `""` (vacío) | ID opcional de carpeta de SdAs en Google Drive (enlace en cabecera del panel) |

En `config_moodle.json` también puedes añadir los campos opcionales `"centro"`, `"drive_root_folder_id"`, `"drive_informes_folder_id"` y `"drive_sdas_folder_id"` (ver `config_moodle.ejemplo.json`).

## Inicio rápido

```bash
# 1. Descargar el modelo principal (y opcionalmente uno multimodal para capturas)
ollama pull qwen2.5-coder:32b
# Opcional: ollama pull gemma4:12b

# 2. Verificar conectividad, disponibilidad del modelo y velocidad real
python smoke_test_ollama.py
# En otra terminal puedes comprobar el reparto GPU/RAM con:
ollama ps

# 3. (Opcional recomendado) Activar el motor PyMuPDF para PDFs con capturas
python -m pip install pymupdf

# 4. Verificar la instalación con la suite de pruebas (48 tests)
python3 test_evaluador.py

# 5. Configurar la conexión a Moodle (DPAPI en Windows; variables MOODLE_* o opt-in b64 en Linux)
python3 moodle_auto.py --configurar

# 6. (Opcional) Indexar tus programaciones didácticas .docx en programaciones_dam.json local
python3 programaciones.py --reindexar --carpeta /ruta/a/tus/programaciones_docx

# 7. Abrir el Panel Central HTML en http://127.0.0.1:8765
./abrir_panel_dam.sh   # Linux/macOS (o: python3 panel_web.py)
```

En Windows dispones también de lanzadores directos (`.bat`), entre ellos `Abrir_Panel_DAM.bat`, `Configurar_Moodle.bat`, `Sincronizar_y_Evaluar_Moodle.bat`, `Evaluador_DAM.bat` y `Programar_Evaluacion_Automatica.bat`. En Linux/macOS puedes usar `./abrir_panel_dam.sh`.

## Documentación

| Documento | Contenido |
|---|---|
| [Documentación navegable HTML](docs/html/index.html) | Sitio estático navegable con guías + API Python/JSDoc/Javadoc y buscador (`python generar_docs_html.py`) |
| [Guía de instalación](docs/INSTALACION.md) | Requisitos, Ollama, `PyMuPDF`, Moodle, tarea nocturna de Windows y cron |
| [Manual de usuario](docs/MANUAL_USUARIO.md) | Panel Central HTML, perfiles día/noche, `rubrica_tarea.json`, Moodle, LOMLOE y SdAs |
| [Arquitectura y módulos](docs/ARQUITECTURA.md) | Mapa de módulos Python, diagrama de flujo, formatos JSON/CSV y seguridad |
| [Guía servidor OptiPlex 7050](GUIA_SERVIDOR_OPTIPLEX_7050.md) | Despliegue híbrido 24/7 con Ubuntu Server, Tailscale y Wake-on-LAN |
| [Historial de cambios](CHANGELOG.md) | Versiones y mejoras incorporadas |
| [Guía de contribución](CONTRIBUTING.md) | Tests, convenciones de código, JSDoc/docstrings y reglas de privacidad |

## Seguridad, privacidad e integración continua

- **Modelo de secretos:**
  - **Windows:** cifrado nativo **DPAPI** (`dpapi:...`) vinculado al usuario del equipo.
  - **Linux / Ubuntu Server:** usa variables de entorno `MOODLE_TOKEN` / `MOODLE_PASSWORD` (o un `EnvironmentFile` con permisos `0600`), que tienen prioridad sobre `config_moodle.json`.
  - **Fallback Base64 (`b64:`):** desactivado por defecto (*fail-closed*). Requiere opt-in explícito (`EVALUADOR_PERMITIR_SECRETO_B64=1` o confirmación en `--configurar`). **Base64 es codificación reversible, NO cifrado**; protege `config_moodle.json` con `chmod 0600`.
- **Exposición en red segura (`panel_web.py`):** escucha por defecto en loopback (`127.0.0.1`/`::1`) y permite direcciones **Tailscale** (`100.64.0.0/10`) con HTTP Basic Auth obligatoria; fuera de loopback/Tailscale se bloquea salvo opt-in explícito `--permitir-http-lan` (emite `RuntimeWarning` por HTTP en claro).
- **Ollama aislado:** mantén Ollama escuchando en **`127.0.0.1`** o restringido por firewall exclusivamente a la interfaz Tailscale / IP fija del OptiPlex (nunca abierto en `0.0.0.0` a la red del centro).
- **Defensas ante contenido del alumnado:** delimitadores con *nonce* aleatorio contra *prompt injection* (`ollama_client.py`), detección `detectar_posible_inyeccion_prompt()` que fuerza `REVISION_MANUAL` (`evaluador.py`), clamp estricto de `puntuacion_maxima` al peso real de la rúbrica (`ollama_client.py`), validación pre-extracción *fail-closed* anti-*zip-slip*/anti-*symlink/hardlink*/anti-*zip-bomb* (ratio `100x` sobre `4 MB`, `LC_ALL=C`, sin `-snl`) en `.zip`/`.rar`/`.7z`/`tar` (`lector_entregas.py`) y en `moodle_io.py` (`preparar_fuente_entregas`), metadatos PDF neutros sin rutas locales (`/Author ()`, `/Creator (Evaluador DAM)`, `/Producer (Evaluador DAM)` en `pdf_report.py`), rotación automática de `moodle_auto.log` a `5 MB` (`.log.1`) y `html.escape` completo + saneamiento de clases CSS en `informes_profesor.py`.
- **LOPDGDD y retención de datos:** `sincronizar_drive.py` excluye por defecto cualquier dato de alumnado (opt-in explícito con `--incluir-datos-alumnado`, `EVALUADOR_DRIVE_BACKUP_ALUMNADO=1` o alias `EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1`; soporta `--solo-codigo` y `--dry-run`) y endurece `evaluador-dam_ultimo.zip` con `_archivo_excluido_backup_codigo()` (paridad con `auditar_repo.py`, incluyendo `programaciones_dam.json`). Para retención anual se incluye `limpiar_datos.py` (`--dias 365`, `--dry-run` por defecto, borrado solo con `--confirmar`). Consulta `SECURITY.md` para reporte privado y modelo de amenazas.
- **Exclusiones Git:** las credenciales (`config_moodle.json`), el estado local (`estado_moodle.json`, `.estado_drive_sync.json`), los logs (`*.log`) y todas las entregas, informes PDF/TXT y cuadernos de notas del alumnado están excluidos mediante `.gitignore`.
- **Auditorías automatizadas:**
  - `.agents/skills/publicar-github-docs/scripts/auditar_repo.py --repo . --exigir-docs --comprobar-doc-codigo --auditar-historial` (enlaces, docstrings/JSDoc/Javadoc, ficheros prohibidos, regla `_auditar_config_json()`, secretos e historial `git log --all`).
  - `.agents/skills/ciberseguridad-proyecto/scripts/auditar_seguridad.py --repo . --auditar-historial` (análisis estático AST/regex Python, regla `_auditar_config_json()`, permisos `0600`, secretos e historial Git; admite `--estricto-pii`).
  - `.agents/skills/accesibilidad-proyecto/scripts/auditar_accesibilidad.py --repo .` (auditoría WCAG 2.1/2.2, WAI-ARIA, ICT móvil y usabilidad básica en HTML/CSS con `html.parser`).
- **CI multiplataforma, Dependabot y GitHub:** `.github/workflows/ci.yml` fija todas las acciones por commit SHA-1 (`actions/checkout`, `gitleaks/gitleaks-action`, `actions/setup-python`) y ejecuta Gitleaks (historial completo en Linux), `unittest` (48 tests), ambos auditores con `--auditar-historial` y `generar_docs_html.py` en `ubuntu-latest` y `windows-latest` (Python `3.11` y `3.12`). `.github/dependabot.yml` actualiza semanalmente `github-actions` y `pip`. Se recomienda activar **GitHub Secret Scanning + Push Protection**, **CodeQL Default setup** y **Branch Protection** en `main` (*Require status checks*: `verificar`).

## Uso y licencia

Versión pública portable pensada para que cualquier docente de DAM pueda usarla en local con sus propias programaciones, credenciales y modelos de Ollama. Distribuida bajo licencia **MIT** (Copyright © 2026 `4chatos4-lgtm`). Consulta el archivo `LICENSE` en la raíz del repositorio.
