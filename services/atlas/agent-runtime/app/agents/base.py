"""
Contrato de agente. Un agente es un objeto con trabajo real, no un prompt.

    descriptor   → ficha pública (roster, capacidades, patrones que aplica)
    run()        → ejecuta su tarea contra el microservicio que le corresponde
    respond()    → responde una pregunta del perito (por defecto: chat con tools)
    chat_tools() → qué puede leer durante la conversación

Reglas que ningún agente puede romper:
  1. READ-ONLY. Ningún agente valida, firma, publica ni modifica evidencia.
  2. Toda afirmación sale con cita (`citations`) o se marca como no sustentada.
  3. Si el servicio de respaldo no responde, `ok=False` con el motivo. Jamás se
     rellena con una respuesta plausible: un peritaje no admite relleno.
"""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod

import httpx
from pydantic import BaseModel

from app.schemas import AgentDescriptor, AgentResult, ToolCall

from shared.tls import verificacion_tls

# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.
SERVICE_TIMEOUT = float(os.getenv("AGENT_SERVICE_TIMEOUT_SECONDS", "120"))
SERVICE_TOKEN = os.getenv("SERVICE_TOKEN", "")


class RunContext(BaseModel):
    """Contexto de una ejecución. `case_id` es obligatorio para trabajo de caso."""

    case_id: str | None = None
    plan_id: str | None = None
    task_id: str | None = None
    actor_id: str | None = None
    trigger: str = "manual"
    inputs: dict = {}


class ForensicAgent(ABC):
    """Base de todos los agentes del laboratorio."""

    @property
    @abstractmethod
    def descriptor(self) -> AgentDescriptor: ...

    @property
    def id(self) -> str:
        return self.descriptor.id

    @abstractmethod
    async def run(self, context: RunContext) -> AgentResult:
        """Trabajo real del agente. Debe devolver `ok=False` antes que inventar."""

    async def respond(self, message: str, context: RunContext) -> AgentResult:
        """
        Entrada conversacional. Por defecto no está implementada: el agente que
        no sabe conversar reporta su último estado en vez de improvisar.
        El chat con modelo lo arma `chat.py` para los agentes con `can_chat`.
        """
        result = await self.run(context)
        return AgentResult(
            ok=result.ok,
            summary=f"[{self.descriptor.name}] {result.summary}",
            data=result.data,
            citations=result.citations,
            tool_calls=result.tool_calls,
            degraded=result.degraded,
            degraded_reason=result.degraded_reason,
        )

    def chat_tools(self) -> list[str]:
        """Nombres de herramientas de `tools.py` que este agente puede invocar."""
        return list(self.descriptor.tools)

    def system_prompt(self, screen_context: str | None = None) -> str:
        """Prompt del agente. El bloque de reglas duras es idéntico para todos."""
        lines = [
            f"Eres {self.descriptor.name}, un agente perito del Laboratorio Forense Digital.",
            self.descriptor.description,
            "",
            "REGLAS INNEGOCIABLES:",
            "- Eres SOLO LECTURA. Nunca afirmes haber validado, firmado, enviado o publicado nada.",
            "- Toda afirmación debe apoyarse en una herramienta que hayas invocado. Si no tienes",
            "  la fuente, dilo de forma explícita: 'no tengo evidencia para sostener eso'.",
            "- No emites conclusiones jurídicas. Reportas observaciones sobre el dato.",
            "- Antes de señalar un patrón, enuncia las contra-hipótesis que descartaste.",
            "- Ninguna alerta tiene efecto hasta que el perito la valide y la firme.",
            "- Responde en español, en tono técnico y directo. Sin adornos.",
        ]
        if self.descriptor.patterns:
            lines.append(f"- Patrones que aplicas: {', '.join(self.descriptor.patterns)}.")
        if screen_context:
            lines += [
                "",
                "El perito está viendo esta pantalla; úsala como anclaje cuando diga "
                "'esto' o 'aquí':",
                screen_context[:4000],
            ]
        return "\n".join(lines)


class ServiceBackedAgent(ForensicAgent):
    """
    Agente cuyo `run()` delega en un microservicio del pipeline.

    El runtime no reimplementa análisis: el trabajo pesado vive en su servicio
    (normalización, correlación, SECOP…). El agente es la fachada que Atlas
    invoca, que registra la corrida y que sabe conversar sobre el resultado.
    """

    service_url_env: str = ""
    service_default_url: str = ""
    run_path: str = "/run"

    @property
    def service_url(self) -> str:
        return os.getenv(self.service_url_env, self.service_default_url)

    async def _call_service(self, path: str, body: dict) -> tuple[bool, object, int]:
        started = time.perf_counter()
        headers = {"Authorization": f"Bearer {SERVICE_TOKEN}"} if SERVICE_TOKEN else {}
        try:
            async with httpx.AsyncClient(timeout=SERVICE_TIMEOUT, verify=verificacion_tls(self.service_url)) as client:
                resp = await client.post(f"{self.service_url}{path}", json=body, headers=headers)
                resp.raise_for_status()
                took = int((time.perf_counter() - started) * 1000)
                return True, resp.json(), took
        except Exception as err:  # noqa: BLE001
            took = int((time.perf_counter() - started) * 1000)
            return False, f"{type(err).__name__}: {err}", took

    def _require_case(self, context: RunContext) -> AgentResult | None:
        if not context.case_id:
            return AgentResult(
                ok=False,
                summary=f"{self.descriptor.name} requiere un case_id para ejecutarse.",
            )
        return None

    async def run(self, context: RunContext) -> AgentResult:
        missing = self._require_case(context)
        if missing:
            return missing

        body = {
            "case_id": context.case_id,
            "plan_id": context.plan_id,
            "task_id": context.task_id,
            **context.inputs,
        }
        ok, payload, took = await self._call_service(self.run_path, body)

        if not ok:
            return AgentResult(
                ok=False,
                summary=f"{self.descriptor.service} no respondió: {payload}",
                degraded=True,
                degraded_reason=str(payload),
                tool_calls=[
                    ToolCall(
                        name=f"{self.descriptor.service}{self.run_path}",
                        arguments=body,
                        result_summary=str(payload),
                        ok=False,
                        took_ms=took,
                    )
                ],
            )

        data = payload if isinstance(payload, dict) else {"result": payload}
        return AgentResult(
            ok=bool(data.get("ok", True)),
            summary=str(data.get("summary") or self._summarize(data)),
            data=data,
            citations=list(data.get("citations", [])),
            requires_human_validation=bool(data.get("requires_human_validation", False)),
            tool_calls=[
                ToolCall(
                    name=f"{self.descriptor.service}{self.run_path}",
                    arguments=body,
                    result_summary=str(data.get("summary") or "ejecución completada"),
                    citations=list(data.get("citations", [])),
                    ok=True,
                    took_ms=took,
                )
            ],
        )

    def _summarize(self, data: dict) -> str:
        """Resumen por defecto cuando el servicio no trae uno propio."""
        counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
        if counts:
            return "; ".join(f"{k}: {n}" for k, n in counts.items())
        return "Ejecución completada sin resumen del servicio."
