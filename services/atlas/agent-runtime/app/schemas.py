"""
Contratos del Agent Runtime (Libro III de Perseo — multiagente).

Un agente aquí no es un prompt: es un objeto con `run()` real que consulta
servicios reales y deja una corrida persistida. Si un agente no puede hacer su
trabajo, devuelve `ok=False` con el motivo — nunca inventa un resultado.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uuid() -> str:
    return str(uuid.uuid4())


class AgentCapability(str, enum.Enum):
    """
    Capacidades declaradas. El policy-engine autoriza por capacidad, no por
    agente: si un agente pide algo fuera de lo declarado, se rechaza.
    """

    READ_KB = "read_kb"                  # consultar el G-Brain
    READ_CASE = "read_case"              # leer resultados normalizados del caso
    READ_GRAPH = "read_graph"            # consultar el grafo Neo4j
    CROSS_CASE = "cross_case"            # correlacionar entre casos del acervo
    EMIT_ALERT = "emit_alert"            # proponer alertas (siempre PENDING)
    DRAFT_REPORT = "draft_report"        # redactar borrador de informe


class AgentRole(str, enum.Enum):
    PIPELINE = "pipeline"                # etapas del procesamiento
    SPECIALIZED = "specialized"          # análisis de dominio
    SUPPORT = "support"                  # apoyo al perito


class ToolCall(BaseModel):
    """Cada lectura que hizo un agente queda registrada: trazabilidad XAI."""

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_summary: str
    citations: list[str] = Field(default_factory=list)  # chunk_ids / record_hashes
    ok: bool = True
    took_ms: int = 0


class AgentResult(BaseModel):
    """Lo que devuelve `run()` o `respond()`."""

    ok: bool
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    citations: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    requires_human_validation: bool = False
    degraded: bool = False
    degraded_reason: str | None = None


class AgentRun(BaseModel):
    """Registro persistido de una ejecución. Alimenta el tablero y la auditoría."""

    id: str = Field(default_factory=_uuid)
    agent_id: str
    case_id: str | None = None
    plan_id: str | None = None
    task_id: str | None = None
    trigger: str = "manual"              # manual | atlas | schedule | broadcast
    actor_id: str | None = None
    started_at: str = Field(default_factory=_now)
    finished_at: str | None = None
    ok: bool = False
    summary: str = ""
    citations: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    model_version: str = ""
    kb_version: str = ""
    degraded: bool = False
    degraded_reason: str | None = None


class AgentMessage(BaseModel):
    """Turno de conversación con un agente. Historia rodante por agente y caso."""

    id: str = Field(default_factory=_uuid)
    agent_id: str
    case_id: str | None = None
    role: str                            # user | assistant | tool
    content: str
    tool_calls: list[ToolCall] = Field(default_factory=list)
    actor_id: str | None = None
    created_at: str = Field(default_factory=_now)


class BroadcastReply(BaseModel):
    id: str = Field(default_factory=_uuid)
    broadcast_id: str
    agent_id: str
    ok: bool
    reply: str
    citations: list[str] = Field(default_factory=list)
    finished_at: str = Field(default_factory=_now)


class Broadcast(BaseModel):
    """Una pregunta a todo el equipo de agentes a la vez."""

    id: str = Field(default_factory=_uuid)
    message: str
    case_id: str | None = None
    actor_id: str | None = None
    created_at: str = Field(default_factory=_now)
    replies: list[BroadcastReply] = Field(default_factory=list)


class AgentDescriptor(BaseModel):
    """Ficha pública de un agente — lo que ve el roster y el Conductor."""

    id: str
    name: str
    description: str
    role: AgentRole
    service: str                         # microservicio que ejecuta el trabajo real
    capabilities: list[AgentCapability]
    patterns: list[str] = Field(default_factory=list)   # pattern_ids que aplica
    can_chat: bool = False
    tools: list[str] = Field(default_factory=list)
    escalates_to_human: bool = False


class ChatRequest(BaseModel):
    message: str
    case_id: str | None = None
    screen_context: str | None = None    # qué está mirando el perito


class ChatResponse(BaseModel):
    agent_id: str
    reply: str
    citations: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    messages: list[AgentMessage] = Field(default_factory=list)
    degraded: bool = False


class ConductorResponse(ChatResponse):
    routed_to: str
    routing_reason: str
