#!/usr/bin/env python3
"""Wake-on-LAN (WoL) y espera activa del servidor Ollama en GPU remota.

Permite que un servidor 24/7 de bajo consumo (p. ej. Dell OptiPlex 7050 con Ubuntu)
despierte por red local al PC con GPU dedicada (RTX 3060) únicamente cuando haya
entregas pendientes por evaluar, espere a que Ollama responda y continúe el flujo.

100 % biblioteca estándar Python (sin dependencias externas).
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import time
import urllib.request

_RE_MAC = re.compile(r"^[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}$")


def construir_paquete_magico(mac: str) -> bytes:
    """Construye el paquete mágico WoL estándar de 102 bytes (6xFF + 16xMAC)."""
    mac_limpia = (mac or "").strip()
    if not _RE_MAC.match(mac_limpia):
        raise ValueError(f"Dirección MAC inválida: '{mac}'. Usa formato AA:BB:CC:DD:EE:FF o AA-BB-CC-DD-EE-FF.")
    octets = bytes(int(part, 16) for part in re.split(r"[:-]", mac_limpia))
    return (b"\xff" * 6) + (octets * 16)


def enviar_wol(mac: str, broadcast: str = "255.255.255.255", puerto: int = 9) -> bytes:
    """Envía el paquete mágico Wake-on-LAN por UDP broadcast."""
    paquete = construir_paquete_magico(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(paquete, (broadcast, puerto))
    return paquete


def ollama_disponible(ollama_url: str, timeout: float = 3.0) -> bool:
    """Comprueba si el servidor Ollama responde HTTP 200 en `/api/tags`."""
    url = f"{ollama_url.rstrip('/')}/api/tags"
    req = urllib.request.Request(url, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                json.loads(resp.read().decode("utf-8"))
                return True
    except Exception:
        return False
    return False


def despertar_y_esperar_ollama(
    mac: str,
    ollama_url: str,
    broadcast: str = "255.255.255.255",
    espera_max_s: int = 120,
    intervalo_s: float = 4.0,
) -> bool:
    """Si Ollama no responde aún, envía WoL y espera hasta que esté operativo."""
    if ollama_disponible(ollama_url):
        print(f"  [GPU] Ollama ya está activo en {ollama_url}.", flush=True)
        return True

    print(f"  [WoL] Enviando Wake-on-LAN a {mac} ({broadcast})...", flush=True)
    enviar_wol(mac, broadcast=broadcast)

    inicio = time.monotonic()
    ultimo_envio = inicio
    while (time.monotonic() - inicio) < espera_max_s:
        if ollama_disponible(ollama_url):
            trans = time.monotonic() - inicio
            print(f"  [GPU] Ollama respondió en {ollama_url} tras {trans:.1f}s.", flush=True)
            return True
        # Reenviar paquete mágico cada 20s por si se perdió en el primer intento
        if (time.monotonic() - ultimo_envio) >= 20.0:
            try:
                enviar_wol(mac, broadcast=broadcast)
            except OSError:
                pass
            ultimo_envio = time.monotonic()
        time.sleep(intervalo_s)

    print(
        f"  [AVISO] Ollama en {ollama_url} no respondió tras {espera_max_s}s después de Wake-on-LAN.",
        file=sys.stderr,
        flush=True,
    )
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Despierta el PC con GPU (Wake-on-LAN) y espera a Ollama.")
    parser.add_argument("--mac", required=True, help="MAC Ethernet del PC con GPU (ej. AA:BB:CC:DD:EE:FF).")
    parser.add_argument("--ollama-url", required=True, help="URL de Ollama en red local (ej. http://192.168.1.50:11434).")
    parser.add_argument("--broadcast", default="255.255.255.255", help="IP de broadcast de la LAN.")
    parser.add_argument("--espera", type=int, default=120, help="Segundos máximos de espera (por defecto: 120).")
    args = parser.parse_args()

    ok = despertar_y_esperar_ollama(
        mac=args.mac,
        ollama_url=args.ollama_url,
        broadcast=args.broadcast,
        espera_max_s=args.espera,
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
