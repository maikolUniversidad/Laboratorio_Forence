"""
Contratos de datos del portal del perito (Zona 3).

Estos modelos son **el contrato con el frontend**: de ellos sale el openapi.json
y de ahí el cliente TypeScript. Cambiar un campo aquí es cambiar la API pública.

Los modelos de grafo replican a propósito la forma de `GraphResponse` del
knowledge-service. Hoy no se pueden importar —son servicios distintos— así que
se duplican con esta nota: cuando los módulos vivan en proceso (Bloque 7) esto
se unifica en shared/. Mientras tanto, si allí cambia un campo, aquí también.
"""
from __future__ import annotations

import enum
from typing import Any

from pydantic import BaseModel, Field


# ── Salud ────────────────────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str
    zone: str
    service: str


# ── Sesión ───────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str | None = None


class SessionResponse(BaseModel):
    """
    Respuesta del ingreso. No lleva más claims del token de los necesarios para
    que la interfaz decida qué mostrar: el resto se verifica en el servidor en
    cada petición, y exponerlos aquí solo daría al navegador información que no
    necesita.
    """

    access_token: str
    token_type: str = "bearer"
    expires_in: int | None = None
    role: str | None = None


# ── Casos ────────────────────────────────────────────────────────────────────

class CaseSummary(BaseModel):
    case_id: str
    case_number: str
    case_name: str
    status: str
    alert_count: int
    pending_validations: int
    last_updated: str


# ── Alertas ──────────────────────────────────────────────────────────────────

class AlertDecision(str, enum.Enum):
    """
    Las dos únicas decisiones que el perito puede tomar sobre una alerta.

    Antes era un `str` validado a mano dentro del handler. Como enum entra en el
    openapi.json, y el cliente TypeScript pasa a tener un tipo cerrado en vez de
    un string libre: un valor inválido deja de ser posible en el frontend.
    """

    VALIDATED = "VALIDATED"
    FALSE_POSITIVE = "FALSE_POSITIVE"


class AlertValidation(BaseModel):
    alert_id: str
    decision: AlertDecision
    notes: str
    perito_id: str


class ValidationReceipt(BaseModel):
    """
    Constancia de la firma del perito.

    Es la acción más importante del sistema —la única escritura que produce el
    laboratorio— así que la respuesta dice quién validó y cuándo, no solo que la
    operación salió bien.
    """

    alert_id: str
    case_id: str
    decision: AlertDecision
    validated_by: str
    validated_at: str


class CaseAlertsResponse(BaseModel):
    case_id: str
    # Las alertas llegan ya calculadas desde Zona 1 y su esquema completo vive
    # en shared/models/alert.py. Aquí se sirven tal cual: tipar de nuevo el
    # modelo completo obligaría a mantener dos copias de un contrato que ya es
    # largo, y el riesgo de fuga no aplica —una alerta ES lo que Zona 3 debe
    # ver. Se cierra en el Bloque 7, cuando shared/ sea importable de verdad.
    alerts: list[dict[str, Any]]


# ── Grafo ────────────────────────────────────────────────────────────────────

class GraphNodeKind(str, enum.Enum):
    DOC = "doc"
    PATTERN = "pattern"
    ENTITY = "entity"
    CASE = "case"
    ALERT = "alert"
    EVIDENCE = "evidence"
    AGENT = "agent"


class GraphNode(BaseModel):
    id: str
    label: str
    kind: GraphNodeKind
    namespace: str | None = None
    weight: float = 1.0
    case_id: str | None = None
    # Metadata libre del nodo. Aquí es donde viajan la imagen, el color y la
    # capa que el visualizador usa para pintar: son PRESENTACIÓN, no prueba.
    # Editarlas no puede modificar el registro probatorio.
    meta: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    source: str
    target: str
    kind: str
    weight: float = 1.0
    meta: dict[str, Any] = Field(default_factory=dict)


class CaseGraphResponse(BaseModel):
    """
    Grafo del caso, ya calculado en Zona 1. Zona 3 solo lo sirve.

    `degraded` y `source` no son decorativos: el peritaje debe declarar con qué
    calidad de búsqueda se produjo cada hallazgo. Si el grafo viene de los
    wikilinks de la KB porque Neo4j no contestó, el perito tiene que verlo.
    """

    case_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    source: str
    degraded: bool = False
    degraded_reason: str | None = None
    kb_version: str
    generated_at: str | None = None
