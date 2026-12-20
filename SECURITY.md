# Política de Seguridad (`SECURITY.md`)

## Versiones soportadas

| Versión | Soporte de seguridad |
| --- | --- |
| `1.2.x` | Soportada |
| `< 1.2.0` | Sin soporte (actualizar a la última versión de `main`) |

## Cómo reportar una vulnerabilidad

**No publiques vulnerabilidades en issues ni pull requests públicos.**

1. Si el repositorio dispone de **GitHub Private Vulnerability Reporting**
   (pestaña *Security* -> *Advisories* -> *Report a vulnerability*), usa ese
   canal privado.
2. Alternativamente, contacta directamente con el responsable del repositorio
   (`4chatos4-lgtm`) indicando:
   - Versión o commit afectado.
   - Pasos mínimos para reproducir el problema (sin incluir datos reales de
     alumnado ni credenciales).
   - Impacto estimado y, si existe, propuesta de mitigación.

## Modelo de amenazas docente

Evaluador DAM está diseñado para uso docente local o en red privada VPN
(Tailscale):

- **Datos personales (RGPD/LOPDGDD):** nombres, entregas, notas, cuadernos
  LOMLOE e informes PDF/TXT deben permanecer en local y excluidos de Git y de
  subidas automáticas a la nube salvo opt-in explícito.
- **Entregas no confiables:** los archivos subidos por el alumnado (`.zip`,
  `.rar`, `.7z`, `.pdf`, `.docx`, texto) se tratan como entrada no confiable:
  validación pre-extracción anti-*zip-slip*, anti-*symlink/hardlink* y
  anti-*zip-bomb* (límite de entradas, tamaño y ratio `100x`), delimitadores
  con *nonce* frente a *prompt injection* y revisión manual obligatoria ante
  indicios de manipulación.
- **Credenciales:** prioridad de variables de entorno (`MOODLE_TOKEN`,
  `MOODLE_PASSWORD`, `PANEL_DAM_PASSWORD`) o DPAPI en Windows; Base64 solo
  bajo opt-in explícito (`EVALUADOR_PERMITIR_SECRETO_B64=1`).
- **Superficie HTTP (`panel_web.py`):** enlace por defecto en `127.0.0.1`,
  autenticación obligatoria fuera de loopback, bloqueo fuera de
  loopback/Tailscale (`100.64.0.0/10`) salvo `--permitir-http-lan`, token CSRF
  (`hmac.compare_digest`), cabeceras defensivas, validación `Host`/`Origin`/
  `Sec-Fetch-Site`, límite de tamaño (`413`) y *rate limit* (`429`).
- **Ollama:** debe mantenerse en `127.0.0.1` o restringido por firewall a la
  IP fija del servidor/VPN (nunca expuesto en `0.0.0.0` sin control de acceso).
