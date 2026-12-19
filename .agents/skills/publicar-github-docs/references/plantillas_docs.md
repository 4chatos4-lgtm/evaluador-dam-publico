# Plantillas de documentación para `publicar-github-docs`

Guía de estructura para generar documentación clara, concreta y verificable con
el código real del proyecto. Evita texto de relleno o adjetivos exagerados.

---

## 1. `.gitignore` base recomendado

```gitignore
# Credenciales, estado local y sincronización
config_moodle.json
estado_moodle.json
.estado_drive_sync.json
.env
.env.*
*.pem
*.key

# Logs y temporales
*.log
*.tmp
*.bak

# Datos reales de alumnos, informes y entregas
evaluaciones_moodle/
informes_evaluacion/
SdAs_Repaso_Ampliacion/
*_evaluacion.pdf
*_retroalimentacion.txt
cuaderno_LOMLOE_*.csv
retroalimentacion_moodle.zip
calificaciones_moodle_relleno.csv

# Python y editores
__pycache__/
*.py[cod]
.venv/
venv/
.pytest_cache/
.vscode/
.idea/
.DS_Store
Thumbs.db
```

---

## 2. `README.md`

Estructura recomendada:

1. **Título y descripción en 2-3 líneas:** qué hace exactamente el proyecto y
   para quién es.
2. **Características principales:** lista breve (6-8 puntos concretos, solo lo
   que existe en código).
3. **Requisitos:** versión de Python, Ollama + modelos recomendados, requisitos
   de RAM/VRAM y dependencias opcionales (`pymupdf`).
4. **Inicio rápido:** 3-5 comandos reales verificados (clonar, configurar,
   lanzar panel o CLI, ejecutar tests).
5. **Documentación:** tabla con enlaces relativos a:
   - `docs/INSTALACION.md` (Guía de instalación)
   - `docs/MANUAL_USUARIO.md` (Manual de usuario)
   - `docs/ARQUITECTURA.md` (Arquitectura y módulos)
   - `CHANGELOG.md` (Historial de cambios)
   - `CONTRIBUTING.md` (Guía de contribución)
6. **Seguridad y privacidad:** qué archivos nunca se suben al repositorio y cómo
   se protegen las credenciales locales.
7. **Licencia.**

---

## 3. `CHANGELOG.md`

Formato *Keep a Changelog* (`https://keepachangelog.com/es-ES/1.1.0/`) con
versionado semántico (`MAJOR.MINOR.PATCH`):

- Sección `## [Unreleased]` opcional.
- Sección de la versión publicada `## [1.0.0] - AAAA-MM-DD` agrupada en:
  - `### Añadido`
  - `### Cambiado`
  - `### Corregido`
  - `### Seguridad`

---

## 4. `docs/INSTALACION.md`

Secciones concretas:

1. **Requisitos del sistema** (Windows 10/11, Linux/WSL, GPU/VRAM/RAM, Ollama).
2. **Instalación paso a paso:**
   - Descarga/clonado del repositorio.
   - Instalación de Ollama y descarga del modelo (`ollama pull gemma4:12b`).
   - Instalación opcional de `pymupdf` (`python -m pip install pymupdf`) y
     diferencia frente al modo Python puro.
3. **Configuración inicial de Moodle:** copiar `config_moodle.ejemplo.json` o
   lanzar `Configurar_Moodle.bat` / `python moodle_auto.py --configurar`.
4. **Automatización programada:** Windows Task Scheduler (`Programar_Evaluacion_Automatica.bat`)
   o `cron` en Linux.
5. **Despliegue remoto opcional (modo híbrido servidor + Wake-on-LAN):** enlace
   a la guía específica si existe (`GUIA_SERVIDOR_OPTIPLEX_7050.md`).
6. **Verificación de la instalación:** ejecutar `python test_evaluador.py`.

---

## 5. `docs/MANUAL_USUARIO.md`

Orientado al uso diario del profesor:

1. **Panel Central HTML (`Abrir_Panel_DAM.bat`):** explicación de cada bloque,
   selector de perfil (`rapido` día / `profundo` noche), estado de `PyMuPDF`,
   alertas de revisión y editor de `rubrica_tarea.json`.
2. **Flujo completo con Moodle:** descargar pendientes → revisar
   `informe_grupo_profesor.html` y `Estado Revisión` → reevaluar alumnos
   marcados si procede → subir `retroalimentacion_moodle.zip` y CSV relleno a
   Moodle.
