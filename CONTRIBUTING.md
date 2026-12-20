# Guía de contribución

Gracias por contribuir a mantener y mejorar este proyecto docente.

## Requisitos de desarrollo

- Python 3.11 o superior.
- Mantener la compatibilidad **sin dependencias obligatorias** en el núcleo del proyecto: cualquier librería externa (como `pymupdf`) debe importarse de forma opcional con respaldo automático en Python estándar.

## Verificaciones obligatorias antes de hacer commit o push

1. **Ejecutar la suite completa de pruebas (debe terminar 100 % en verde, 47 tests):**
   ```bash
   python3 -m unittest discover -s . -p "test_*.py"
   ```
2. **Ejecutar los auditores de ciberseguridad, privacidad, enlaces, documentación e historial Git:**
   ```bash
   python3 .agents/skills/ciberseguridad-proyecto/scripts/auditar_seguridad.py --repo . --auditar-historial
   python3 .agents/skills/publicar-github-docs/scripts/auditar_repo.py --repo . --exigir-docs --comprobar-doc-codigo --auditar-historial
   ```
3. **Revisar `git status`** para confirmar que no entra ningún archivo ignorado ni temporal.

## Integración continua y cadena de suministro

- `.github/workflows/ci.yml` ejecuta `unittest`, `auditar_repo.py`, `auditar_seguridad.py`, `gitleaks/gitleaks-action` y `generar_docs_html.py` en `ubuntu-latest` y `windows-latest` (Python `3.11` y `3.12`).
- Las acciones de GitHub en `.github/workflows/ci.yml` están fijadas por **commit SHA-1 completo** y se actualizan semanalmente mediante **Dependabot** (`.github/dependabot.yml`, ecosistemas `github-actions` y `pip`).
- En la configuración del repositorio en GitHub se recomienda activar **Secret Scanning + Push Protection**, **CodeQL Default setup** y **Branch Protection** sobre `main` exigiendo el check de estado `verificar`.
- Para reportar vulnerabilidades de forma privada o consultar el modelo de amenazas docente, revisa `SECURITY.md`.

## Convenciones de documentación en el código

- **Python (`.py`):** docstrings estructurados estilo Google (`Args:`, `Returns:`, `Raises:`) en módulos, clases y funciones públicas.
- **JavaScript / bloques `<script>` en HTML (`.js`, `.ts`, `.html`):** bloques JSDoc (`/** @param {tipo} ... @returns {tipo} */`).
- **Java / Kotlin (`.java`, `.kt`):** bloques Javadoc (`/** @param ... @return ... @throws ... */`).
- **Mensajes de commit:** formato convencional breve en español (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`).

## Regla estricta de privacidad

No subas nunca a este repositorio:
- Credenciales reales (`config_moodle.json`, tokens, `.env`, claves privadas).
- Entregas reales del alumnado, informes PDF/TXT con nombres de estudiantes ni cuadernos de calificaciones (`cuaderno_LOMLOE_*.csv`, `evaluaciones_moodle/`, `SdAs_Repaso_Ampliacion/`).
- En `test_evaluador.py` y `entregas_ejemplo/` utiliza únicamente datos y nombres ficticios.
