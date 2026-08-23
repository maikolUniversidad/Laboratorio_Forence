"""
Runtime de agentes: registro, ejecución con corrida persistida y broadcast.

Diferencia con ATLAS: el orquestador *decide qué hacer* (planifica, ordena
dependencias, escala al humano); el runtime *lo hace y deja registro*. ATLAS
no sabe cómo corre un agente, y el runtime no sabe por qué se le pidió.
"""
from __future__ import annotations

import asyncio
import os
from datetime import UTC

import httpx

from app.agents.base import ForensicAgent, RunContext
from app.llm import model_version
from app.schemas import (
    AgentDescriptor,
    AgentRun,
    Broadcast,
    BroadcastReply,
)
from app.store import RuntimeStore
from shared.tls import verificacion_tls

AUDIT_SERVICE_URL = os.getenv("AUDIT_SERVICE_URL", "http://audit-service:9004")
KB_VERSION = os.getenv("KB_VERSION", "kb-patrones-v1.0")
# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.
BROADCAST_CONCURRENCY = int(os.getenv("BROADCAST_CONCURRENCY", "4"))


class AgentRuntime:
    def __init__(self, store: RuntimeStore, agents: list[ForensicAgent]) -> None:
        self.store = store
        self._registry: dict[str, ForensicAgent] = {a.id: a for a in agents}

    # --- Registro ------------------------------------------------------------

    def list(self) -> list[ForensicAgent]:
        return list(self._registry.values())

    def get(self, agent_id: str) -> ForensicAgent | None:
        return self._registry.get(agent_id)

    def roster(self) -> list[dict]:
        """Ficha + última corrida de cada agente: lo que pinta el tablero."""
        out = []
        for agent in self._registry.values():
            last = self.store.last_run(agent.id)
            descriptor: AgentDescriptor = agent.descriptor
            out.append(
                {
                    **descriptor.model_dump(mode="json"),
                    "last_run": last.model_dump(mode="json") if last else None,
                }
            )
        return out

    # --- Ejecución -----------------------------------------------------------

    async def run(self, agent_id: str, context: RunContext) -> AgentRun:
        agent = self._registry.get(agent_id)
        if agent is None:
            raise KeyError(f"agente desconocido: {agent_id}")

        run = AgentRun(
            agent_id=agent_id,
            case_id=context.case_id,
            plan_id=context.plan_id,
            task_id=context.task_id,
            trigger=context.trigger,
            actor_id=context.actor_id,
            model_version=model_version(),
            kb_version=KB_VERSION,
        )

        try:
            result = await agent.run(context)
        except Exception as err:  # noqa: BLE001 — una corrida fallida se registra, no se pierde
            result = None
            run.ok = False
            run.summary = f"Excepción no controlada: {type(err).__name__}: {err}"
            run.degraded = True
            run.degraded_reason = str(err)
        else:
            run.ok = result.ok
            run.summary = result.summary
            run.citations = result.citations
            run.tool_calls = result.tool_calls
            run.degraded = result.degraded
            run.degraded_reason = result.degraded_reason

        from datetime import datetime

        run.finished_at = datetime.now(UTC).isoformat()
        self.store.insert_run(run)
        await self._audit(run, requires_validation=bool(result and result.requires_human_validation))
        return run

    async def broadcast(self, message: str, context: RunContext) -> Broadcast:
        """
        Una pregunta a todo el equipo. Útil cuando el perito no sabe a quién
        preguntarle: cada agente contesta desde su ángulo o dice que no aplica.
        La concurrencia se limita porque detrás hay una sola GPU compartida.
        """
        broadcast = Broadcast(message=message, case_id=context.case_id, actor_id=context.actor_id)
        self.store.insert_broadcast(broadcast)
        semaphore = asyncio.Semaphore(BROADCAST_CONCURRENCY)

        async def ask(agent: ForensicAgent) -> BroadcastReply:
            async with semaphore:
                try:
                    result = await agent.respond(message, context)
                    reply = BroadcastReply(
                        broadcast_id=broadcast.id,
                        agent_id=agent.id,
                        ok=result.ok,
                        reply=result.summary,
                        citations=result.citations,
                    )
                except Exception as err:  # noqa: BLE001
                    reply = BroadcastReply(
                        broadcast_id=broadcast.id,
                        agent_id=agent.id,
                        ok=False,
                        reply=f"{type(err).__name__}: {err}",
                    )
            self.store.insert_reply(reply)
            return reply

        broadcast.replies = list(await asyncio.gather(*(ask(a) for a in self._registry.values())))
        return broadcast

    # --- Auditoría -----------------------------------------------------------

    async def _audit(self, run: AgentRun, requires_validation: bool) -> None:
        """
        El audit-service es el registro que vale. Si no responde, la corrida ya
        quedó en el store local y la discrepancia salta en la conciliación —
        preferible a abortar el análisis por un log caído.
        """
        payload = {
            "event_type": "AGENT_RUN",
            "actor_id": run.actor_id or run.agent_id,
            "actor_role": "agent",
            "resource_type": "agent_run",
            "resource_id": run.id,
            "action": "RUN",
            "zone": "zona1",
            "details": {
                "agent_id": run.agent_id,
                "case_id": run.case_id,
                "plan_id": run.plan_id,
                "task_id": run.task_id,
                "ok": run.ok,
                "summary": run.summary[:2000],
                "citations": run.citations,
                "model_version": run.model_version,
                "kb_version": run.kb_version,
                "degraded": run.degraded,
                "requires_human_validation": requires_validation,
            },
        }
        try:
            async with httpx.AsyncClient(timeout=10, verify=verificacion_tls(AUDIT_SERVICE_URL)) as client:
                await client.post(f"{AUDIT_SERVICE_URL}/audit/log", json=payload)
        except Exception:  # noqa: BLE001
            pass
