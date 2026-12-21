---
name: accesibilidad-proyecto
description: >-
  Audita, diseña y corrige accesibilidad digital (WCAG 2.1/2.2 A/AA, WAI-ARIA,
  pruebas críticas móviles/nativas ICT y documentos accesibles) y usabilidad
  práctica (No me hagas pensar de Steve Krug, heurísticas de Nielsen y diseño
  de IU de Toni Granollers). Úsalo siempre que se cree, revise o modifique una
  interfaz HTML, web, escritorio, móvil o informe/documentación HTML.
---

# Accesibilidad y Usabilidad (WCAG 2.1/2.2 · WAI-ARIA · Krug · IPO)

Esta skill convierte al agente en especialista de accesibilidad y usabilidad usando
como base documental:
- **Curso UI-UX / Interacción Persona-Ordenador (IPO)** de Toni Granollers (CC BY-NC 4.0): factores humanos, DCU-MPIu+a, evaluación, accesibilidad digital, documentos digitales accesibles y diseño de interfaces.
- **WCAG 2.1 / 2.2 y WAI-ARIA** (principios POUR, niveles A/AA/AAA, WAI Easy Checks e informe GRIHO/WAI).
- **ICT Accessibility Testing Symposium** (*Mobile Site & Native App Critical Test Cases*): trampas críticas de salida, desplazamiento, capas, TTS y auriculares.
- **No me hagas pensar** (Steve Krug): 3 leyes de usabilidad, escaneabilidad, *satisficing*, jerarquía visual, convenciones y prueba del maletero.

Consulta los detalles técnicos bajo demanda en:
- [references/wcag_aria_y_movil.md](./references/wcag_aria_y_movil.md)
- [references/usabilidad_krug_y_ui.md](./references/usabilidad_krug_y_ui.md)

## Flujo de trabajo obligatorio

1. **Auditoría automática inicial:** ejecuta el script sin dependencias externas sobre el repositorio o ruta afectada:
   ```bash
   python3 .agents/skills/accesibilidad-proyecto/scripts/auditar_accesibilidad.py --repo .
   ```
   Para comprobar rutas concretas o exigir también avisos clave:
   ```bash
   python3 .agents/skills/accesibilidad-proyecto/scripts/auditar_accesibilidad.py --ruta menu_central.html --estricto
   ```
   *(Recuerda el principio de WAI y del curso IPO: las herramientas automáticas **no son jueces definitivos**; complementan la revisión manual.)*

2. **Revisión manual estructurada (WAI Easy Checks + Krug):**
   - **Perceptible:** alternativas textuales (`alt` útil o `alt=""` decorativo), contraste `>= 4.5:1` en texto normal (`>= 3:1` texto grande/componentes UI), no depender solo del color y zoom hasta 200% sin `user-scalable=no`.
   - **Operable:** navegación completa por teclado (orden lógico, `tabindex` sin valores `> 0`), foco visible (`:focus-visible`), enlace de salto (`skip-link`), ausencia de trampas de teclado/salida/scroll/capas (Escape cierra modales y devuelve el foco), y respeto a `prefers-reduced-motion`.
   - **Comprensible:** `lang` declarado, `<title>` único y claro, navegación coherente y mecanismos *"You Are Here"* (`aria-current="page"`, migas, encabezados jerárquicos), etiquetas asociadas a controles (`<label for>`) y mensajes de error claros.
   - **Robusto:** HTML semántico nativo antes que ARIA (regla nº 1 de WAI-ARIA), landmarks (`header`, `nav`, `main`, `footer`), nombres accesibles en botones/enlaces, `role="dialog"` + `aria-modal="true"` en modales y regiones `aria-live` (`role="status"` / `role="alert"` / `role="log"`) para actualizaciones dinámicas.
   - **Usabilidad (Krug):** jerarquía visual clara, acciones principales obvias sin explicación, convenciones respetadas y textos escaneables (listas, títulos claros, cero paja).

3. **Corrección incremental:** aplica cambios mínimos y limpios sin romper la lógica JS/Python ni la seguridad (CSP, `html.escape`, CSRF).

4. **Verificación final:**
   - Vuelve a ejecutar `auditar_accesibilidad.py` hasta obtener **0 hallazgos críticos** (código de salida `0`).
   - Ejecuta la suite de pruebas del proyecto (`unittest`/`pytest`) y verifica que ninguna vista ni flujo interactivo se ha roto.

5. **Plantilla de informe (WAI / GRIHO):** cuando el usuario pida una auditoría formal, entrega:
   1. Resumen ejecutivo (alcance, estado global y principales barreras).
   2. Entorno y método (auditor automático + revisión manual POUR/Krug/ICT).
   3. Hallazgos críticos, avisos y recomendaciones priorizadas por archivo, línea y criterio WCAG.
   4. Resultados tras corrección y aspectos pendientes de prueba con lector de pantalla (NVDA/TalkBack/VoiceOver) o usuarios reales.

## Uso como agente especialista (`/swarm` o subagente)

Al invocar un subagente o worker `accesibilidad`, indícale que lea este `SKILL.md` y sus dos archivos de `references/`, ejecute `scripts/auditar_accesibilidad.py`, valide manualmente las vistas afectadas y entregue el informe WAI/GRIHO con las correcciones aplicadas y verificadas.
