# Guía de instalación

Esta guía detalla cómo instalar y configurar **Evaluador DAM** en Windows 10/11 o Linux/WSL.

## 1. Requisitos previos

- **Python 3.11 o superior** accesible en el `PATH` (`python --version` en Windows, `python3 --version` en Linux).
- **Ollama** instalado y funcionando en local o en un equipo accesible por red LAN/Tailscale.
- **Hardware recomendado (entorno híbrido GPU/RAM):**
  - GPU NVIDIA con **12 GB de VRAM** (ej. RTX 3060).
  - **32 GB de RAM DDR3-1600** (o 16–28 GB si usas modelos de 12B–14B) para alojar las capas desbordadas de `qwen2.5-coder:32b` (~20 GB en `Q4_K_M`).
- **Opcional recomendado:** librería `pymupdf` (`fitz`) para lectura limpia de PDFs y renderizado nítido de capturas/páginas vectoriales.
- **Opcional para comprimidos `.rar`/`.7z`:** `7-Zip` en Windows o `7zip` / `unrar` en Linux.

## 2. Descargar el repositorio

```bash
git clone <URL_DE_TU_REPOSITORIO_PRIVADO> evaluador-dam
cd evaluador-dam
```

## 3. Instalar Ollama y el modelo principal (y visión opcional)

