"""
Herramientas de lectura que un agente puede invocar durante una conversación.

Todas son READ-ONLY, sin excepción. Un agente puede mirar y reportar; no puede
enviar, crear, publicar ni validar nada. La única escritura del sistema es la
firma del perito, y ocurre en Zona 3.

Cada herramienta devuelve un `ToolCall` con `citations` pobladas, para que la
respuesta del agente sea rastreable hasta el chunk o el registro concreto.
"""
from __future__ import annotations

import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.schemas import ToolCall
from shared.tls import verificacion_tls

KNOWLEDGE_URL = os.getenv("KNOWLEDGE_SERVICE_URL", "http://knowledge-service:8103")
CORRELATION_URL = os.getenv("CORRELATION_SERVICE_URL", "http://correlation-service:8203")
ALERT_URL = os.getenv("ALERT_SERVICE_URL", "http://alert-service:8204")
MULTICASE_URL = os.getenv("MULTICASE_SERVICE_URL", "http://multi-case:8303")
SECOP_URL = os.getenv("SECOP_SERVICE_URL", "http://secop-analysis:8302")
FORENSIC_URL = os.getenv("FORENSIC_SERVICE_URL", "http://forensic-digital:8301")
# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.
TIMEOUT = float(os.getenv("TOOL_TIMEOUT_SECONDS", "30"))

# Token de servicio inyectado por Vault. Zero Trust también entre agentes.
SERVICE_TOKEN = os.getenv("SERVICE_TOKEN", "")


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {SERVICE_TOKEN}"} if SERVICE_TOKEN else {}


async def _get(url: str, params: dict | None = None) -> tuple[bool, Any]:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, verify=verificacion_tls(url)) as client:
            resp = await client.get(url, params=params, headers=_headers())
            resp.raise_for_status()
            return True, resp.json()
    except Exception as err:  # noqa: BLE001
        return False, f"{type(err).__name__}: {err}"


async def _post(url: str, body: dict) -> tuple[bool, Any]:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, verify=verificacion_tls(url)) as client:
            resp = await client.post(url, json=body, headers=_headers())
            resp.raise_for_status()
            return True, resp.json()
    except Exception as err:  # noqa: BLE001
        return False, f"{type(err).__name__}: {err}"


def _timed(name: str, arguments: dict, started: float, ok: bool, summary: str, citations: list[str]) -> ToolCall:
    return ToolCall(
        name=name,
        arguments=arguments,
        result_summary=summary,
        citations=citations,
        ok=ok,
        took_ms=int((time.perf_counter() - started) * 1000),
    )


# --- Implementaciones --------------------------------------------------------

async def kb_search(query: str, case_id: str | None = None, top_k: int = 6) -> ToolCall:
    """Consulta el G-Brain. Es la única vía por la que un agente lee doctrina."""
    started = time.perf_counter()
    ok, data = await _post(
        f"{KNOWLEDGE_URL}/kb/search", {"q": query, "case_id": case_id, "top_k": top_k}
    )
    if not ok:
        return _timed("kb_search", {"query": query}, started, False, f"G-Brain no disponible: {data}", [])

    hits = data.get("hits", [])
    citations = [h["chunk_id"] for h in hits]
    lines = [
        f"[{h['namespace']}] {h['title']} › {' › '.join(h['heading_path'])}\n{h['excerpt']}"
        for h in hits
    ]
    prefix = ""
    if data.get("degraded"):
        prefix = f"(retrieval degradado: {data.get('degraded_reason')}) "
    summary = prefix + (
        "\n---\n".join(lines) if lines else "Sin resultados en la base de conocimiento."
    )
    return _timed(
        "kb_search",
        {"query": query, "case_id": case_id, "top_k": top_k},
        started, True, summary, citations,
    )


async def case_graph(case_id: str) -> ToolCall:
    """Grafo de relaciones del caso, ya calculado por correlation-service."""
    started = time.perf_counter()
    ok, data = await _get(f"{KNOWLEDGE_URL}/kb/graph/case/{case_id}")
    if not ok:
        return _timed("case_graph", {"case_id": case_id}, started, False, f"Grafo no disponible: {data}", [])
    nodes, edges = data.get("nodes", []), data.get("edges", [])
    top = sorted(nodes, key=lambda n: n.get("weight", 0), reverse=True)[:10]
    summary = (
        f"Grafo del caso {case_id} ({data.get('source')}): {len(nodes)} nodos, {len(edges)} aristas. "
        f"Nodos más conectados: {', '.join(n['label'] for n in top) or 'ninguno'}."
    )
    if data.get("degraded"):
        summary += f" [degradado: {data.get('degraded_reason')}]"
    return _timed("case_graph", {"case_id": case_id}, started, True, summary, [n["id"] for n in top])


