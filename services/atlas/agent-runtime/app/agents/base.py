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

from pydantic import BaseModel

from app.schemas import AgentDescriptor, AgentResult, ToolCall

# Ya no hay timeout de servicio ni token entre servicios: el despacho es en proceso.
# Lo que acotaba SERVICE_TIMEOUT lo acota ahora la tarea ARQ que envuelve la corrida
# (shared/tareas), que ademas persiste checkpoints y sobrevive a un corte.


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


class ModuleBackedAgent(ForensicAgent):
    """
    Agente cuyo `run()` delega en un módulo de `lab-core`, **en proceso**.

    Antes esto era `ServiceBackedAgent` y hablaba HTTP:

        service_url_env = "NORMALIZATION_SERVICE_URL"
        service_default_url = "http://normalization-service:8201"

    Ninguno de esos servicios existía. Y la clase de fallo que produce una URL mala es
    la peor posible: falla **en el momento de la llamada**, en producción, no al
    arrancar. Es lo que ya había pasado con `auth-service`, que escucha en 8000 mientras
    dos servicios lo llamaban en `:8001` y `:9000` sin que nadie lo notara.

    Ahora el destino se resuelve por nombre contra `modules.registro`, así que un nombre
    equivocado revienta al construir el registro —al arrancar el proceso, con la lista
    de nombres válidos delante— y no a mitad del análisis de un expediente.

    El descriptor no cambia: su campo `service` sigue siendo la interfaz publicada del
    agente, solo que ahora resuelve a un import en lugar de a una URL.
    """

    #: Nombre en `modules.registro.CATALOGO`. Se toma del descriptor si no se declara.
    modulo: str = ""

    @property
    def nombre_modulo(self) -> str:
        return self.modulo or self.descriptor.service

    def _require_case(self, context: RunContext) -> AgentResult | None:
        if not context.case_id:
            return AgentResult(
                ok=False,
                summary=f"{self.descriptor.name} requiere un case_id para ejecutarse.",
            )
        return None

    async def run(self, context: RunContext) -> AgentResult:
        falta = self._require_case(context)
        if falta:
            return falta

        # Import diferido: el runtime puede cargarse en un proceso que no tenga los
        # modulos -por ejemplo, para inspeccionar el roster- sin arrastrarlos.
        from modules import ModuloDesconocido, obtener
        from shared.datos import ExpedienteId

        entrada = {"plan_id": context.plan_id, "task_id": context.task_id, **context.inputs}
        etiqueta = f"{self.nombre_modulo}.ejecutar"
        started = time.perf_counter()

        try:
            expediente = ExpedienteId.desde_texto(context.case_id)
            modulo = obtener(self.nombre_modulo)
            resultado = await modulo.ejecutar(expediente, entrada)
        except ModuloDesconocido as err:
            # Error de configuracion del roster, no del caso. Se distingue del fallo de
            # ejecucion porque la accion correctiva es otra: revisar el catalogo.
            took = int((time.perf_counter() - started) * 1000)
            return AgentResult(
                ok=False,
                summary=f"El agente {self.descriptor.id} apunta a un modulo inexistente: {err}",
                degraded=True,
                degraded_reason="modulo_desconocido",
                tool_calls=[ToolCall(name=etiqueta, arguments=entrada,
                                     result_summary=str(err), ok=False, took_ms=took)],
            )
        except Exception as err:  # noqa: BLE001
            # Un modulo que revienta no puede tumbar la corrida entera: el perito tiene
            # que ver que ESE analisis fallo y por que, no un error generico.
            took = int((time.perf_counter() - started) * 1000)
            return AgentResult(
                ok=False,
                summary=f"{self.nombre_modulo} fallo: {type(err).__name__}: {err}",
                degraded=True,
                degraded_reason=f"{type(err).__name__}: {err}",
                tool_calls=[ToolCall(name=etiqueta, arguments=entrada,
                                     result_summary=str(err), ok=False, took_ms=took)],
            )

        took = resultado.duracion_ms or int((time.perf_counter() - started) * 1000)
        return AgentResult(
            ok=resultado.ok,
            summary=resultado.resumen,
            data=resultado.datos,
            citations=resultado.citas,
            degraded=resultado.degradado,
            degraded_reason=resultado.motivo_degradacion,
            tool_calls=[
                ToolCall(
                    name=etiqueta,
                    arguments=entrada,
                    result_summary=resultado.resumen,
                    citations=resultado.citas,
                    ok=resultado.ok,
                    took_ms=took,
                )
            ],
        )


#: Alias de compatibilidad. El nombre viejo describia un despacho HTTP que ya no
#: existe; se conserva para no romper imports mientras se completa el Bloque 7.
ServiceBackedAgent = ModuleBackedAgent
