# Accesibilidad Web (WCAG 2.1/2.2 · WAI-ARIA), Móvil (ICT) y Documentos

Síntesis de referencia basada en el *Curso de Interacción Persona-Ordenador (IPO)* de Toni Granollers (CC BY-NC 4.0), la guía *Accesibilidad Web WCAG 2.1 y WAI-ARIA* y la metodología *ICT Accessibility Testing Symposium — Critical Test Cases* (sitios móviles y apps nativas).

## 1. Los 4 principios POUR (WCAG 2.1 / 2.2)

- **P — Perceptible:** la información y los componentes de la interfaz deben presentarse de modos que todos los usuarios puedan percibir.
  - `1.1.1` Contenido no textual: todo `<img>` lleva `alt` descriptivo (o `alt=""` si es puramente decorativo). Iconos funcionales dentro de botones llevan `aria-label` o texto oculto (`.sr-only`).
  - `1.3.1` Información y relaciones: estructura semántica real (`<header>`, `<nav>`, `<main>`, `<footer>`, `<h1>`–`<h6>`, `<ul>`/`<ol>`, `<table>` con `<th scope="col|row">`, `<label for>`).
  - `1.4.1` Uso del color: el color nunca es el único medio para transmitir estado o error (acompañar con icono, texto, borde o patrón).
  - `1.4.3` Contraste mínimo (AA): texto normal `>= 4.5:1`; texto grande (`>= 18pt` / `24px` o `>= 14pt` negrita) y componentes UI `>= 3:1` (`1.4.11`).
  - `1.4.4` Cambio de tamaño de texto: permitir zoom al 200% sin pérdida de contenido; nunca usar `user-scalable=no` ni `maximum-scale=1`.
  - `1.4.10` Reflujo (WCAG 2.1): evitar scroll horizontal innecesario en `320px` de ancho.
- **O — Operable:** los componentes y la navegación deben ser manejables por teclado y tecnologías asistenciales.
  - `2.1.1` Teclado: toda funcionalidad disponible con ratón debe funcionar con teclado (`Tab`, `Shift+Tab`, `Enter`, `Space`, `Escape`). Nunca usar `onclick` en `<div>`/`<span>` sin `role`, `tabindex="0"` y manejadores de teclado; preferir `<button>` o `<a>`.
  - `2.1.2` Sin trampa para el teclado: el foco nunca debe quedar encerrado en un componente.
  - `2.4.1` Evitar bloques: ofrecer enlace de salto (`skip-link`) directo al `<main>`.
  - `2.4.2` Titulado de páginas: `<title>` descriptivo y único por vista.
  - `2.4.3` Orden del foco: lógico según la lectura visual; evitar `tabindex > 0`.
  - `2.4.4` Propósito de los enlaces: evitar textos genéricos aislados (*"haz clic aquí"*, *"ver más"*, *"aquí"*).
  - `2.4.6` Encabezados y etiquetas: claros y sin saltos bruscos de jerarquía (`h1` -> `h2` -> `h3`).
  - `2.4.7` Foco visible: nunca eliminar el contorno (`outline: none`) sin un sustituto de alto contraste en `:focus-visible`.
  - `2.5.8` Tamaño de objetivo (WCAG 2.2 AA): mínimo `24x24px` (ideal `>= 44x44px` en móvil).
  - `2.3.3` / buena práctica: respetar `@media (prefers-reduced-motion: reduce)` en transiciones y animaciones.
- **U — Comprensible:** la información y el manejo de la interfaz deben entenderse con facilidad.
  - `3.1.1` Idioma de la página: `<html lang="es">` (o el idioma correspondiente).
  - `3.2.3` / `3.2.4` Navegación e identificación consistentes entre vistas.
  - `3.3.1` / `3.3.2` / `3.3.3` Etiquetas explícitas en formularios, errores identificados en texto claro y sugerencias de corrección.