async def case_alerts(case_id: str, status: str | None = None) -> ToolCall:
    """Alertas ya emitidas del caso. Solo lectura: el agente no las valida."""
    started = time.perf_counter()
    params = {"status": status} if status else None
    ok, data = await _get(f"{ALERT_URL}/alerts/case/{case_id}", params)
    if not ok:
        return _timed("case_alerts", {"case_id": case_id}, started, False, f"alert-service no disponible: {data}", [])
    alerts = data.get("alerts", [])
    by_severity: dict[str, int] = {}
    for alert in alerts:
        by_severity[alert.get("severity", "?")] = by_severity.get(alert.get("severity", "?"), 0) + 1
    detail = "; ".join(f"{a.get('severity')}: {a.get('title')}" for a in alerts[:8])
    summary = f"{len(alerts)} alertas ({by_severity}). {detail}"
    return _timed("case_alerts", {"case_id": case_id, "status": status}, started, True, summary,
                  [a["id"] for a in alerts[:8] if a.get("id")])


async def entity_lookup(case_id: str, term: str) -> ToolCall:
    """Busca una entidad (persona, NIT, empresa) en el caso normalizado."""
    started = time.perf_counter()
    ok, data = await _get(f"{CORRELATION_URL}/entities/search", {"case_id": case_id, "q": term})
    if not ok:
        return _timed("entity_lookup", {"term": term}, started, False, f"correlation-service no disponible: {data}", [])
    entities = data.get("entities", [])
    summary = (
        "; ".join(f"{e.get('type')}: {e.get('label')} ({e.get('occurrences', 0)} apariciones)" for e in entities[:10])
        or f"Sin coincidencias para '{term}' en el caso {case_id}."
    )
    return _timed("entity_lookup", {"case_id": case_id, "term": term}, started, True, summary,
                  [e["id"] for e in entities[:10] if e.get("id")])


async def cross_case_lookup(term: str, exclude_case_id: str | None = None) -> ToolCall:
    """
    Coincidencias de una entidad en otros casos del acervo.
    Devuelve la coincidencia y su hash de origen — nunca el contenido del otro
    expediente. Cruzar casos no es fusionarlos.
    """
    started = time.perf_counter()
    ok, data = await _get(f"{MULTICASE_URL}/crosscase/entity", {"q": term, "exclude": exclude_case_id})
    if not ok:
        return _timed("cross_case_lookup", {"term": term}, started, False, f"multi-case no disponible: {data}", [])
    matches = data.get("matches", [])
    summary = (
        "; ".join(f"caso {m.get('case_number')}: {m.get('label')} [{m.get('match_type')}]" for m in matches[:10])
        or f"'{term}' no aparece en otros casos del acervo."
    )
    return _timed("cross_case_lookup", {"term": term, "exclude": exclude_case_id}, started, True, summary,
                  [m["record_hash"] for m in matches[:10] if m.get("record_hash")])


async def secop_processes(case_id: str, nit: str | None = None) -> ToolCall:
    """Procesos SECOP asociados al caso o a un NIT."""
    started = time.perf_counter()
    ok, data = await _get(f"{SECOP_URL}/secop/processes", {"case_id": case_id, "nit": nit})
    if not ok:
        return _timed("secop_processes", {"case_id": case_id}, started, False, f"secop-analysis no disponible: {data}", [])
    processes = data.get("processes", [])
    summary = (
        "; ".join(f"{p.get('process_number')} — {p.get('object', '')[:60]} ({p.get('value')})" for p in processes[:8])
        or "Sin procesos SECOP asociados."
    )
    return _timed("secop_processes", {"case_id": case_id, "nit": nit}, started, True, summary,
                  [p["record_hash"] for p in processes[:8] if p.get("record_hash")])


