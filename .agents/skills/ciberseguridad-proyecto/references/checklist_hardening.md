# Checklist de Hardening y Privacidad Educativa

Verificación rápida previa a publicación en GitHub, *release* o despliegue en
servidor local/VPN.

## 1. Secretos e historial Git

- [ ] `.gitignore` excluye `config_moodle.json`, `estado_moodle.json`, `.env`,
      `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.log`, informes y
      entregas de alumnado.
- [ ] `config_moodle.json` (si existe en local) tiene permisos `0600` en POSIX o
      ACL restringida al usuario actual en Windows.
- [ ] Sin tokens (`ghp_...`, `github_pat_...`, `AIza...`), claves privadas ni
      credenciales codificadas en el árbol actual.
- [ ] Auditoría de historial completo superada (`--auditar-historial`).
- [ ] Existe `LICENSE` y está declarada en `pyproject.toml`.

## 2. Gestión segura de credenciales en código

- [ ] Prioridad de variables de entorno (`MOODLE_TOKEN`, `MOODLE_PASSWORD`,
      `PANEL_DAM_PASSWORD`) sobre archivos de configuración.
- [ ] Almacenamiento no cifrado (Base64) bloqueado por defecto (*fail-closed*)
      y sujeto a opt-in explícito con `RuntimeWarning`.
- [ ] Comparación de tokens, contraseñas y CSRF mediante `hmac.compare_digest`.
- [ ] Verificación TLS/SSL habilitada por defecto (deshabilitación solo por
      opt-in explícito).

## 3. Superficie HTTP (paneles y APIs locales)

- [ ] Enlace por defecto en `127.0.0.1`.
- [ ] Fuera de loopback, HTTP Basic Auth obligatoria y *rate limit* (`429` con
      `Retry-After`) ante fallos repetidos.
- [ ] Token CSRF obligatorio en todas las peticiones `POST`.
- [ ] Validación de cabecera `Host` (anti-DNS-rebinding).
- [ ] Validación de `Origin` y rechazo de `Sec-Fetch-Site: cross-site` en `POST`.
- [ ] Cabeceras defensivas en todas las respuestas (incluidos errores):
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: no-referrer`
  - `Content-Security-Policy`
- [ ] Límites estrictos de `Content-Length` (`400` inválido, `413` excesivo) y
      validación de que el payload JSON sea un objeto (`dict`).

## 4. CLI, rutas y subprocesos

- [ ] Ninguna llamada a `subprocess` con `shell=True`.
- [ ] Ningún `eval`, `exec`, `pickle.loads` ni `yaml.load` inseguro.
- [ ] Ningún `python -c` con interpolación dinámica de código.
- [ ] Identificadores de usuario/alumno validados contra inyección de flags
      (`-`) y separadores/traversal (`/`, `\`, `..`, `\n`, `\r`, `\x00`).
- [ ] Rutas y plantillas verificadas con `resolve()` dentro de su directorio
      base permitido.
- [ ] Validación estricta de nombres de módulo/plantilla (`^[a-z0-9_]+$`).

## 5. Privacidad RGPD educativa

- [ ] Sin nombres reales, correos, DNI/NIE ni calificaciones reales en el
      repositorio, tests o ejemplos.
- [ ] Entregas, informes PDF/TXT, CSVs de Moodle y cuadernos LOMLOE excluidos
      del control de versiones.
- [ ] Tratamiento de entregas en local con mínimo privilegio.

## 6. Verificación automatizada en CI

- [ ] Suite `unittest` en verde en Linux y Windows (`3.11` y `3.12`).
- [ ] `auditar_repo.py --exigir-docs --comprobar-doc-codigo --auditar-historial`
      devuelve código `0`.
- [ ] `auditar_seguridad.py --repo . --auditar-historial` devuelve código `0`.
