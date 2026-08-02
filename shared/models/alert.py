"""
Modelos de alertas y hallazgos — corazón del output del laboratorio.
Perseo: toda alerta cita su fuente; el perito valida antes de usar.
"""
from __future__ import annotations

import enum
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class AlertSeverity(str, enum.Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class AlertStatus(str, enum.Enum):
    PENDING = "PENDING"           # esperando validación del perito
    VALIDATED = "VALIDATED"       # perito confirmó
    FALSE_POSITIVE = "FALSE_POSITIVE"
    UNDER_REVIEW = "UNDER_REVIEW"


class AlertType(str, enum.Enum):
    CONTACT_NETWORK = "CONTACT_NETWORK"         # red de contactos sospechosa
    SECOP_ANOMALY = "SECOP_ANOMALY"             # anomalía en contratos SECOP
    IMAGE_MATCH = "IMAGE_MATCH"                 # foto aparece en otro caso
    LOCATION_OVERLAP = "LOCATION_OVERLAP"       # ubicaciones coinciden
    TEMPORAL_PATTERN = "TEMPORAL_PATTERN"       # patrón temporal sospechoso
    ENTITY_COINCIDENCE = "ENTITY_COINCIDENCE"   # mismo actor en varios casos
    DOCUMENT_FORGERY = "DOCUMENT_FORGERY"       # posible falsificación


class EvidenceReference(BaseModel):
    """Cita de fuente — obligatoria en toda alerta (principio Perseo)."""

    evidence_id: UUID
    case_id: UUID
    field_path: str          # p.ej. "calls[42].contact_number"
    excerpt: str             # extracto del dato que disparó la alerta
    sha256: str              # hash del ítem de evidencia referenciado
    record_hash: str         # hash del registro específico
    model_version: str       # versión del modelo que generó la alerta
    kb_version: str          # versión de base de conocimiento usada


class Alert(BaseModel):
    """
    Alerta generada por el sistema.
    NO tiene efecto jurídico hasta que el perito la valide (status=VALIDATED).
    """

    id: UUID = Field(default_factory=uuid4)
    case_id: UUID
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    description: str
    confidence_score: float                     # 0.0–1.0
    status: AlertStatus = AlertStatus.PENDING

    # Trazabilidad completa (principio Perseo)
    sources: list[EvidenceReference]
    pattern_applied: str                        # patrón de KB que disparó la alerta
    pattern_version: str
    reasoning: str                              # razonamiento del modelo (XAI)

    # Correlación multicasos (opcional)
    related_cases: list[UUID] = Field(default_factory=list)
    cross_case_evidence: list[EvidenceReference] = Field(default_factory=list)

    # Metadatos de ciclo de vida
    generated_at: datetime = Field(default_factory=datetime.utcnow)
    generated_by_model: str
    validated_by: str | None = None
    validated_at: datetime | None = None
    validation_notes: str | None = None