- **R — Robusto:** el contenido debe ser interpretable de forma fiable por navegadores y tecnologías asistenciales (NVDA, JAWS, VoiceOver, TalkBack).
  - `4.1.2` Nombre, función y valor: todo control interactivo tiene nombre accesible, rol correcto y estado (`aria-expanded`, `aria-selected`, `aria-checked`, `aria-current="page"`).
  - `4.1.3` Mensajes de estado (WCAG 2.1): anunciar cambios dinámicos sin robar foco mediante `role="status"` / `aria-live="polite"`, `role="alert"` para errores urgentes y `role="log"` para consolas/salidas en vivo.

## 2. Reglas prácticas de WAI-ARIA

1. **Primera regla de ARIA:** si existe un elemento HTML nativo con la semántica y comportamiento adecuados (`<button>`, `<a>`, `<input>`, `<select>`, `<dialog>`, `<main>`, `<nav>`), úsalo en vez de simularlo con `<div>` + `role`.
2. **No cambiar semántica nativa** salvo necesidad justificada.
3. **Controles con `aria-hidden="true"`:** nunca contener elementos enfocables.
4. **Modales y paneles superpuestos:**
   - `role="dialog"`, `aria-modal="true"` y `aria-labelledby` apuntando al título del modal.
   - Botón de cierre accesible con nombre claro (p. ej. `aria-label="Cerrar diálogo"`), contraste suficiente y activable con teclado.
   - Tecla `Escape` cierra el modal y devuelve el foco al control que lo abrió.
5. **Landmarks recomendados:** `<header>`, `<nav aria-label="...">`, `<main id="contenido-principal">`, `<aside>` (con `aria-label` si aplica), `<footer>`.

## 3. Las 5 trampas críticas en web móvil y apps nativas (ICT Symposium)

| Trampa | Riesgo | Mitigación |
|---|---|---|
| **1.1 Exit trap** | Menús, banners, avisos temporizados o modales sin salida accesible | Botón cerrar/volver visible, con contraste AA, nombre accesible y manejable con teclado/lector |
| **1.2 Swipe / scroll trap** | Mapas, carruseles o vistas a pantalla completa que bloquean el desplazamiento | No ocupar toda la pantalla con el área atrapada y ofrecer alternativa de botón/gesto claro |
| **1.3 Layer trap** | El lector de pantalla o el foco de teclado siguen leyendo el fondo detrás de un menú/modal abierto | Gestionar foco en la capa visible (`aria-modal="true"`, `inert`/`hidden` en capas ocultas) |
| **1.4 Text-to-speech trap** | En apps nativas, un lector/TTS captura todo el audio o impide navegar la interfaz | Respetar foco y controles estándar de accesibilidad del sistema |
| **1.5 Headset trap** | Bloqueos de interacción o audio dependiente exclusivamente de auriculares/un canal | Permitir controles alternativos y subtítulos/transcripciones |

## 4. Documentos digitales accesibles (Word / LibreOffice / PDF)

- Usar estilos reales de título (`Título 1`, `Título 2`, ...), no negrita manual para simular encabezados.
- Texto alternativo en imágenes y tablas con fila de encabezado definida y sin celdas combinadas innecesarias.
- En PDFs: evitar documentos que sean solo imágenes escaneadas sin OCR/texto, definir idioma, título y metadatos limpios (sin rutas locales ni usuario del equipo).

## 5. Evaluación (WAI Easy Checks + Informe GRIHO/WAI)

- **Principio clave:** *las herramientas automáticas no son jueces definitivos*; combinan con revisión manual y, si procede, pruebas con tecnologías asistenciales (NVDA, TalkBack, VoiceOver) y usuarios reales.
- **Estructura de informe recomendada:**
  1. Resumen ejecutivo.
  2. Contexto y alcance de la evaluación.
  3. Páginas/componentes revisados.
  4. Revisor(es) y fecha.
  5. Proceso de revisión (auditor automático + Easy Checks + criterios ICT/Krug).
  6. Resultados y acciones recomendadas (priorizadas por severidad y criterio WCAG).
