"""
Modelos de dominio compartidos: Evidencia, Caso, Cadena de Custodia.
Perseo — principio rector: ningún dato sin hash; toda evidencia con custodia.
"""
from __future__ import annotations

import enum
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator


class EvidenceFormat(str, enum.Enum):
    UFDR = "ufdr"          # Cellebrite
    EXCEL = "xlsx"
    CSV = "csv"
    TXT = "txt"
    EML = "eml"            # correo
    PDF = "pdf"
    DOCX = "docx"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    DISK_IMAGE = "disk_image"


class ClassificationLevel(str, enum.Enum):
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"
    INTERNAL = "INTERNAL"


class CustodyAction(str, enum.Enum):
    RECEIVED = "RECEIVED"
    INGESTED = "INGESTED"
    HASHED = "HASHED"
    COPIED = "COPIED"
    ANALYZED = "ANALYZED"
    REPORTED = "REPORTED"
    TRANSFERRED = "TRANSFERRED"


class EvidenceItem(BaseModel):
    """Ítem de evidencia. Una vez creado, es inmutable (WORM)."""

    id: UUID = Field(default_factory=uuid4)
    case_id: UUID
    filename: str
    format: EvidenceFormat
    size_bytes: int
    sha256: str
    sha3_256: str
    classification: ClassificationLevel = ClassificationLevel.CONFIDENTIAL
    source_description: str                     # "Cellebrite UFDR — iPhone 13 / IMEI 123..."
    extraction_tool: str                        # "Cellebrite UFED 7.75.0"
    extraction_date: datetime
    chain_of_custody_ref: str                   # número del acta en papel
    storage_path: str                           # ruta cifrada en MinIO
    encryption_key_id: str                      # ID de clave en Vault
    ingested_at: datetime = Field(default_factory=datetime.utcnow)
    ingested_by: str                            # ID del operador

    class Config:
        frozen = True  # inmutable tras creación


class CustodyEvent(BaseModel):
    """Evento de cadena de custodia — append-only, nunca se borra."""

    id: UUID = Field(default_factory=uuid4)
    evidence_id: UUID
    case_id: UUID
    action: CustodyAction
    actor_id: str
    actor_role: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    notes: str | None = None
    previous_hash: str                          # hash de la entrada anterior (chain)
    event_hash: str                             # hash de este evento completo

    class Config:
        frozen = True


class Case(BaseModel):
    """Caso forense. Inmutable en sus campos de identidad."""

    id: UUID = Field(default_factory=uuid4)
    case_number: str                            # número oficial del proceso
    case_name: str
    origin_entity: str                          # Fiscalía / Contraloría / Policía
    assigned_perito_id: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    status: str = "active"
    classification: ClassificationLevel = ClassificationLevel.CONFIDENTIAL
    evidence_items: list[UUID] = Field(default_factory=list)

    @field_validator("case_number")
    @classmethod
    def case_number_format(cls, v: str) -> str:
        v = v.strip().upper()
        if not v:
            raise ValueError("El número de caso no puede estar vacío")
        return v
