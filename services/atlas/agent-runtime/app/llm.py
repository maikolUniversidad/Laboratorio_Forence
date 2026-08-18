"""
Conector LLM local — Ollama / vLLM. Nunca sale de la red del laboratorio.

Tres proveedores:
  - `ollama`  → API nativa de Ollama (/api/chat)
  - `openai`  → API compatible OpenAI (vLLM, TGI) en host interno
  - `stub`    → determinista y offline; el modo de los tests y del arranque en frío

Temperatura fija en 0 por defecto: todo lo que alimenta un informe pericial debe
ser reproducible (ver kb/metodologia/replicabilidad-y-versionado.md).
"""
from __future__ import annotations

import json
import os
from typing import Any, Literal

import httpx

from shared.tls import verificacion_tls

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "stub").lower()
LLM_URL = os.getenv("LLM_URL", "")
LLM_MODEL = os.getenv("LLM_MODEL", "llama3.1:70b")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0"))
LLM_SEED = int(os.getenv("LLM_SEED", "42"))
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "1200"))
# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.

Role = Literal["system", "user", "assistant", "tool"]


class LlmMessage(dict):
    """{'role': ..., 'content': ...} — dict a propósito, para pasar tal cual."""

    def __init__(self, role: Role, content: str) -> None:
        super().__init__(role=role, content=content)


class LlmResult(dict):
    pass


def model_version() -> str:
    """Cadena que se declara en el informe. En stub se marca explícitamente."""
    return f"{LLM_MODEL}" if LLM_PROVIDER != "stub" else "stub-deterministic"


def _stub_reply(system: str, messages: list[dict], tools: list[dict] | None) -> dict:
    """
    Respuesta determinista sin red. No simula análisis: dice qué haría y con qué
    herramientas, para que nadie confunda un arranque en frío con un hallazgo.
    """
    last_user = next(
        (m["content"] for m in reversed(messages) if m.get("role") == "user"), ""
    )
    tool_names = [t.get("function", {}).get("name", t.get("name", "?")) for t in (tools or [])]
    lines = [
        "[LLM en modo stub — sin inferencia real]",
        f"Consulta recibida: {last_user[:400]}",
    ]
    if tool_names:
        lines.append(f"Herramientas disponibles: {', '.join(tool_names)}")
    lines.append(
        "Configure LLM_PROVIDER=ollama y LLM_URL para obtener análisis del modelo local."
    )
    return {"text": "\n".join(lines), "tool_calls": [], "provider": "stub"}


async def chat(
    system: str,
    messages: list[dict],
    tools: list[dict] | None = None,
    temperature: float | None = None,
) -> dict:
    """
    Llamada de chat. Devuelve {'text', 'tool_calls', 'provider', 'error'?}.
    Nunca lanza: si el modelo no responde, el agente degrada y lo reporta.
    """
    if LLM_PROVIDER == "stub" or not LLM_URL:
        return _stub_reply(system, messages, tools)

    payload_messages = [{"role": "system", "content": system}, *messages]
    temp = LLM_TEMPERATURE if temperature is None else temperature

    try:
        async with httpx.AsyncClient(timeout=LLM_TIMEOUT, verify=verificacion_tls(LLM_URL)) as client:
            if LLM_PROVIDER == "ollama":
                body: dict[str, Any] = {
                    "model": LLM_MODEL,
                    "messages": payload_messages,
                    "stream": False,
                    "options": {
                        "temperature": temp,
                        "seed": LLM_SEED,
                        "num_predict": LLM_MAX_TOKENS,
                    },
                }
                if tools:
                    body["tools"] = tools
                resp = await client.post(f"{LLM_URL}/api/chat", json=body)
                resp.raise_for_status()
                data = resp.json()
                message = data.get("message", {})
                calls = [
                    {
                        "name": c["function"]["name"],
                        "arguments": _as_dict(c["function"].get("arguments")),
                    }
                    for c in message.get("tool_calls", [])
                ]
                return {
                    "text": message.get("content", "") or "",
                    "tool_calls": calls,
                    "provider": "ollama",
                }

            # API compatible OpenAI (vLLM, TGI)
            body = {
                "model": LLM_MODEL,
                "messages": payload_messages,
                "temperature": temp,
                "seed": LLM_SEED,
                "max_tokens": LLM_MAX_TOKENS,
            }
            if tools:
                body["tools"] = tools
            resp = await client.post(f"{LLM_URL}/v1/chat/completions", json=body)
            resp.raise_for_status()
            choice = resp.json()["choices"][0]["message"]
            calls = [
                {
                    "name": c["function"]["name"],
                    "arguments": _as_dict(c["function"].get("arguments")),
                }
                for c in (choice.get("tool_calls") or [])
            ]
            return {
                "text": choice.get("content") or "",
                "tool_calls": calls,
                "provider": LLM_PROVIDER,
            }
    except Exception as err:  # noqa: BLE001 — degradación deliberada
        return {
            "text": "",
            "tool_calls": [],
            "provider": LLM_PROVIDER,
            "error": f"{type(err).__name__}: {err}",
        }


def _as_dict(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"_raw": raw}
    return {}
