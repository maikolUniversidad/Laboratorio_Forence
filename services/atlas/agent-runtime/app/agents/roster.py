"""
Roster de agentes del laboratorio.

Los `id` coinciden exactamente con los `agent_type` que emite el planificador de
ATLAS (`orchestrator/_decompose_into_tasks`), para que una tarea del plan se
despache al runtime sin traducción intermedia.

Cada agente declara qué patrones aplica: eso es lo que enlaza el roster con el
G-Brain, y lo que permite auditar qué doctrina se usó en cada caso.
"""
from __future__ import annotations

from app.agents.base import ForensicAgent, RunContext, ServiceBackedAgent
from app.schemas import AgentCapability, AgentDescriptor, AgentResult, AgentRole
from app.tools import kb_search


class NormalizationAgent(ServiceBackedAgent):
    """Parsea UFDR, Excel, correos y PDFs a un modelo común, con hash por registro."""

    service_url_env = "NORMALIZATION_SERVICE_URL"
    service_default_url = "http://normalization-service:8201"
    run_path = "/normalize/case"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="normalization-agent",
            name="Agente de Normalización",
            description=(
                "Convierte la evidencia de la copia de trabajo a un modelo común "
                "(contactos, llamadas, mensajes, archivos, contratos) y hashea cada "
                "registro. No interpreta: solo estructura."
            ),
            role=AgentRole.PIPELINE,
            service="normalization-service",
            capabilities=[AgentCapability.READ_CASE],
            can_chat=False,
            tools=[],
        )


class EnrichmentAgent(ServiceBackedAgent):
    """NER, resolución de alias y aplicación del léxico colombiano."""

    service_url_env = "ENRICHMENT_SERVICE_URL"
    service_default_url = "http://enrichment-service:8202"
    run_path = "/enrich/case"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="enrichment-agent",
            name="Agente de Enriquecimiento",
            description=(
                "Extrae entidades (personas, empresas, NIT, cuentas, lugares), resuelve "
                "alias y marca términos del léxico. Los alias sin soporte documental "
                "quedan sin resolver, nunca fusionados por parecido."
            ),
            role=AgentRole.PIPELINE,
            service="enrichment-service",
            capabilities=[AgentCapability.READ_CASE, AgentCapability.READ_KB],
            patterns=[],
            can_chat=True,
            tools=["entity_lookup", "kb_search"],
        )


class ForensicDigitalAgent(ServiceBackedAgent):
    """Comunicaciones, ubicaciones, imágenes y metadatos."""

    service_url_env = "FORENSIC_SERVICE_URL"
    service_default_url = "http://forensic-digital:8301"
    run_path = "/analyze/case"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="forensic-digital-agent",
            name="Agente Forense Digital",
            description=(
                "Correlaciona llamadas, mensajes, ubicaciones, imágenes y metadatos EXIF. "
                "Detecta coubicación temporal y trazas documentales anacrónicas."
            ),
            role=AgentRole.SPECIALIZED,
            service="forensic-digital",
            capabilities=[
                AgentCapability.READ_CASE,
                AgentCapability.READ_KB,
                AgentCapability.EMIT_ALERT,
            ],
            patterns=["FOR-P01", "FOR-P02"],
            can_chat=True,
            tools=["forensic_timeline", "entity_lookup", "kb_search", "case_graph"],
            escalates_to_human=True,
        )


class SecopAgent(ServiceBackedAgent):
    """Anomalías de contratación pública y redes de contratistas."""

    service_url_env = "SECOP_SERVICE_URL"
    service_default_url = "http://secop-analysis:8302"
    run_path = "/analyze/case"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="secop-agent",
            name="Agente SECOP",
            description=(
                "Analiza procesos de contratación: pliegos gemelos, oferente único, "
                "competencia aparente, fraccionamiento y redes de contratistas."
            ),
            role=AgentRole.SPECIALIZED,
            service="secop-analysis",
            capabilities=[
                AgentCapability.READ_CASE,
                AgentCapability.READ_KB,
                AgentCapability.READ_GRAPH,
                AgentCapability.EMIT_ALERT,
            ],
            patterns=["SECOP-P01", "SECOP-P02", "SECOP-P03"],
            can_chat=True,
            tools=["secop_processes", "case_graph", "entity_lookup", "kb_search"],
            escalates_to_human=True,
        )