1. Instala Ollama desde [https://ollama.com](https://ollama.com).
2. Descarga el modelo principal según tu hardware (por defecto `qwen2.5-coder:32b`, y opcionalmente `gemma4:12b` para capturas):
   ```bash
   ollama pull qwen2.5-coder:32b
   # Opcional para capturas/imágenes:
   ollama pull gemma4:12b
   ```

   | Hardware disponible | Modelo recomendado | Variable de entorno |
   |---|---|---|
   | **8 GB VRAM** | `qwen2.5-coder:7b` | `OLLAMA_MODEL=qwen2.5-coder:7b` |
   | **12 GB VRAM** | `qwen2.5-coder:14b` *(o `gemma4:12b` con visión)* | `OLLAMA_MODEL=qwen2.5-coder:14b` |
   | **12 GB VRAM + 32 GB RAM (híbrido)** | `qwen2.5-coder:32b` *(por defecto)* | `OLLAMA_MODEL=qwen2.5-coder:32b` |
   | **24+ GB VRAM** | `qwen2.5-coder:32b` (contexto ampliado) | `OLLAMA_MODEL=qwen2.5-coder:32b OLLAMA_NUM_CTX=12288` |

3. Verifica conectividad, disponibilidad del modelo y velocidad real:
   ```bash
   python smoke_test_ollama.py --solo-verificar   # Solo conectividad y modelo (sin inferencia)
   python smoke_test_ollama.py                    # Prueba completa con JSON y tok/s
   ollama ps
   ```

> **Seguridad de red:** mantén Ollama escuchando en **`127.0.0.1`** o restringido por firewall exclusivamente a la IP fija del OptiPlex / interfaz Tailscale (nunca abierto en `0.0.0.0` a la red del centro).

> **Nota sobre WSL2 + Windows:** si usas Ollama instalado en Windows y ejecutas scripts desde WSL, desactiva cualquier servicio Ollama duplicado dentro de WSL (`sudo snap stop --disable ollama`) y apunta `--ollama-url` a la puerta de enlace del host Windows (p. ej. `http://192.168.128.1:11434`).

## 4. Activar `PyMuPDF` (opcional pero muy recomendado)

El evaluador funciona sin dependencias externas, pero instalar `pymupdf` mejora la extracción de texto en orden de lectura y permite renderizar páginas completas de PDFs escaneados o generados con *Microsoft Print to PDF*:

```powershell
python -m pip install pymupdf
```

Si `pymupdf` no está instalado, el sistema utiliza automáticamente el parser integrado en Python puro sin cambiar ningún comando.

## 5. Configurar la conexión con Moodle

Ejecuta el asistente interactivo (Windows: doble clic en `Configurar_Moodle.bat`):

```bash
python moodle_auto.py --configurar
```

El asistente crea `config_moodle.json` (excluido de Git en `.gitignore`) siguiendo un modelo de secretos *fail-closed*:
- En **Windows**, el token o contraseña se cifra con **Windows DPAPI** (`dpapi:...`, solo descifrable por tu usuario en ese PC).
- En **Linux / macOS / Ubuntu Server**, no hay DPAPI: se recomienda dejar el secreto vacío en `config_moodle.json` y definir **`MOODLE_TOKEN`** (API REST) o **`MOODLE_PASSWORD`** (sesión web) como variables de entorno o en un `EnvironmentFile` con permisos `0600`. Ambas variables tienen prioridad sobre `config_moodle.json`.
- El guardado en **Base64 (`b64:`)** requiere opt-in explícito (confirmación interactiva en `--configurar` o `EVALUADOR_PERMITIR_SECRETO_B64=1`) y se protege con `chmod 0600`. **Base64 es codificación reversible, NO cifrado.**

Puedes consultar [config_moodle.ejemplo.json](../config_moodle.ejemplo.json) para ver todos los campos disponibles, incluidos los perfiles y Wake-on-LAN:

- `modelo`: modelo por defecto (`"qwen2.5-coder:32b"`, sobrescribible con `OLLAMA_MODEL`).
- `modelo_vision`: modelo multimodal opcional para entregas con capturas (`"gemma4:12b"`, sobrescribible con `OLLAMA_VISION_MODEL`).
- `num_ctx`: ventana de contexto en tokens (`8192`, sobrescribible con `OLLAMA_NUM_CTX`).
- `keep_alive`: tiempo que el modelo permanece cargado entre alumnos (`"15m"`, sobrescribible con `OLLAMA_KEEP_ALIVE`).
- `timeout`: tiempo máximo HTTP por petición en segundos (`600`, sobrescribible con `OLLAMA_TIMEOUT`).
- `modelo_profundo`: modelo opcional para el perfil nocturno `profundo` (déjalo `""` para reutilizar `modelo` con `num_ctx=12288` y `pensamiento=true`).
- `perfil_defecto`: `"rapido"` (por defecto).
- `perfil_nocturno`: `"profundo"` (usado automáticamente cuando `moodle_auto.py` se lanza con `--log`).
- `wol_mac`, `wol_broadcast`, `wol_espera_segundos`: opcionales si ejecutas el evaluador desde otro equipo (como un Dell OptiPlex 7050).

## 6. Programar la evaluación automática nocturna

### En Windows (Programador de Tareas)

Haz doble clic en `Programar_Evaluacion_Automatica.bat` o ejecuta en PowerShell:

```powershell
python programar_tarea_windows.py --hora 23:00
```

Para consultar el estado o lanzar una prueba inmediata:

```powershell
python programar_tarea_windows.py --estado
python programar_tarea_windows.py --probar
```

### En Linux / servidor 24/7 (OptiPlex 7050 + Tailscale + Wake-on-LAN)

Consulta la guía completa paso a paso en [GUIA_SERVIDOR_OPTIPLEX_7050.md](../GUIA_SERVIDOR_OPTIPLEX_7050.md).

## 7. Verificar la instalación

Ejecuta la suite completa de pruebas unitarias:

```bash
python3 -m unittest discover -s . -p "test_*.py"
```

El resultado esperado es `Ran 43 tests ... OK`.

Para auditar seguridad, secretos, historial Git y documentación (equivalente a `.github/workflows/ci.yml`, que además ejecuta `gitleaks/gitleaks-action@v2` en Linux):

```bash
python3 .agents/skills/ciberseguridad-proyecto/scripts/auditar_seguridad.py --repo . --auditar-historial
python3 .agents/skills/publicar-github-docs/scripts/auditar_repo.py --repo . --exigir-docs --comprobar-doc-codigo --auditar-historial
```

Para abrir el Panel Central HTML en Linux/macOS puedes ejecutar `./abrir_panel_dam.sh` (o `Abrir_Panel_DAM.bat` en Windows). Fuera de loopback (`127.0.0.1`/`::1`) y Tailscale (`100.64.0.0/10`), `panel_web.py` exige además `--permitir-http-lan` explícito (HTTP en claro) junto con HTTP Basic Auth. Si publicas el repositorio en GitHub, activa **Secret Scanning + Push Protection** en la configuración de seguridad del repositorio.

La documentación completa y la referencia de API navegable están disponibles en [docs/html/index.html](html/index.html) (puedes regenerarla tras cambios en código o guías con `python generar_docs_html.py`).
