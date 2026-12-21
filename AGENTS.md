# AGENTS.md — Guía operativa de `evaluador-dam`

Lee este archivo al iniciar cualquier tarea sobre el repositorio. Si existe `.agents/entorno_local.md` (ignorado en Git), léelo también para conocer las rutas y el entorno local de la máquina.

## 1. Restricciones técnicas y estilo
- **Python >= 3.10**, solo biblioteca estándar en el núcleo (`PyMuPDF`/`fitz` opcional).
- **Compatibilidad Python 3.10/3.11 obligatoria:** prohibido usar barras invertidas o comillas repetidas dentro de `{...}` en *f-strings* (PEP 701 es exclusivo de 3.12+ y rompe la matriz `3.11` de CI).
- **Seguridad obligatoria:** subprocesos siempre como lista de argumentos (sin `shell=True`), sin `eval`/`exec`/`pickle.loads`, `html.escape` en todo HTML dinámico, rutas validadas con `resolve()`, CSRF con `hmac.compare_digest` y CSP estricta en `panel_web.py`.
- **Idioma y documentación:** código, comentarios, docstrings (Python), JSDoc (HTML/JS), Javadoc (Java), mensajes y commits en español.
- **Versionado:** SemVer estricto (`MAYOR.MENOR.PARCHE`) en `CHANGELOG.md`, metadatos y tags. Licencia **MIT**.

## 2. Decisiones funcionales y de diseño
- **Evaluación al alumnado:** retroalimentación humanizada y en **texto plano** (sin relleno de IA ni etiquetas rígidas).
- **Situaciones de Aprendizaje (SdA):** metodología principal **Albert Bandura**, concretas y basadas en fallos reales detectados.
- **Privacidad (LOPDGDD/RGPD):** `sincronizar_drive.py` omite datos de alumnado por defecto (opt-in con `EVALUADOR_DRIVE_BACKUP_ALUMNADO=1`, `--solo-codigo` y `--dry-run`); `limpiar_datos.py` gestiona retención anual; `pdf_report.py` emite metadatos `/Info` neutros.
- **Accesibilidad:** WCAG 2.1/2.2 AA, WAI-ARIA, ICT móvil y *No me hagas pensar* (Krug). El Panel Central (`menu_central.html`) debe mantener **`0` errores / `0` contrastes / `0` alertas** en WAVE (`10/10`) y en `auditar_accesibilidad.py --estricto`.
- **Modelos Ollama:** `qwen2.5-coder:32b` por defecto (`OLLAMA_MODEL`, `OLLAMA_NUM_CTX`, `OLLAMA_KEEP_ALIVE`, `OLLAMA_TIMEOUT`, `OLLAMA_VISION_MODEL`).

## 3. Estrategia de doble rama (`main` privado vs. `public` portable)
- **`main` (privada):** entorno completo del docente.
- **`public` (pública):** versión portable **con 0 datos personales (PII)**, sin `programaciones_dam.json`, sin `sdas_catalogo_2026.py`, sin `docs/html/api/sdas_catalogo_2026.html` y sin etiquetas/tags privados. Usa variables/campos configurables (`EVALUADOR_DAM_CENTRO`, `EVALUADOR_DAM_DATA_DIR`, `EVALUADOR_DRIVE_*`, `EVALUADOR_GITHUB_URL`).
- **CI (`.github/workflows/ci.yml`):** permisos mínimos `contents: read` y `pull-requests: read`, `GITLEAKS_ENABLE_COMMENTS: false` y acciones fijadas por SHA-1 (no sobrescribir merges de Dependabot sin revisarlos).
- Al commitear en `public`, usar autor `noreply` de GitHub (sin correo personal) y verificar con `git grep` que no se cuelan datos personales.

## 4. Skills del proyecto (`.agents/skills/`)
- `ciberseguridad-proyecto`: endurecimiento, secretos, historial Git y RGPD.
- `publicar-github-docs`: documentación, docstrings/JSDoc/Javadoc, `generar_docs_html.py` y publicación segura.
- `accesibilidad-proyecto`: auditoría WCAG 2.1/2.2, WAI-ARIA, ICT móvil y usabilidad (Krug / Granollers).

## 5. Checklist de verificación antes de cada commit
```bash
python3 -m unittest discover -s . -p "test_*.py"
python3 .agents/skills/accesibilidad-proyecto/scripts/auditar_accesibilidad.py --repo . --estricto
python3 .agents/skills/ciberseguridad-proyecto/scripts/auditar_seguridad.py --repo . --auditar-historial
python3 .agents/skills/publicar-github-docs/scripts/auditar_repo.py --repo . --exigir-docs --comprobar-doc-codigo --auditar-historial
python3 generar_docs_html.py
```
*(Si se toca código Python, comprobar además que no hay f-strings PEP 701 incompatibles con Python 3.10/3.11.)*
