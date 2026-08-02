"""
Conductor — la ventanilla única del perito hacia los agentes.

El perito no debería tener que saber que existen ocho agentes. Escribe su
pregunta y el Conductor decide quién la contesta:

  1. `@agente` explícito → va a ese agente, sin modelo de por medio.
  2. Reglas léxicas      → determinista y sin GPU para los casos evidentes.
  3. Modelo local        → última instancia, elige del roster.

El routing nunca falla duro: un `@nombre` inexistente cae al paso 2, y si el
modelo no responde se rutea al agente de doctrina, que al menos puede contestar
sobre método sin tocar el caso.

Ojo: esto NO reemplaza a ATLAS. ATLAS dirige el análisis del caso; el Conductor
solo enruta conversación. Un plan de trabajo lo arma el orquestador.
"""
from __future__ import annotations

import re
import unicodedata

from app.agents.base import ForensicAgent, RunContext
from app.chat import chat_with_agent
from app.llm import chat as llm_chat
from app.schemas import ConductorResponse
from app.store import RuntimeStore

AT_PREFIX = re.compile(r"^@(\S+)\s*")

FALLBACK_AGENT = "doctrina-agent"

# Reglas léxicas: resuelven la mayoría de preguntas sin gastar una llamada al
# modelo. Orden importa — la primera que coincide gana.
ROUTING_RULES: list[tuple[str, list[str]]] = [
    ("secop-agent", [
        "secop", "pliego", "licitacion", "contrato", "contratacion", "adjudicacion",
        "proponente", "oferente", "interventoria", "fraccionamiento", "nit",
    ]),
    ("forensic-digital-agent", [
        "llamada", "mensaje", "whatsapp", "ubicacion", "celda", "exif", "metadato",
        "imagen", "foto", "dispositivo", "celular", "chat", "coubicacion", "timeline",
    ]),
    ("multi-case-agent", [
        "otro caso", "otros casos", "acervo", "multicaso", "cruce", "aparece tambien",
        "coincide con", "correlacion entre casos",
    ]),
    ("alert-agent", [
        "alerta", "alertas", "severidad", "falso positivo", "pendiente de validacion",
        "prioridad", "score",
    ]),
    ("report-agent", [
        "informe", "borrador", "redactar", "reporte pericial", "conclusion", "capitulo",
    ]),
    ("enrichment-agent", [
        "entidad", "entidades", "alias", "ner", "persona", "empresa", "nombre",
        "jerga", "lexico",
    ]),
    ("doctrina-agent", [
        "patron", "patrones", "umbral", "contra-hipotesis", "metodologia", "norma",
        "ley", "jurisprudencia", "como se detecta", "que significa", "doctrina",
    ]),
]


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _slug(text: str) -> str:
    return re.sub(r"(^-|-$)", "", re.sub(r"[^a-z0-9]+", "-", _normalize(text)))


def _match_explicit(agents: list[ForensicAgent], token: str) -> ForensicAgent | None:
    slug = _slug(token)
    for agent in agents:
        if agent.id == token or agent.id == slug or _slug(agent.descriptor.name) == slug:
            return agent
        # `@secop` debe alcanzar a `secop-agent` sin escribir el sufijo.
        if agent.id.removesuffix("-agent") == slug:
            return agent
    return None


def _match_rules(agents: list[ForensicAgent], message: str) -> tuple[str | None, str]:
    available = {a.id for a in agents}
    haystack = _normalize(message)
    for agent_id, keywords in ROUTING_RULES:
        if agent_id not in available:
            continue
        hit = next((kw for kw in keywords if kw in haystack), None)
        if hit:
            return agent_id, f"regla léxica: '{hit}'"
    return None, ""


async def _match_model(agents: list[ForensicAgent], message: str) -> tuple[str, str]:
    roster = "\n".join(f"- {a.id}: {a.descriptor.name} — {a.descriptor.description}" for a in agents)
    system = (
        "Eres el Conductor del Laboratorio Forense Digital. Elige el ÚNICO agente "
        "más adecuado para el mensaje del perito.\n"
        "Responde SOLO con el id del agente, sin explicación ni puntuación.\n"
        "Opciones:\n" + roster
    )
    result = await llm_chat(system=system, messages=[{"role": "user", "content": message}])
    if result.get("error"):
        return FALLBACK_AGENT, f"modelo no disponible ({result['error']}), ruteo por defecto"
    picked = re.sub(r"[^a-zA-Z0-9_-]", "", (result.get("text", "").strip().split() or [""])[0])
    if any(a.id == picked for a in agents):
        return picked, "elección del modelo local"
    return FALLBACK_AGENT, f"el modelo devolvió '{picked}' (no está en el roster), ruteo por defecto"


async def route_message(
    store: RuntimeStore,
    agents: list[ForensicAgent],
    message: str,
    context: RunContext,
    screen_context: str | None = None,
) -> ConductorResponse:
    routable = [a for a in agents if a.descriptor.can_chat]
    if not routable:
        raise RuntimeError("no hay agentes conversacionales registrados")

    delivered = message
    target: ForensicAgent | None = None
    reason = ""

    explicit = AT_PREFIX.match(message)
    if explicit:
        found = _match_explicit(routable, explicit.group(1))
        if found:
            target = found
            reason = f"destinatario explícito @{explicit.group(1)}"
            delivered = AT_PREFIX.sub("", message).strip() or message

    if target is None:
        agent_id, rule_reason = _match_rules(routable, message)
        if agent_id:
            target = next(a for a in routable if a.id == agent_id)
            reason = rule_reason

    if target is None:
        agent_id, model_reason = await _match_model(routable, message)
        target = next((a for a in routable if a.id == agent_id), routable[0])
        reason = model_reason

    # El agente de doctrina no debe recibir case_id: no tiene por qué ver casos.
    delivery_context = context
    if target.id == FALLBACK_AGENT and context.case_id:
        delivery_context = context.model_copy(update={"case_id": None})

    result = await chat_with_agent(store, target, delivered, delivery_context, screen_context)
    return ConductorResponse(
        **result.model_dump(),
        routed_to=target.id,
        routing_reason=reason,
    )
