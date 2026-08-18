"""
Agent Runtime — ciclo de vida de los agentes del laboratorio (Libro III de Perseo).

Expone tres superficies:
  - **Ejecución**: ATLAS despacha tareas del plan (`POST /agents/{id}/run`).
  - **Conversación**: el perito pregunta y el Conductor rutea (`POST /conductor`).
  - **Tablero**: roster, corridas y actividad para la interfaz.

Todo lo que ocurre aquí es de solo lectura sobre la evidencia. La única
escritura del sistema es la firma del perito, y ocurre en Zona 3.
"""
from __future__ import annotations

import os
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.agents import RunContext, build_roster
from app.chat import chat_with_agent
from app.conductor import route_message
from app.llm import LLM_PROVIDER, model_version
from app.runtime import AgentRuntime
from app.schemas import (
    AgentRun,
    Broadcast,
    ChatRequest,
    ChatResponse,
    ConductorResponse,
)
from app.store import RuntimeStore

from shared.tls import verificacion_tls

REQUIRE_AUTH = os.getenv("REQUIRE_AUTH", "true").lower() == "true"
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-service:9000")
# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.
KB_VERSION = os.getenv("KB_VERSION", "kb-patrones-v1.0")

app = FastAPI(title="Agent Runtime — ATLAS", docs_url=None, redoc_url=None)
bearer = HTTPBearer(auto_error=REQUIRE_AUTH)

_store = RuntimeStore()
_runtime = AgentRuntime(_store, build_roster())


async def _require_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
) -> dict:
    if not REQUIRE_AUTH:
        return {"sub": "local", "role": "dev", "zone": "zona1"}
    if credentials is None:
        raise HTTPException(401, "Token requerido")
    try:
        async with httpx.AsyncClient(timeout=10, verify=verificacion_tls(AUTH_SERVICE_URL)) as client:
            resp = await client.post(
                f"{AUTH_SERVICE_URL}/auth/verify", json={"token": credentials.credentials}
            )
    except Exception as err:  # noqa: BLE001
        raise HTTPException(503, f"auth-service no disponible: {err}") from err
    if resp.status_code != 200 or not resp.json().get("valid"):
        raise HTTPException(401, "No autorizado")
    payload = resp.json()["payload"]
    if payload.get("zone") != "zona1":
        raise HTTPException(403, "El runtime de agentes solo opera en Zona 1")
    return payload


def _context(actor: dict, case_id: str | None = None, **kwargs) -> RunContext:
    return RunContext(case_id=case_id, actor_id=actor.get("sub"), **kwargs)


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "agent-runtime",
        "zone": "zona1",
        "agents": len(_runtime.list()),
        "llm_provider": LLM_PROVIDER,
        "model_version": model_version(),
        "kb_version": KB_VERSION,
    }


# --- Roster y tablero --------------------------------------------------------

@app.get("/agents")
async def list_agents(actor: dict = Depends(_require_auth)) -> dict:
    """Roster con capacidades, patrones aplicados y última corrida de cada uno."""
    return {"agents": _runtime.roster()}


@app.get("/agents/{agent_id}")
async def get_agent(agent_id: str, actor: dict = Depends(_require_auth)) -> dict:
    agent = _runtime.get(agent_id)
    if agent is None:
        raise HTTPException(404, f"Agente {agent_id} no encontrado")
    return {
        **agent.descriptor.model_dump(mode="json"),
        "runs": [r.model_dump(mode="json") for r in _store.runs(agent_id=agent_id, limit=20)],
    }


@app.get("/runs")
async def list_runs(
    agent_id: str | None = None,
    case_id: str | None = None,
    limit: int = 50,
    actor: dict = Depends(_require_auth),
) -> dict:
    runs = _store.runs(agent_id=agent_id, case_id=case_id, limit=limit)
    return {"runs": [r.model_dump(mode="json") for r in runs]}


@app.get("/activity")
async def activity(case_id: str | None = None, actor: dict = Depends(_require_auth)) -> dict:
    """Feed cronológico para el tablero de agentes."""
    return {"activity": _store.activity(case_id=case_id)}


# --- Ejecución ---------------------------------------------------------------

class RunRequest(BaseModel):
    case_id: str | None = None
    plan_id: str | None = None
    task_id: str | None = None
    trigger: str = "manual"
    inputs: dict = {}


@app.post("/agents/{agent_id}/run", response_model=AgentRun)
async def run_agent(
    agent_id: str,
    request: RunRequest,
    actor: dict = Depends(_require_auth),
) -> AgentRun:
    """
    Ejecuta un agente. Es el endpoint que ATLAS invoca al despachar una tarea:
    `agent_type` del plan == `agent_id` de este roster, sin traducción.
    """
    try:
        return await _runtime.run(
            agent_id,
            RunContext(
                case_id=request.case_id,
                plan_id=request.plan_id,
                task_id=request.task_id,
                trigger=request.trigger,
                actor_id=actor.get("sub"),
                inputs=request.inputs,
            ),
        )
    except KeyError as err:
        raise HTTPException(404, str(err)) from err


# --- Conversación ------------------------------------------------------------

@app.post("/agents/{agent_id}/chat", response_model=ChatResponse)
async def chat_agent(
    agent_id: str,
    request: ChatRequest,
    actor: dict = Depends(_require_auth),
) -> ChatResponse:
    """Conversación directa con un agente concreto."""
    agent = _runtime.get(agent_id)
    if agent is None:
        raise HTTPException(404, f"Agente {agent_id} no encontrado")
    if not agent.descriptor.can_chat:
        raise HTTPException(400, f"El agente {agent_id} no expone conversación")
    return await chat_with_agent(
        _store,
        agent,
        request.message,
        _context(actor, request.case_id),
        request.screen_context,
    )


@app.get("/agents/{agent_id}/messages")
async def agent_messages(
    agent_id: str,
    case_id: str | None = None,
    actor: dict = Depends(_require_auth),
) -> dict:
    if _runtime.get(agent_id) is None:
        raise HTTPException(404, f"Agente {agent_id} no encontrado")
    messages = _store.messages(agent_id, case_id)
    return {"messages": [m.model_dump(mode="json") for m in messages]}


@app.post("/conductor", response_model=ConductorResponse)
async def conductor(request: ChatRequest, actor: dict = Depends(_require_auth)) -> ConductorResponse:
    """
    Ventanilla única. El perito escribe sin saber a quién le habla; puede forzar
    destinatario con `@secop`, `@forense-digital`, etc.
    """
    return await route_message(
        _store,
        _runtime.list(),
        request.message,
        _context(actor, request.case_id),
        request.screen_context,
    )


@app.post("/broadcast", response_model=Broadcast)
async def broadcast(request: ChatRequest, actor: dict = Depends(_require_auth)) -> Broadcast:
    """La misma pregunta a todo el equipo. Cada agente contesta desde su ángulo."""
    return await _runtime.broadcast(request.message, _context(actor, request.case_id))
