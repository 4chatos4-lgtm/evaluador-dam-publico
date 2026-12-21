# Usabilidad Práctica (Steve Krug) y Diseño de IU (Toni Granollers)

Síntesis de referencia basada en *No me hagas pensar* (Steve Krug), el *Curso UI-UX / IPO* de Toni Granollers (CC BY-NC 4.0) y principios visuales de interfaz.

## 1. *No me hagas pensar* (Steve Krug)

### Las 3 leyes de usabilidad
1. **Primera ley:** *No me hagas pensar*. La interfaz debe ser evidente por sí misma; si requiere una explicación larga para saber qué hacer o dónde hacer clic, simplifícala.
2. **Segunda ley:** no importa cuántos clics se den mientras cada clic sea obvio y sin esfuerzo cognitivo.
3. **Tercera ley:** quita la mitad de las palabras de cada página y después quita la mitad de lo que quede (instrucciones breves, directas y sin relleno).

### Cómo leen y deciden las personas en una pantalla
- **Escanean, no leen:** destacar palabras clave, usar títulos claros, párrafos cortos y listas con viñetas.
- **Satisficing:** eligen la primera opción razonable en lugar de analizar todas las alternativas.
- **Se apañan (muddling through):** casi nadie lee manuales antes de pulsar un botón; la interfaz debe guiar y proteger frente a errores.

### Jerarquía visual, convenciones y orientación
- Lo más importante debe ser más prominente visualmente; lo relacionado debe estar agrupado con proximidad y bordes limpios; evitar ruido visual.
- **Respetar convenciones** (logotipo arriba a la izquierda, búsqueda reconocible, enlaces distinguibles, botones que parecen botones). Romperlas solo si aporta un beneficio claro.
- **Prueba del maletero (Trunk Test):** al caer en cualquier pantalla sin contexto, el usuario debe poder responder en segundos:
  1. ¿Qué sitio/aplicación es?
  2. ¿En qué página/sección estoy?
  3. ¿Cuáles son las secciones principales?
  4. ¿Qué opciones tengo aquí?
  5. ¿Dónde estoy dentro del conjunto? (mecanismos *"You Are Here"*: título, `aria-current="page"`, pestaña activa, migas de pan).
  6. ¿Cómo busco?

### Usabilidad y accesibilidad van juntas
- Krug subraya que la accesibilidad real no se consigue como parche al final ni "cumpliendo el checklist por cumplir", sino haciendo que las tareas críticas sean claras, directas y tolerantes a error para todo tipo de usuarios.

## 2. Las 10 heurísticas de Nielsen (Evaluación por inspección)

1. **Visibilidad del estado del sistema:** mostrar feedback claro (`Actualizando...`, barras de estado, `role="status"`).
2. **Correspondencia con el mundo real:** lenguaje del usuario (docente/alumnado), no jerga interna sin explicar.
3. **Control y libertad del usuario:** cancelar, cerrar modales (`Escape`), deshacer o volver atrás fácilmente.
4. **Consistencia y estándares:** mismos términos, colores de estado e iconos en toda la aplicación.
5. **Prevención de errores:** modo `--dry-run`, validaciones previas y confirmaciones claras en acciones destructivas.
6. **Reconocer antes que recordar:** mostrar opciones visibles y valores actuales en lugar de obligar a memorizar códigos.
7. **Flexibilidad y eficiencia de uso:** atajos útiles, filtros rápidos y perfiles preconfigurados sin recargar al novato.
8. **Diseño estético y minimalista:** cada dato en pantalla debe aportar valor para la tarea actual.
9. **Ayudar a reconocer, diagnosticar y recuperarse de errores:** mensajes concretos y accionables (qué pasó y cómo arreglarlo), sin trazas incomprensibles como único mensaje.
10. **Ayuda y documentación:** contextual, concisa y accesible desde la propia interfaz.

## 3. Diseño de IU (Toni Granollers — Módulo 8.2) y uso accesible del color

- **Elementos interactivos y simbología:** los enlaces, botones y controles deben distinguirse visualmente del texto estático; los iconos funcionales llevan texto o etiqueta accesible.
- **Consistencia multi-dispositivo:** mantener la misma arquitectura y capacidades en escritorio, tableta y móvil adaptando la disposición (rejilla -> columnas -> lista).
- **Psicología y contraste del color:**
  - Colores neutros para fondos/superficies y un color de acento coherente para la acción primaria.
  - Rojo para error/peligro, ámbar para aviso, verde para éxito — **siempre acompañados de texto o icono** (daltonismo/baja visión).
  - Verificar contraste AA (`>= 4.5:1` texto normal; `>= 3:1` texto grande y bordes/controles).
- **Atención a la carga cognitiva (Factor Humano):** respetar memoria de trabajo limitada, evitar parpadeos o movimiento excesivo (`prefers-reduced-motion`) y facilitar escaneo rápido con espaciado generoso.
