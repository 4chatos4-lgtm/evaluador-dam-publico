# Guía de puesta en marcha: Dell OptiPlex 7050 (Servidor 24/7) + PC con RTX 3060 (Modo Híbrido)

Arquitectura:
- **Dell OptiPlex 7050 (Ubuntu Server 24.04 LTS, encendido 24/7)**: aloja el Menú Central HTML (`panel_web.py`), las carpetas de entregas/informes/SdAs, el cron de Moodle (`23:00`) y el acceso remoto cifrado vía **Tailscale** (sin abrir puertos en el router).
- **PC principal `PC-GPU` (Windows + RTX 3060 12 GB)**: permanece suspendido; cuando hay una tarea pendiente de corregir, el OptiPlex 7050 lo despierta por cable mediante **Wake-on-LAN** (`wol_gpu.py`), evalúa en ~22 s/alumno llamando a su Ollama por LAN y después tu PC principal puede volver a suspenderse solo.

---

## Paso 1 · Preparar tu PC principal (`PC-GPU` con RTX 3060)

1. **Conectar por cable Ethernet** (Wake-on-LAN no funciona de forma fiable por Wi-Fi).
2. **Activar Wake-on-LAN**:
   - En la **BIOS/UEFI**: activar *Wake on LAN / Power On by PCI-E*.
   - En **Windows** (`Administrador de dispositivos` → *Adaptadores de red* → tu tarjeta Ethernet → *Propiedades*):
     - Pestaña *Administración de energía*: marcar **Permitir que este dispositivo reactive el equipo** y **Permitir solo un paquete mágico**.
     - Pestaña *Opciones avanzadas*: activar **Wake on Magic Packet**.
3. **Anotar la dirección MAC y fijar IP en el router**:
   ```powershell
   getmac /v /fo list
   ipconfig
   ```
   Reserva en el router una IP fija para `PC-GPU` (ejemplo: `192.168.1.50`) y otra para el OptiPlex 7050 (ejemplo: `192.168.1.60`).
4. **Confirmar Ollama accesible solo desde el OptiPlex 7050 (nunca abierto en `0.0.0.0` a la red del centro)**:
   - Recomendación general: mantén Ollama en `127.0.0.1` en uso local. En este modo híbrido, si expones el puerto `11434` en `0.0.0.0`, restringe siempre su acceso mediante firewall exclusivamente a la IP fija del OptiPlex 7050 (o a la interfaz privada de **Tailscale**).
   - En PowerShell como Administrador, abre el puerto `11434` **únicamente** para la IP fija del OptiPlex 7050:
     ```powershell
     New-NetFirewallRule -DisplayName "Ollama solo desde OptiPlex 7050" -Direction Inbound -Protocol TCP -LocalPort 11434 -RemoteAddress 192.168.1.60 -Action Allow
     ```

---

## Paso 2 · Configurar el Dell OptiPlex 7050 (Ubuntu Server)

