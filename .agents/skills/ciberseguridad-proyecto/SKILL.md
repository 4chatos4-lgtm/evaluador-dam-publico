---
name: ciberseguridad-proyecto
description: >-
  Use this skill to harden, audit, and verify security and RGPD educational
  privacy across Python projects (CLI, HTTP panels, subprocesses, credentials,
  Git history, and CI pipelines) before publishing or deploying.
---

# Ciberseguridad y privacidad educativa del proyecto

Flujo operativo reproducible para endurecer código Python, proteger credenciales,
cumplir principios de privacidad educativa (RGPD) y auditar superficie de ataque
antes de publicar o desplegar.

## Cuándo activar este skill

- Antes de publicar un repositorio, crear una nueva *release* o desplegar un
  panel web en red local o VPN.
- Tras añadir integraciones externas (APIs, sesiones web, subprocesos, lectura
  de archivos subidos por terceros o manejo de credenciales).
- Cuando se requiera revisar secretos en el árbol de trabajo o en el historial
  completo de Git (`git log --all`).

## Flujo operativo de endurecimiento

### 1. Credenciales y secretos

1. Priorizar **variables de entorno** (`MOODLE_TOKEN`, `MOODLE_PASSWORD`,
   `PANEL_DAM_PASSWORD`) o ficheros `EnvironmentFile` con permisos `0600`.
2. Usar almacenes nativos cifrados cuando estén disponibles (p. ej. DPAPI en
   Windows). Si solo hay codificación reversible (Base64), aplicar política
   *fail-closed*: exigir opt-in explícito, emitir aviso en tiempo de ejecución y
   restringir permisos (`0600` POSIX / ACL de usuario en Windows).
3. Nunca almacenar tokens, contraseñas ni claves privadas en el repositorio,
   ni en URLs de remotos Git ni en logs.

### 2. Privacidad RGPD educativa

1. Los datos reales de alumnado (nombres, correos, entregas, calificaciones,
   cuadernos LOMLOE, informes PDF/TXT) deben permanecer exclusivamente en local
   y excluidos en `.gitignore`.
2. Procesar las entregas preferentemente en modelos locales (p. ej. Ollama) sin
   transmitir datos identificativos a servicios externos no autorizados.
3. No incluir datos personales reales en ejemplos, capturas, tests ni fixtures.

### 3. Auditoría de superficie HTTP

Cuando el proyecto exponga un servidor HTTP local o en VPN:

1. Escuchar en `127.0.0.1` por defecto; fuera de loopback, exigir autenticación
   robusta (comparación en tiempo constante con `hmac.compare_digest`).
2. Aplicar limitación de intentos (*rate limiting*) por IP ante fallos de
   autenticación (`429 Too Many Requests` con `Retry-After`).
3. Proteger peticiones mutantes (`POST`/`PUT`/`DELETE`) con token CSRF
   comparado con `hmac.compare_digest`.
4. Validar cabecera `Host` (anti-DNS-rebinding), `Origin` y `Sec-Fetch-Site`
   (rechazar `cross-site`).
5. Añadir cabeceras defensivas en todas las respuestas (incluidos errores):
   `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
   `Referrer-Policy: no-referrer` y `Content-Security-Policy` restrictiva.
6. Validar estrictamente `Content-Length` (rechazar negativos/inválidos con
   `400` y excesivos con `413 Payload Too Large`) y el tipo raíz del JSON.

### 4. Auditoría de CLI, rutas y subprocesos

1. Invocar subprocesos siempre como lista de argumentos (`shell=False`). Evitar
   `python -c` con interpolación dinámica de código; usar scripts dedicados y
   flags validados.
2. Validar identificadores que pasen a CLI para impedir inyección de opciones
   (rechazar valores que empiecen por `-` o contengan `/`, `\`, `..`, `\n`,
   `\r`, `\x00`).
3. Validar rutas frente a *path traversal* (`resolve()` + comprobación de que
   quedan dentro del directorio base permitido) y nombres de archivo con listas
   blancas (`^[a-z0-9_]+$`).
4. Proteger descompresión de ZIP/archivos contra *Zip Slip*, *Zip Bomb* y
   enlaces simbólicos maliciosos.

### 5. Ejecución del auditor automático

Ejecutar [auditar_seguridad.py](./scripts/auditar_seguridad.py) desde la raíz
del repositorio:

```bash
python3 <ruta_al_skill>/scripts/auditar_seguridad.py --repo . --auditar-historial
```

Para comprobación más estricta de datos personales (correos, DNI/NIE, rutas de
usuario):

```bash
python3 <ruta_al_skill>/scripts/auditar_seguridad.py --repo . --auditar-historial --estricto-pii
```

Interpretación de salida:
- Código `0`: sin hallazgos críticos (pueden aparecer avisos informativos).
- Código `1`: hay hallazgos críticos bloqueantes que deben corregirse antes de
  publicar.

Si un patrón legítimo genera un falso positivo justificado en una línea
concreta de código Python, añadir `# nosec: <motivo>` en esa misma línea.

## Checklist previa a publicación

Consulta la lista completa en
[checklist_hardening.md](./references/checklist_hardening.md) antes de publicar
o desplegar una nueva versión.
