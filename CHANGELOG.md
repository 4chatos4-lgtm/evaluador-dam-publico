# Historial de cambios (Changelog)

Todas las novedades relevantes de este proyecto se documentan siguiendo el formato [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y versionado semántico.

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
