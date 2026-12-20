# Manual de usuario

Guía práctica para el uso diario del **Evaluador DAM** desde el Panel Central HTML, la interfaz gráfica Tkinter o la línea de comandos.

## 1. Panel Central HTML (flujo recomendado)

En Windows haz doble clic en `Abrir_Panel_DAM.bat`; en Linux/macOS ejecuta `./abrir_panel_dam.sh` (o `python3 panel_web.py`). Se abrirá el navegador en `http://127.0.0.1:8765`.

> El panel incluye protección CSRF (`hmac.compare_digest`), cabeceras CSP/`X-Frame-Options: DENY`/`nosniff`/`Referrer-Policy`, validación de `Host`/`Origin`/`Sec-Fetch-Site`, límites de tamaño de petición (`413`) y bloqueo temporal `429` tras 5 fallos de autenticación Basic Auth en 60 s. El botón **Probar Ollama** ejecuta `smoke_test_ollama.py --solo-verificar` directamente (sin `python -c`).

### Tarjetas superiores de estado
- **Ollama local:** comprueba si el servidor Ollama responde y si el modelo activo (`qwen2.5-coder:32b` o el indicado en `config_moodle.json` / `OLLAMA_MODEL`) está disponible.
- **Tareas Moodle:** tareas completadas frente al total registrado en `estado_moodle.json` y fecha de última ejecución.
- **SdAs Repaso y Ampliación:** número de documentos `.docx` generados bajo la metodología Bandura.
- **Programaciones 2026-2027:** módulos y Resultados de Aprendizaje oficiales indexados.
- **Motor PDF y revisión:** indica si `PyMuPDF (fitz)` está activo (etiqueta verde) o en modo parser puro, junto con el contador de alertas pendientes.

### Selector de perfil (Día / Noche)
En el bloque **1. Moodle y evaluación automática** puedes elegir el perfil antes de lanzar cualquier evaluación:
- **Estándar · híbrido (`rapido`):** `qwen2.5-coder:32b`, `8K ctx`, `keep_alive=15m`, `timeout=600s`, sin razonamiento interno y con auditor selectivo en suspensos.
- **Profundo · noche (`profundo`):** `12K ctx`, razonamiento interno (`think=true`), auditor selectivo y soporte de `modelo_profundo` opcional. Es el perfil que utiliza automáticamente la tarea nocturna programada.

### Bloque de alertas de revisión docente (`REVISION_MANUAL` / `REVISAR`)
- **`REVISION_MANUAL` (rojo):** se activa cuando la carpeta está vacía o un PDF no se pudo leer automáticamente tras intentar rescate.
- **`REVISAR` (ámbar):** se activa cuando un alumno con entrega real obtuvo `< 5,0` en la primera pasada y el auditor ejecutó una segunda pasada de contraste con razonamiento.
- Cada fila muestra el motivo y un botón **Reevaluar alumno** que ejecuta `evaluador.py --solo <alumno>` con el perfil activo sin tocar al resto de la clase.

### Editor de `rubrica_tarea.json`
En el bloque **2. Evaluación local y preparación de prácticas**, selecciona cualquier tarea local y pulsa **Ver / editar rubrica_tarea.json**. Puedes ajustar la modalidad (`codigo`, `practica_erp_sistema`, `memoria_analisis`, `mixta`), indicar si `exige_codigo` es `true`/`false`, editar la checklist del enunciado o los pesos de cada criterio y guardar con un clic.

## 2. Flujo completo con Moodle

1. **Ver pendientes sin gastar GPU:** pulsa *Ver tareas pendientes* (`python moodle_auto.py --listar-pendientes`).
2. **Descargar y evaluar:** pulsa *Sincronizar y evaluar pendientes* (o deja que la tarea de las 23:00 lo ejecute).
3. **Revisar resultados privados del profesor:**
   - Abre `informe_grupo_profesor.html` para ver la media del grupo, fallos más repetidos, RAs vinculados, alertas de similitud y alumnos marcados para revisión.
   - Revisa la columna `Estado Revisión` en `resumen_calificaciones.csv`.
4. **Ajuste manual opcional (GUI):** pulsa *Abrir editor de notas (GUI)* (`python lanzador_gui.py`) para modificar cualquier nota o texto plano de retroalimentación y regenerar el PDF, el `.txt` y el ZIP de Moodle en un clic.
5. **Subir a Moodle:**
   - Sube `informes_evaluacion/retroalimentacion_moodle.zip` en *Ver todos los envíos → Subir múltiples archivos de retroalimentación en un zip*.
   - Si existe `calificaciones_moodle_relleno.csv`, impórtalo en *Subir hoja de calificaciones* para cargar notas y comentarios de golpe.

> Todos los alumnos (incluidos los marcados con `REVISION_MANUAL` o `REVISAR`) se mantienen incluidos en `retroalimentacion_moodle.zip` y en los CSV para que el lote de Moodle quede completo, con su aviso visible en `resumen_calificaciones.csv`.

## 3. Comandos CLI habituales