3. **Evaluación local (carpetas fuera de Moodle) y CLI:** ejemplos de comandos
   reales de `evaluador.py` (`--plantilla`, `--perfil`, `--solo`,
   `--inspeccionar`, `--omitir-existentes`).
4. **Ficha de corrección por tarea (`rubrica_tarea.json`):** cómo se genera y
   cómo personalizar criterios y checklist.
5. **Cuadernos LOMLOE y Situaciones de Aprendizaje (SdA):** cómo actualizar
   programaciones y generar SdAs de repaso y ampliación.
6. **Solución de problemas frecuentes:** Ollama no responde / OOM de VRAM,
   PDFs vectoriales de *Print to PDF*, bloqueo de PDFs abiertos en Windows,
   sesión de Moodle caducada.

---

## 6. `docs/ARQUITECTURA.md`

1. **Diagrama de flujo en Mermaid** (`flowchart LR` o `flowchart TD` con nodos
   entrecomillados si contienen paréntesis).
2. **Tabla de módulos Python:** archivo, responsabilidad principal y entradas /
   salidas.
3. **Contratos de datos:** `config_moodle.json`, `rubrica_tarea.json`,
   `resumen_evaluaciones.json`, `resumen_calificaciones.csv`.
4. **Seguridad y pruebas:** cifrado DPAPI/permisos `0600`, CSRF + Basic Auth en
   `panel_web.py`, protección ZIP-slip y CSV-injection, y ejecución de
   `test_evaluador.py`.

---

## 7. `CONTRIBUTING.md`

1. Cómo preparar el entorno de desarrollo.
2. Cómo ejecutar la suite completa de pruebas (`python3 test_evaluador.py`) y el
   auditor antes de abrir PR o hacer push.
3. Reglas de estilo y compromiso de mantener compatibilidad sin dependencias
   obligatorias (solo opcionales con fallback).
4. Recordatorio estricto de no incluir jamás datos reales de alumnado ni
   credenciales en commits o tests.

---

## 8. Documentación en el código (Javadoc, JSDoc y docstrings Python)

Reglas generales:
- Documenta **módulos, clases y funciones/métodos públicos** con precisión; no
  inventes parámetros ni comportamientos y no modifiques lógica al documentar.
- Evita comentarios redundantes que solo repiten el nombre de la función.

### Javadoc (`.java` / `.kt`)

```java
/**
 * Evalúa una entrega de alumno aplicando la rúbrica configurada.
 *
 * @param alumno Nombre completo del alumno evaluado.
 * @param rubrica Lista de criterios con su peso máximo.
 * @return Resultado con calificación final y desglose por criterio.
 * @throws IllegalArgumentException Si la rúbrica está vacía o suma distinto de 10.
 */
public ResultadoEvaluacion evaluar(String alumno, List<Criterio> rubrica) { ... }
```

### JSDoc (`.js`, `.ts` y bloques `<script>` en `.html`)

```javascript
/**
 * Lanza una acción del Panel Central y comienza el seguimiento de su consola.
 *
 * @param {string} accion - Nombre de la acción permitida en el servidor.
 * @param {Object<string, any>} [params={}] - Parámetros adicionales (p. ej. perfil o tarea_id).
 * @returns {Promise<void>} Promesa resuelta al iniciar el trabajo o mostrar el mensaje inmediato.
 */
async function ejecutar(accion, params = {}) { ... }
```

### Docstrings estructurados en Python (`.py`, estilo Google)

```python
def despertar_y_esperar_ollama(
    mac: str,
    ollama_url: str,
    broadcast: str = "255.255.255.255",
    espera_max_s: int = 120,
) -> bool:
    """Envía un paquete mágico Wake-on-LAN y espera a que Ollama responda.

    Args:
        mac: Dirección MAC del equipo objetivo (formato AA:BB:CC:DD:EE:FF).
        ollama_url: URL base del servidor Ollama a verificar.
        broadcast: Dirección de difusión UDP para el paquete mágico.
        espera_max_s: Tiempo máximo de espera en segundos antes de desistir.

    Returns:
        True si Ollama responde correctamente dentro del plazo; False en caso contrario.

    Raises:
        ValueError: Si la dirección MAC no tiene un formato válido.
    """
```

