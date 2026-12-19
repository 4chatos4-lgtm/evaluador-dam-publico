---
name: publicar-github-docs
description: >-
  Use this skill when the user wants to generate or update complete project
  documentation (README, CHANGELOG, installation guide, user manual,
  architecture doc, CONTRIBUTING, .gitignore), add code-level API documentation
  (Javadoc, JSDoc, and structured Python docstrings), and safely publish or
  push a repository to GitHub with pre-push secret/privacy verification.
---

# Publicar repositorio en GitHub con documentación completa

Flujo reproducible para dejar un proyecto documentado de principio a fin,
auditar que no se filtre ninguna credencial ni dato personal, verificar tests y
publicar o actualizar el repositorio en GitHub.

## Cuándo activar este skill

- El usuario pide subir o publicar el proyecto/repositorio a GitHub.
- El usuario pide generar o actualizar la documentación completa del proyecto
  (`README.md`, `CHANGELOG.md`, manual de usuario, guía de instalación,
  arquitectura, guía de contribución).
- El usuario quiere preparar una nueva versión (*release* / *tag* SemVer) lista
  para publicar.

## Reglas obligatorias de seguridad y calidad

1. **Cero secretos y cero datos personales en Git:** nunca hagas `git add .` ni
   `git push` sin crear/revisar `.gitignore` y ejecutar antes
   [auditar_repo.py](./scripts/auditar_repo.py). Queda terminantemente
   prohibido subir `config_moodle.json`, `estado_moodle.json`, `.env`, claves
   privadas, logs, entregas de alumnos, informes PDF/TXT con nombres reales o
   cuadernos de notas.
2. **Sin credenciales en URLs remotas:** nunca guardes un PAT (`ghp_...`) dentro
   de `git remote add origin https://TOKEN@...`. Usa `gh auth login`, SSH o el
   gestor de credenciales del sistema.
3. **Prosa directa, sin hipérboles:** redacta toda la documentación en español
   claro, concreto y técnico, describiendo únicamente lo que realmente existe en
   el código (comandos, rutas, flags y requisitos verificados).
4. **Sin `push --force` ni cambios destructivos** salvo confirmación explícita
   del usuario.

## Procedimiento paso a paso

### Paso 1 · Inspeccionar el proyecto y confirmar parámetros con el usuario

1. Analiza la estructura real del repositorio (módulos, scripts de entrada,
   plantillas, tests, dependencias y si ya existe `.git` o remoto `origin`).
2. Si aún no consta en la conversación, pregunta al usuario **en un único turno**:
   - Nombre deseado del repositorio en GitHub (ej. `evaluador-dam`).
   - Visibilidad: **privado** (recomendado si es herramienta docente interna) o
     **público**.
   - Licencia deseada si no existe `LICENSE` (ej. MIT, GPLv3 o sin licencia /
     uso privado).
   - URL del repositorio remoto (si ya lo creó en GitHub) o si quiere crearlo
     con `gh` / recibir el comando de `git remote add`.

### Paso 2 · Endurecer `.gitignore` antes de tocar Git

1. Consulta la sección `.gitignore` en
   [plantillas_docs.md](./references/plantillas_docs.md) y créalo o actualízalo
   en la raíz del repositorio.
2. Comprueba que queden excluidos: credenciales, ficheros de estado local, logs,
   carpetas de datos de alumnos, informes generados, `__pycache__/`, `.venv/` y
   archivos temporales.

### Paso 3 · Documentación en el código (Javadoc, JSDoc y docstrings)

Antes de generar los manuales externos, documenta la API pública del código sin
alterar firmas ni lógica, siguiendo la sección 8 de
[plantillas_docs.md](./references/plantillas_docs.md):

- **Java / Kotlin (`.java`, `.kt`):** bloques **Javadoc** (`/** ... */`) en
  clases, interfaces y métodos públicos con `@param`, `@return` y `@throws`.
- **JavaScript / TypeScript y `<script>` en HTML (`.js`, `.ts`, `.html`):**
  bloques **JSDoc** (`/** ... */`) en clases y funciones públicas con
  `@param {tipo} nombre`, `@returns {tipo}` y `@throws {Error}` cuando aplique.