class MultiCaseAgent(ServiceBackedAgent):
    """Correlación entre los casos del acervo."""

    service_url_env = "MULTICASE_SERVICE_URL"
    service_default_url = "http://multi-case:8303"
    run_path = "/correlate/case"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="multi-case-agent",
            name="Agente Multicaso",
            description=(
                "Cruza entidades, imágenes y patrones contra los demás casos del acervo. "
                "Comparte la coincidencia y su hash, nunca el contenido del otro expediente."
            ),
            role=AgentRole.SPECIALIZED,
            service="multi-case",
            capabilities=[
                AgentCapability.READ_CASE,
                AgentCapability.CROSS_CASE,
                AgentCapability.READ_GRAPH,
                AgentCapability.EMIT_ALERT,
            ],
            patterns=["SECOP-P03", "FOR-P02"],
            can_chat=True,
            tools=["cross_case_lookup", "entity_lookup", "case_graph", "kb_search"],
            escalates_to_human=True,
        )


class AlertAgent(ServiceBackedAgent):
    """Clasifica, prioriza y documenta las alertas. Siempre escala al perito."""

    service_url_env = "ALERT_SERVICE_URL"
    service_default_url = "http://alert-service:8204"
    run_path = "/alerts/generate"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="alert-agent",
            name="Agente de Alertas",
            description=(
                "Consolida los hallazgos de los agentes especializados, asigna severidad "
                "y confianza, verifica que cada alerta cite su fuente y la deja en PENDING "
                "para validación del perito."
            ),
            role=AgentRole.PIPELINE,
            service="alert-service",
            capabilities=[
                AgentCapability.READ_CASE,
                AgentCapability.READ_KB,
                AgentCapability.EMIT_ALERT,
            ],
            can_chat=True,
            tools=["case_alerts", "kb_search", "case_graph"],
            escalates_to_human=True,
        )

    async def run(self, context: RunContext) -> AgentResult:
        result = await super().run(context)
        # Invariante del sistema: nada que salga de este agente puede darse por
        # cerrado sin firma humana, responda lo que responda el servicio.
        result.requires_human_validation = True
        return result


class ReportAgent(ServiceBackedAgent):
    """Borrador del informe pericial vía RAG sobre alertas ya validadas."""

    service_url_env = "REPORT_SERVICE_URL"
    service_default_url = "http://report-service:8205"
    run_path = "/report/draft"

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="report-agent",
            name="Agente de Informe",
            description=(
                "Redacta el borrador del informe a partir de alertas VALIDADAS, con la "
                "cita textual de cada fuente y la declaración de versiones. Un borrador "
                "no es un informe: lo firma el perito."
            ),
            role=AgentRole.PIPELINE,
            service="report-service",
            capabilities=[
                AgentCapability.READ_CASE,
                AgentCapability.READ_KB,
                AgentCapability.DRAFT_REPORT,
            ],
            can_chat=True,
            tools=["case_alerts", "kb_search"],
            escalates_to_human=True,
        )

    async def run(self, context: RunContext) -> AgentResult:
        result = await super().run(context)
        result.requires_human_validation = True
        return result


class DoctrineAgent(ForensicAgent):
    """
    Agente de doctrina: el único que no toca un caso. Responde sobre patrones,
    normativa y metodología leyendo el G-Brain. Es a quien el Conductor rutea
    las preguntas de "¿cómo se detecta X?" sin exponer ningún expediente.
    """

    @property
    def descriptor(self) -> AgentDescriptor:
        return AgentDescriptor(
            id="doctrina-agent",
            name="Agente de Doctrina",
            description=(
                "Consulta la base de conocimiento: patrones de tesis, umbrales, "
                "contra-hipótesis, normativa y metodología pericial. No accede a casos."
            ),
            role=AgentRole.SUPPORT,
            service="knowledge-service",
            capabilities=[AgentCapability.READ_KB],
            can_chat=True,
            tools=["kb_search"],
        )

    async def run(self, context: RunContext) -> AgentResult:
        """Sin pregunta concreta, reporta el estado de la doctrina cargada."""
        call = await kb_search(query="patrones de tesis vigentes", top_k=5)
        return AgentResult(
            ok=call.ok,
            summary=call.result_summary if call.ok else f"G-Brain no disponible: {call.result_summary}",
            citations=call.citations,
            tool_calls=[call],
            degraded=not call.ok,
            degraded_reason=None if call.ok else call.result_summary,
        )

    async def respond(self, message: str, context: RunContext) -> AgentResult:
        """Consulta directa a la KB. El chat con modelo lo arma `chat.py`."""
        call = await kb_search(query=message, case_id=None, top_k=6)
        return AgentResult(
            ok=call.ok,
            summary=call.result_summary,
            citations=call.citations,
            tool_calls=[call],
            degraded=not call.ok,
        )


def build_roster() -> list[ForensicAgent]:
    """Orden = orden del pipeline. El tablero lo respeta al pintar el roster."""
    return [
        NormalizationAgent(),
        EnrichmentAgent(),
        ForensicDigitalAgent(),
        SecopAgent(),
        MultiCaseAgent(),
        AlertAgent(),
        ReportAgent(),
        DoctrineAgent(),
    ]
