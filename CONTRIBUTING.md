# Guía de contribución

Gracias por contribuir a mantener y mejorar este proyecto docente.

## Requisitos de desarrollo

- Python 3.11 o superior.
- Mantener la compatibilidad **sin dependencias obligatorias** en el núcleo del proyecto: cualquier librería externa (como `pymupdf`) debe importarse de forma opcional con respaldo automático en Python estándar.

## Verificaciones obligatorias antes de hacer commit o push

1. **Ejecutar la suite completa de pruebas (debe terminar 100 % en verde):**
   ```bash
   python3 test_evaluador.py
   ```
2. **Ejecutar el auditor de seguridad, privacidad, enlaces y documentación en código:**
   ```bash
   python3 .agents/skills/publicar-github-docs/scripts/auditar_repo.py --repo . --exigir-docs --comprobar-doc-codigo
   ```
3. **Revisar `git status`** para confirmar que no entra ningún archivo ignorado ni temporal.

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
