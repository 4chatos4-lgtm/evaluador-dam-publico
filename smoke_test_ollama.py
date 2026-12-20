#!/usr/bin/env python3
"""Smoke test de conectividad, disponibilidad y rendimiento para Ollama (sin tocar datos reales).

Verifica en tres pasos:
  1. Conectividad HTTP con ``/api/tags``.
  2. Presencia del modelo objetivo (por defecto ``qwen2.5-coder:32b`` o ``OLLAMA_MODEL``).
  3. Petición corta JSON Schema a ``/api/chat`` respetando ``num_ctx``, ``temperature``,
     ``keep_alive`` y ``timeout``, mostrando latencia, carga inicial y tokens/segundo.

Uso:
  python smoke_test_ollama.py
  python smoke_test_ollama.py --modelo qwen2.5-coder:32b --num-ctx 8192 --keep-alive 15m
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from constantes_dam import obtener_config_ollama_entorno
from ollama_client import OllamaClient, OllamaError, _extraer_json

ESQUEMA_SMOKE_TEST: dict[str, Any] = {
    "type": "object",
    "properties": {
        "estado": {"type": "string"},
        "nota": {"type": "number"},
        "comentario": {"type": "string"},
    },
    "required": ["estado", "nota", "comentario"],
}


def ejecutar_smoke_test(
    ollama_url: str,
    modelo: str,
    num_ctx: int,
    keep_alive: str,
    timeout: int,
    temperatura: float,
    solo_verificar: bool = False,
) -> dict[str, Any]:
    """Ejecuta el smoke test contra un servidor Ollama y devuelve sus métricas.

    Args:
        ollama_url: URL base del servidor Ollama (ej. ``http://localhost:11434``).
        modelo: Nombre exacto del modelo a verificar y probar.
        num_ctx: Ventana de contexto enviada en ``options.num_ctx``.
        keep_alive: Valor de ``keep_alive`` enviado en la raíz del JSON.
        timeout: Timeout HTTP en segundos para la petición ``/api/chat``.
        temperatura: Temperatura determinista de evaluación (0.1–0.2 recomendado).
        solo_verificar: Si es ``True``, ejecuta solo los pasos 1 y 2
            (``/api/tags`` y ``verificar_modelo()``) sin lanzar inferencia.

    Returns:
        Diccionario con estado de conectividad, modelo y (si ``solo_verificar``
        es ``False``) latencia total, ``load_duration_s``, tokens evaluados,
        velocidad ``tok_s`` y JSON parseado devuelto por el modelo.

    Raises:
        OllamaError: Si falla la conexión, el modelo no existe o el JSON no es válido.
    """
    cliente = OllamaClient(
        base_url=ollama_url,
        model=modelo,
        timeout=timeout,
        temperature=temperatura,
        think=False,
        num_ctx=num_ctx,
        keep_alive=keep_alive,
    )

    total_pasos = 2 if solo_verificar else 3
    # 1) Conectividad + 2) Disponibilidad del modelo
    print(f"[1/{total_pasos}] Comprobando conectividad con {cliente.base_url}/api/tags...", flush=True)
    modelos = cliente.listar_modelos()
    print(f"      [OK] Conectado ({len(modelos)} modelo(s) instalados).", flush=True)

    print(f"[2/{total_pasos}] Verificando disponibilidad de '{cliente.model}'...", flush=True)
    try:
        cliente.verificar_modelo()
    except OllamaError as exc:
        raise OllamaError(
            f"{exc}\n      Descárgalo con: ollama pull {cliente.model}"
        ) from exc
    print(f"      [OK] Modelo '{cliente.model}' listo.", flush=True)

    if solo_verificar:
        return {
            "ollama_url": cliente.base_url,
            "modelo": cliente.model,
            "modelos_instalados": modelos,
            "num_ctx": num_ctx,
            "keep_alive": keep_alive,
            "solo_verificar": True,
        }

    # 3) Petición corta estructurada midiendo latencia y tok/s
    print(
        f"[3/3] Enviando prueba JSON a /api/chat (num_ctx={num_ctx}, keep_alive={keep_alive}, "
        f"temp={temperatura}, timeout={timeout}s)...",
        flush=True,
    )
    payload: dict[str, Any] = {
        "model": cliente.model,
        "stream": False,
        "keep_alive": cliente.keep_alive,
        "format": ESQUEMA_SMOKE_TEST,
        "options": {
            "temperature": cliente.temperature,
            "num_ctx": num_ctx,
        },
        "messages": [
            {
                "role": "system",
                "content": "Responde exclusivamente con un objeto JSON válido según el esquema.",
            },
            {
                "role": "user",
                "content": (
                    "Evalúa brevemente esta línea Java correcta de 1º DAM: "
                    "`System.out.println(\"Hola\");`. "
                    "Devuelve estado='OK', nota=10 y un comentario corto en español."
                ),
            },
        ],
    }

    t0 = time.monotonic()
    resp = cliente._post_json("/api/chat", payload)
    latencia_s = time.monotonic() - t0

    contenido = str(resp.get("message", {}).get("content", ""))
    try:
        datos = _extraer_json(contenido)
    except Exception as exc:
        raise OllamaError(f"La respuesta no contiene JSON válido: {exc}") from exc

    for clave in ("estado", "nota", "comentario"):
        if clave not in datos:
            raise OllamaError(f"Falta la clave obligatoria '{clave}' en el JSON devuelto: {datos}")

    load_ns = float(resp.get("load_duration") or 0.0)
    eval_ns = float(resp.get("eval_duration") or 0.0)
    eval_count = int(resp.get("eval_count") or 0)
    prompt_count = int(resp.get("prompt_eval_count") or 0)
    load_s = load_ns / 1e9
    tok_s = (eval_count / (eval_ns / 1e9)) if eval_ns > 0 and eval_count > 0 else 0.0

    return {
        "ollama_url": cliente.base_url,
        "modelo": cliente.model,
        "num_ctx": num_ctx,
        "keep_alive": keep_alive,
        "latencia_s": round(latencia_s, 2),
        "load_duration_s": round(load_s, 2),
        "prompt_eval_count": prompt_count,
        "eval_count": eval_count,
        "tok_s": round(tok_s, 2),
        "respuesta": datos,
    }


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada CLI para el smoke test de Ollama.

    Args:
        argv: Lista opcional de argumentos CLI (por defecto ``sys.argv[1:]``).

    Returns:
        ``0`` si los tres pasos pasan correctamente, ``1`` en caso de error.
    """
    env_cfg = obtener_config_ollama_entorno()
    parser = argparse.ArgumentParser(description="Smoke test de Ollama para Evaluador DAM.")
    parser.add_argument("--ollama-url", default=env_cfg["ollama_url"], help="URL base de Ollama.")
    parser.add_argument("--modelo", default=env_cfg["modelo"], help="Modelo a comprobar.")
    parser.add_argument("--num-ctx", type=int, default=env_cfg["num_ctx"], help="Ventana de contexto.")
    parser.add_argument("--keep-alive", default=env_cfg["keep_alive"], help="Parámetro keep_alive.")
    parser.add_argument("--timeout", type=int, default=env_cfg["timeout"], help="Timeout en segundos.")
    parser.add_argument("--temperatura", type=float, default=env_cfg["temperatura"], help="Temperatura.")
    parser.add_argument(
        "--solo-verificar",
        action="store_true",
        help="Ejecuta solo /api/tags y verificación del modelo, sin lanzar inferencia en /api/chat.",
    )
    args = parser.parse_args(argv)

    print("=" * 68)
    print("  SMOKE TEST OLLAMA · EVALUADOR DAM")
    print("=" * 68)
    try:
        res = ejecutar_smoke_test(
            ollama_url=args.ollama_url,
            modelo=args.modelo,
            num_ctx=args.num_ctx,
            keep_alive=args.keep_alive,
            timeout=args.timeout,
            temperatura=args.temperatura,
            solo_verificar=args.solo_verificar,
        )
    except OllamaError as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr, flush=True)
        return 1

    if args.solo_verificar:
        print(f"\n[OK] {res['modelo']} verificado y listo ({res['ollama_url']}).")
        print(f"  Modelos instalados: {len(res['modelos_instalados'])}")
        for nombre_mod in res["modelos_instalados"][:15]:
            print(f"   - {nombre_mod}")
        return 0

    print("\n[OK] Smoke test completado correctamente.")
    print(f"  Modelo:        {res['modelo']} ({res['ollama_url']})")
    print(f"  Contexto/KA:   num_ctx={res['num_ctx']} · keep_alive={res['keep_alive']}")
    print(f"  Latencia tot.: {res['latencia_s']:.2f}s (carga modelo: {res['load_duration_s']:.2f}s)")
    print(
        f"  Tokens:        prompt={res['prompt_eval_count']} · salida={res['eval_count']} · "
        f"velocidad={res['tok_s']:.2f} tok/s"
    )
    print(f"  JSON devuelto: {json.dumps(res['respuesta'], ensure_ascii=False)}")
    print("\nSugerencia: ejecuta `ollama ps` en otra terminal para comprobar el reparto GPU/RAM.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