1. **Instalar Ubuntu Server 24.04 LTS** con OpenSSH habilitado y conectarlo por cable Ethernet al mismo router.
2. **Instalar Tailscale** (red privada cifrada sin abrir puertos en el router):
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   tailscale ip -4   # Anota esta IP privada (ej. 100.64.0.10)
   ```
3. **Copiar el proyecto al OptiPlex 7050** (por ejemplo en `/home/profesor/evaluador-dam-datos/`):
   ```bash
   mkdir -p ~/evaluador-dam-datos/evaluador-dam ~/evaluador-dam-datos/evaluaciones_moodle ~/evaluador-dam-datos/SdAs_Repaso_Ampliacion
   # Copia evaluador-dam desde Windows (por scp o desde Git)
   ```
4. **Configurar `config_moodle.json` y secretos en Linux** (ejecuta el asistente una vez y añade `ollama_url` + `wol_mac`):
   ```bash
   cd ~/evaluador-dam-datos/evaluador-dam
   python3 moodle_auto.py --configurar
   chmod 600 config_moodle.json
   ```
   > **Modelo de secretos en Ubuntu Server:** al no existir Windows DPAPI en Linux, deja el token/contraseña vacío en `config_moodle.json` y defínelos mediante variables de entorno (`MOODLE_TOKEN` o `MOODLE_PASSWORD`) en un `EnvironmentFile` protegido con `chmod 600` (tienen prioridad sobre el JSON). El guardado `b64:` en `config_moodle.json` es **opt-in explícito** (`EVALUADOR_PERMITIR_SECRETO_B64=1` o confirmación en el asistente) y **NO es cifrado** (solo codificación reversible).
   Edita `config_moodle.json` y ajusta estas líneas con la IP y MAC reales de `PC-GPU`:
   ```json
   "ollama_url": "http://192.168.1.50:11434",
   "wol_mac": "AA:BB:CC:DD:EE:FF",
   "wol_broadcast": "192.168.1.255",
   "wol_espera_segundos": 120
   ```
5. **Probar Wake-on-LAN desde el 7050**:
   ```bash
   python3 ~/evaluador-dam-datos/evaluador-dam/wol_gpu.py --mac AA:BB:CC:DD:EE:FF --ollama-url http://192.168.1.50:11434
   ```
6. **Crear servicio `systemd` para el Menú Central HTML (solo en la IP privada de Tailscale y con contraseña)**:
   Crea el archivo de credenciales protegido (incluyendo `MOODLE_TOKEN` o `MOODLE_PASSWORD` si quieres mantener `config_moodle.json` libre de secretos):
   ```bash
   cat << 'EOF' | sudo tee /etc/evaluador-dam-panel.env > /dev/null
   PANEL_DAM_USER=profesor
   PANEL_DAM_PASSWORD=CAMBIA_ESTA_CONTRASENA_LARGA
   MOODLE_TOKEN=PEGA_AQUI_TU_TOKEN_API_O_DEJA_MOODLE_PASSWORD
   # MOODLE_PASSWORD=CAMBIA_ESTA_CLAVE_SI_USAS_MODO_WEB
   EOF
   sudo chmod 600 /etc/evaluador-dam-panel.env
   ```
   Crea el servicio `/etc/systemd/system/evaluador-dam-panel.service` (sustituye `100.64.0.10` por la salida de `tailscale ip -4`; al pertenecer al rango Tailscale `100.64.0.0/10`, `panel_web.py` lo acepta con HTTP Basic Auth sin necesidad de `--permitir-http-lan`, flag que se reserva como opt-in explícito para LAN con `RuntimeWarning` por HTTP en claro):
   ```ini
   [Unit]
   Description=Panel Central HTML - Evaluador DAM
   After=network-online.target tailscaled.service
   Wants=network-online.target

   [Service]
   Type=simple
   User=profesor
   WorkingDirectory=/home/profesor/evaluador-dam-datos/evaluador-dam
   EnvironmentFile=/etc/evaluador-dam-panel.env
   ExecStart=/usr/bin/python3 /home/profesor/evaluador-dam-datos/evaluador-dam/panel_web.py --host 100.64.0.10 --puerto 8765 --no-browser
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```
   Actívalo:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now evaluador-dam-panel
   sudo systemctl status evaluador-dam-panel
   ```
7. **Programar el cron nocturno en el 7050** (`crontab -e`):
   ```cron
   # Cada noche a las 23:00: carga el EnvironmentFile 0600, comprueba Moodle y despierta PC-GPU por WoL si hay pendientes
   0 23 * * * set -a; . /etc/evaluador-dam-panel.env; set +a; /usr/bin/python3 /home/profesor/evaluador-dam-datos/evaluador-dam/moodle_auto.py --log /home/profesor/evaluador-dam-datos/evaluador-dam/moodle_auto.log
   ```
   *(Para abrir el panel puntualmente en local dentro del 7050 sin `systemd`, puedes ejecutar `./abrir_panel_dam.sh`. El archivo `moodle_auto.log` se rota automáticamente a `moodle_auto.log.1` al alcanzar 5 MB.)*

   > **Copia en Google Drive (`sincronizar_drive.py`):** por defecto **no** sube informes ni cuadernos de alumnado (puedes simular qué subiría con `python3 sincronizar_drive.py --dry-run` o forzar solo código con `--solo-codigo`). Para incluirlos se requiere opt-in explícito (`EVALUADOR_DRIVE_BACKUP_ALUMNADO=1`, alias compatible `EVALUADOR_DRIVE_INCLUIR_ALUMNADO=1`, o `--incluir-datos-alumnado`). Esos archivos contienen datos personales (nombres, notas y cuadernos LOMLOE) y Google Drive actúa como encargado de tratamiento externo: el docente/centro debe disponer de base jurídica y cuenta institucional autorizada, y se recomienda cifrar previamente el archivo de respaldo (ZIP con contraseña fuerte o AES-GCM).

---

## Paso 3 · Trabajar en remoto desde el instituto o el móvil

1. Instala **Tailscale** en tu portátil del instituto (o móvil) e inicia sesión con la misma cuenta.
2. Abre en el navegador:
   ```
   http://100.64.0.10:8765
   ```
3. Introduce tu usuario y contraseña del panel: tendrás acceso completo al **Menú Central HTML** (ver pendientes, despertar la RTX 3060 con 1 clic, evaluar, generar SdAs, consultar Cuadernos LOMLOE y ver logs).
4. Para editar código o revisar archivos en remoto desde VS Code, conecta por **Remote - SSH** a `profesor@100.64.0.10`.