async def forensic_timeline(case_id: str, entity: str | None = None) -> ToolCall:
    """Línea de tiempo de comunicaciones y ubicaciones ya normalizadas."""
    started = time.perf_counter()
    ok, data = await _get(f"{FORENSIC_URL}/timeline", {"case_id": case_id, "entity": entity})
    if not ok:
        return _timed("forensic_timeline", {"case_id": case_id}, started, False, f"forensic-digital no disponible: {data}", [])
    events = data.get("events", [])
    summary = (
        f"{len(events)} eventos. " + "; ".join(f"{e.get('at')} {e.get('kind')}: {e.get('label')}" for e in events[:10])
        if events else "Sin eventos en la ventana consultada."
    )
    return _timed("forensic_timeline", {"case_id": case_id, "entity": entity}, started, True, summary,
                  [e["record_hash"] for e in events[:10] if e.get("record_hash")])


# --- Registro y esquemas para el LLM ----------------------------------------

TOOL_IMPLS: dict[str, Callable[..., Awaitable[ToolCall]]] = {
    "kb_search": kb_search,
    "case_graph": case_graph,
    "case_alerts": case_alerts,
    "entity_lookup": entity_lookup,
    "cross_case_lookup": cross_case_lookup,
    "secop_processes": secop_processes,
    "forensic_timeline": forensic_timeline,
}

TOOL_SPECS: dict[str, dict] = {
    "kb_search": {
        "type": "function",
        "function": {
            "name": "kb_search",
            "description": "Consulta la base de conocimiento forense (patrones, normativa, jerga, metodología).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Pregunta o términos a buscar"},
                    "case_id": {"type": "string", "description": "Caso, para abrir su conocimiento propio"},
                    "top_k": {"type": "integer", "description": "Número de fragmentos", "default": 6},
                },
                "required": ["query"],
            },
        },
    },
    "case_graph": {
        "type": "function",
        "function": {
            "name": "case_graph",
            "description": "Devuelve el grafo de relaciones del caso y sus nodos más conectados.",
            "parameters": {
                "type": "object",
                "properties": {"case_id": {"type": "string"}},
                "required": ["case_id"],
            },
        },
    },
    "case_alerts": {
        "type": "function",
        "function": {
            "name": "case_alerts",
            "description": "Lista las alertas ya emitidas del caso, opcionalmente por estado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "case_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["PENDING", "VALIDATED", "FALSE_POSITIVE", "UNDER_REVIEW"]},
                },
                "required": ["case_id"],
            },
        },
    },
    "entity_lookup": {
        "type": "function",
        "function": {
            "name": "entity_lookup",
            "description": "Busca una persona, empresa o NIT dentro de la evidencia normalizada del caso.",
            "parameters": {
                "type": "object",
                "properties": {"case_id": {"type": "string"}, "term": {"type": "string"}},
                "required": ["case_id", "term"],
            },
        },
    },
    "cross_case_lookup": {
        "type": "function",
        "function": {
            "name": "cross_case_lookup",
            "description": "Busca coincidencias de una entidad en otros casos del acervo (solo la coincidencia, no el expediente).",
            "parameters": {
                "type": "object",
                "properties": {"term": {"type": "string"}, "exclude_case_id": {"type": "string"}},
                "required": ["term"],
            },
        },
    },
    "secop_processes": {
        "type": "function",
        "function": {
            "name": "secop_processes",
            "description": "Procesos de contratación SECOP asociados al caso o a un NIT.",
            "parameters": {
                "type": "object",
                "properties": {"case_id": {"type": "string"}, "nit": {"type": "string"}},
                "required": ["case_id"],
            },
        },
    },
    "forensic_timeline": {
        "type": "function",
        "function": {
            "name": "forensic_timeline",
            "description": "Línea de tiempo de comunicaciones y ubicaciones del caso.",
            "parameters": {
                "type": "object",
                "properties": {"case_id": {"type": "string"}, "entity": {"type": "string"}},
                "required": ["case_id"],
            },
        },
    },
}


def specs_for(names: list[str]) -> list[dict]:
    return [TOOL_SPECS[name] for name in names if name in TOOL_SPECS]


async def invoke(name: str, arguments: dict) -> ToolCall:
    """Ejecuta una herramienta pedida por el modelo. Nombre desconocido = ToolCall fallido."""
    impl = TOOL_IMPLS.get(name)
    if impl is None:
        return ToolCall(name=name, arguments=arguments, result_summary=f"Herramienta desconocida: {name}", ok=False)
    try:
        return await impl(**arguments)
    except TypeError as err:
        return ToolCall(name=name, arguments=arguments, result_summary=f"Argumentos inválidos: {err}", ok=False)
