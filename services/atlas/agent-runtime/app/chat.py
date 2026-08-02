"""
Chat por agente: historia rodante + prompt del agente + sus herramientas.

Bucle de herramientas acotado a `MAX_TOOL_ROUNDS`: el modelo pide una lectura,
se ejecuta, se le devuelve el resultado y se le da otra oportunidad. El tope
existe porque un agente que se queda leyendo indefinidamente bloquea al perito
y consume GPU que hace falta para el pipeline.

El turno `tool` se persiste (lo pinta el feed de actividad y lo audita el
perito), pero solo se reinyecta al modelo dentro de la misma vuelta. En turnos
posteriores el modelo ve su propia prosa, no el volcado crudo.
"""
from __future__ import annotations

import os

from app.agents.base import ForensicAgent, RunContext
from app.llm import chat as llm_chat
from app.schemas import AgentMessage, ChatResponse, ToolCall
from app.store import RuntimeStore
from app.tools import invoke, specs_for

MAX_TOOL_ROUNDS = int(os.getenv("MAX_TOOL_ROUNDS", "3"))
HISTORY_LIMIT = int(os.getenv("CHAT_HISTORY_LIMIT", "24"))


def _fill_case(arguments: dict, case_id: str | None) -> dict:
    """El modelo olvida el case_id con frecuencia; se inyecta el del contexto."""
    if case_id and "case_id" in arguments and not arguments.get("case_id"):
        arguments["case_id"] = case_id
    if case_id and "case_id" not in arguments:
        arguments = {**arguments, "case_id": case_id}
    return arguments


async def chat_with_agent(
    store: RuntimeStore,
    agent: ForensicAgent,
    message: str,
    context: RunContext,
    screen_context: str | None = None,
) -> ChatResponse:
    store.insert_message(
        AgentMessage(
            agent_id=agent.id,
            case_id=context.case_id,
            role="user",
            content=message,
            actor_id=context.actor_id,
        )
    )

    history = store.messages(agent.id, context.case_id, limit=HISTORY_LIMIT)
    llm_messages = [
        {"role": m.role, "content": m.content} for m in history if m.role in ("user", "assistant")
    ]

    tool_names = agent.chat_tools()
    specs = specs_for(tool_names)
    system = agent.system_prompt(screen_context)

    executed: list[ToolCall] = []
    citations: list[str] = []
    degraded = False
    reply = ""

    for _ in range(MAX_TOOL_ROUNDS):
        result = await llm_chat(system=system, messages=llm_messages, tools=specs or None)

        if result.get("error"):
            degraded = True
            reply = (
                f"El modelo local no respondió ({result['error']}). "
                "No emito conclusiones sin inferencia disponible."
            )
            break

        requested = result.get("tool_calls") or []
        if not requested:
            reply = result.get("text", "")
            break

        round_calls: list[ToolCall] = []
        for call in requested:
            name = call.get("name", "")
            if name not in tool_names:
                round_calls.append(
                    ToolCall(
                        name=name,
                        arguments=call.get("arguments", {}),
                        result_summary=f"Herramienta '{name}' no autorizada para {agent.id}.",
                        ok=False,
                    )
                )
                continue
            executed_call = await invoke(name, _fill_case(dict(call.get("arguments", {})), context.case_id))
            round_calls.append(executed_call)

        executed.extend(round_calls)
        for call in round_calls:
            citations.extend(call.citations)
            if not call.ok:
                degraded = True

        store.insert_message(
            AgentMessage(
                agent_id=agent.id,
                case_id=context.case_id,
                role="tool",
                content="\n\n".join(f"{c.name} → {c.result_summary}" for c in round_calls),
                tool_calls=round_calls,
                actor_id=context.actor_id,
            )
        )

        # Se reinyecta como turno de usuario: los proveedores locales no aceptan
        # de forma uniforme el rol `tool`, y esto funciona igual en Ollama y vLLM.
        llm_messages.append(
            {
                "role": "user",
                "content": "Resultado de las herramientas:\n"
                + "\n\n".join(f"{c.name} → {c.result_summary}" for c in round_calls)
                + "\n\nResponde ahora citando de dónde sale cada afirmación.",
            }
        )
    else:
        reply = reply or (
            "Alcancé el límite de lecturas sin llegar a una respuesta sustentada. "
            "Acote la pregunta o consulte el detalle en el tablero."
        )
        degraded = True

    if not reply:
        reply = "Sin respuesta del modelo."
        degraded = True

    store.insert_message(
        AgentMessage(
            agent_id=agent.id,
            case_id=context.case_id,
            role="assistant",
            content=reply,
            actor_id=context.actor_id,
        )
    )

    return ChatResponse(
        agent_id=agent.id,
        reply=reply,
        citations=sorted(set(citations)),
        tool_calls=executed,
        messages=store.messages(agent.id, context.case_id, limit=HISTORY_LIMIT),
        degraded=degraded,
    )