```bash
# Evaluar una carpeta local usando una plantilla de módulo DAM
python evaluador.py --plantilla sge --enunciado enunciado.md --entregas entregas --salida informes_evaluacion --paquete-moodle

# Evaluar en modo profundo (12K ctx + razonamiento) solo a un alumno concreto
python evaluador.py --plantilla si --enunciado enunciado.md --entregas entregas --salida informes_evaluacion --perfil profundo --solo "Ana Garcia"

# Inspeccionar qué texto e imágenes se extraen de cada alumno sin llamar a Ollama
python evaluador.py --entregas entregas --inspeccionar

# Reevaluar una tarea concreta de Moodle por su ID (forzando actualización)
python moodle_auto.py --tarea 1001 --forzar --incluir-antiguas --perfil profundo

# Comprobar conectividad y disponibilidad del modelo en Ollama (sin inferencia)
python smoke_test_ollama.py --solo-verificar

# Comprobar conectividad, modelo activo y velocidad real en Ollama (sin tocar datos)
python smoke_test_ollama.py

# Simular limpieza LOPDGDD de datos de alumnado con más de 365 días (no borra nada)
python3 limpiar_datos.py --raiz /ruta/al/proyecto --dias 365 --dry-run

# Ejecutar el borrado definitivo de los elementos expirados (revisar antes el --dry-run)
python3 limpiar_datos.py --raiz /ruta/al/proyecto --dias 365 --confirmar

# Copia a Google Drive (por defecto SIN datos de alumnado; solo SdAs genéricas y código filtrado)
python3 sincronizar_drive.py

# Simular copia a Drive sin invocar gdrive ni modificar .estado_drive_sync.json
python3 sincronizar_drive.py --dry-run

# Forzar solo código incluso si EVALUADOR_DRIVE_BACKUP_ALUMNADO=1 está activo en el entorno
python3 sincronizar_drive.py --solo-codigo

# Incluir datos de alumnado en Drive (opt-in explícito LOPDGDD; también EVALUADOR_DRIVE_BACKUP_ALUMNADO=1 o su alias EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1)
python3 sincronizar_drive.py --incluir-datos-alumnado

# Regenerar la documentación técnica navegable en HTML (docs/html/index.html)
python generar_docs_html.py

# Preparar una carpeta de práctica local fuera de Moodle
python preparar_practica.py --modulo di --enunciado practica_ui.pdf
```

## 4. Programaciones LOMLOE y Situaciones de Aprendizaje (SdA)

- **Reindexar programaciones:** coloca los `.docx` oficiales en la carpeta de programaciones y pulsa *Reindexar Programaciones 26-27* (`python programaciones.py --reindexar`).
- **Cuadernos LOMLOE:** cada vez que termina una evaluación, se actualiza automáticamente `cuaderno_LOMLOE_<MODULO>.csv` con la nota media por RA y la nota ponderada final.
- **Generar SdAs de repaso y ampliación:** pulsa *Generar / actualizar todas las SdAs* (`python generador_sda.py`) para crear documentos `.docx`, `.md` y `_rubrica.json` basados en los fallos reales detectados en clase y en el aprendizaje social de Albert Bandura.

## 5. Solución de problemas frecuentes

| Problema | Causa habitual | Solución |
|---|---|---|
| `Ollama no responde en puerto 11434` | El servicio Ollama no está arrancado o el PC GPU está apagado | Abre Ollama en Windows, ejecuta `python smoke_test_ollama.py` o pulsa **Despertar PC GPU (Wake-on-LAN)** en el panel |
| Error `out of memory` / `CUDA error` | VRAM justa al cargar contexto largo con muchas imágenes | El cliente reduce `num_ctx` automáticamente en el reintento; si persiste, cierra apps con GPU o usa perfil `rapido` |
| PDF marcado como `REVISION_MANUAL` | PDF escaneado, vectorial (*Print to PDF*) o archivo dañado | Instala `python -m pip install pymupdf` y pulsa **Reevaluar alumno** en el bloque de alertas |
| `PermissionError` al reevaluar un alumno en Windows | El PDF antiguo sigue abierto en un visor PDF | Cierra la pestaña del PDF en el visor y vuelve a pulsar **Reevaluar alumno** |
| Moodle devuelve error de sesión | Caducó la cookie, cambió la contraseña o falta `MOODLE_TOKEN`/`MOODLE_PASSWORD` | Actualiza las variables de entorno o ejecuta `Configurar_Moodle.bat` (`python moodle_auto.py --configurar`) |
| `429 Too Many Requests` en el panel remoto | 5 intentos fallidos de HTTP Basic Auth en menos de 60 s desde la misma IP | Espera los segundos indicados en la cabecera `Retry-After` y vuelve a iniciar sesión con las credenciales correctas |
| `RuntimeError` por DPAPI al guardar credenciales | En Linux/macOS no existe DPAPI y Base64 no tiene opt-in | Usa `MOODLE_TOKEN` / `MOODLE_PASSWORD` en entorno (recomendado) o activa `EVALUADOR_PERMITIR_SECRETO_B64=1` solo con `chmod 0600` |

> **Protección de datos en copias en la nube (LOPDGDD/RGPD):** cuando activas `EVALUADOR_DRIVE_BACKUP_ALUMNADO=1` (o `--incluir-datos-alumnado`), la copia incluye informes individuales PDF/TXT con nombres de alumnos, calificaciones y cuadernos `cuaderno_LOMLOE_*.csv` (datos personales). Google Drive actúa como **encargado de tratamiento externo**: antes de habilitarlo, el docente/centro debe contar con base jurídica válida y acuerdo de encargado en cuenta institucional autorizada. Si necesitas almacenar esos respaldos fuera de local, se recomienda cifrarlos previamente (por ejemplo, ZIP con contraseña fuerte o cifrado AES-GCM). El registro `moodle_auto.log` se rota automáticamente a `moodle_auto.log.1` al alcanzar 5 MB.

> Para consultar todas las guías y la referencia de API Python/JSDoc/Javadoc con buscador offline, abre [docs/html/index.html](html/index.html). Para la política de seguridad y reporte privado, consulta `SECURITY.md`.