- **Python (`.py`):** docstrings estructurados (estilo Google: resumen breve,
  `Args:`, `Returns:`, `Raises:`) en módulos, clases y funciones públicas
  (evitando comentarios triviales en getters/one-liners internos).
- Usa `python3 <ruta_al_skill>/scripts/auditar_repo.py --repo <ruta> --comprobar-doc-codigo`
  para localizar módulos, clases o funciones públicas sin documentar antes de
  dar este paso por cerrado.

### Paso 4 · Generar o actualizar la documentación del proyecto

Lee [plantillas_docs.md](./references/plantillas_docs.md) y genera/actualiza los
siguientes archivos adaptados fielmente al código real del repositorio:

1. `README.md` — Presentación concisa, características reales, requisitos,
   inicio rápido, tabla de scripts/módulos y enlaces a `docs/`.
2. `CHANGELOG.md` — Formato *Keep a Changelog* con versiones SemVer reales
   (basado en `git log` si existe o en los hitos verificados del proyecto).
3. `docs/INSTALACION.md` — Requisitos previos, instalación paso a paso en
   Windows y Linux/WSL, dependencias opcionales (p. ej. `pymupdf`), Ollama y
   configuración inicial.
4. `docs/MANUAL_USUARIO.md` — Uso diario paso a paso: panel web/GUI, comandos
   CLI principales, perfiles, gestión de rúbricas, revisión de alertas y
   solución de problemas frecuentes.
5. `docs/ARQUITECTURA.md` — Mapa de módulos, diagrama de flujo en Mermaid y
   política de seguridad/privacidad.
6. `CONTRIBUTING.md` — Cómo ejecutar tests, convenciones de commits/PRs y reglas
   para no subir secretos ni datos reales.
7. `LICENSE` — Solo si el usuario eligió una licencia open-source.

### Paso 5 · Verificación automática previa al commit

1. Ejecuta la suite de pruebas del proyecto (en `evaluador-dam`:
   `python3 test_evaluador.py`) y confirma 100 % en verde (para garantizar que
   la adición de Javadoc/JSDoc/docstrings no ha roto sintaxis ni lógica).
2. Ejecuta el auditor de seguridad, documentación de código y enlaces relativos
   del skill:
   ```bash
   python3 <ruta_al_skill>/scripts/auditar_repo.py --repo <ruta_del_repositorio> --exigir-docs --comprobar-doc-codigo
   ```
3. Si el auditor señala cualquier fichero prohibido, posible secreto, ruta
   personal sensible o enlace roto en Markdown, corrígelo y vuelve a ejecutar el
   auditor hasta obtener código de salida `0`.

### Paso 6 · Inicializar Git, crear commit y publicar en GitHub

1. Si el directorio no es aún un repositorio Git:
   ```bash
   git init -b main
   ```
2. Revisa exactamente qué archivos van a entrar:
   ```bash
   git status --short
   ```
   Asegúrate de que no aparezca ningún archivo de credenciales, logs ni entregas.
3. Añade y haz commit limpio:
   ```bash
   git add .
   git commit -m "docs: añadir documentación completa y preparar publicación inicial"
   ```
   (Si corresponde nueva versión, crea etiqueta anotada:
   `git tag -a v1.0.0 -m "Release v1.0.0"`.)
4. Publicación en GitHub:
   - **Si `gh` está instalado y autenticado (`gh auth status`):**
     - Si no existe remoto `origin`:
       `gh repo create <nombre> --<private|public> --source=. --remote=origin --push`
     - Si ya existe remoto `origin`:
       `git push -u origin main --tags`
   - **Si `gh` no está instalado o no está autenticado:**
     - Si el usuario ya dio la URL del repo vacío:
       `git remote add origin <URL>` y `git push -u origin main --tags`.
     - Si todavía no lo creó o no hay credenciales Git en este entorno, deja el
       repositorio local completamente listo (commit + tag verificados) y entrega
       al usuario los 2 comandos exactos para conectar `origin` y hacer `push`
       desde su terminal autenticada.

### Paso 7 · Verificación final

- Ejecuta `git status` (árbol limpio), `git log -n 3 --oneline` y, si se hizo
  push, `git ls-remote --heads origin` o enlace directo al repositorio en GitHub.
- Entrega al usuario un resumen breve con enlaces clicables a los documentos
  generados y el estado final de publicación.
