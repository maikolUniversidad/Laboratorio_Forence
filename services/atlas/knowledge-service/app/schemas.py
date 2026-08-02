"""
Contratos del G-Brain Forense — la memoria compartida de todos los agentes.

Principio Perseo: todo lo que sale del G-Brain cita su fuente. Un hit de
retrieval trae siempre `chunk_sha256` + `kb_version` para que la alerta que
lo use pueda construir su `EvidenceReference` sin inventar procedencia.
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class BackendStatus(str, enum.Enum):
    """Estado honesto de cada backend. Nunca se simula 'connected'."""

    CONNECTED = "connected"
    NOT_CONFIGURED = "not_configured"
    DEGRADED = "degraded"
    ERROR = "error"


class RetrievalMode(str, enum.Enum):
    HYBRID = "hybrid"            # keyword + vectorial fusionados con RRF
    KEYWORD = "keyword"          # solo léxico (BM25 en memoria)
    SEMANTIC = "semantic"        # solo vectorial (Qdrant)
    FALLBACK_GREP = "fallback_grep"  # degradación: grep literal sobre markdown


class KbNamespace(str, enum.Enum):
    """
    Particiones del conocimiento. `patrones`, `legal` y `jerga` son doctrina
    transversal; `caso` es conocimiento derivado de un expediente concreto y
    NUNCA se mezcla entre casos salvo petición explícita multicaso.
    """

    PATRONES = "patrones"        # patrones de tesis (SECOP, forense, etc.)
    LEGAL = "legal"              # normativa y jurisprudencia
    JERGA = "jerga"              # léxico y jerga colombiana
    METODOLOGIA = "metodologia"  # procedimiento pericial y cadena de custodia
    CASO = "caso"                # conocimiento derivado de un caso


class KbChunk(BaseModel):
    """Unidad mínima recuperable. Inmutable: si cambia el texto, cambia el id."""

    id: str                                  # sha256(doc_path + heading_path + text)[:32]
    doc_id: str
    doc_path: str                            # ruta relativa dentro de la KB
    namespace: KbNamespace
    title: str
    heading_path: list[str] = Field(default_factory=list)
    text: str
    tokens: int
    sha256: str                              # hash del texto del chunk
    kb_version: str
    tags: list[str] = Field(default_factory=list)
    case_id: str | None = None               # solo para namespace=caso
    links: list[str] = Field(default_factory=list)  # wikilinks [[otro-doc]]


class RetrievalHit(BaseModel):
    """Un resultado con su procedencia completa — apto para citar en una alerta."""

    chunk_id: str
    doc_path: str
    namespace: KbNamespace
    title: str
    heading_path: list[str]
    excerpt: str
    score: float
    rank_keyword: int | None = None
    rank_semantic: int | None = None
    chunk_sha256: str
    kb_version: str
    retrieved_by: RetrievalMode


class RetrievalQuery(BaseModel):
    query: str
    top_k: int = Field(default=8, ge=1, le=50)
    namespaces: list[KbNamespace] = Field(default_factory=list)  # vacío = todas menos caso
    case_id: str | None = None               # habilita namespace=caso de ESE caso
    mode: RetrievalMode = RetrievalMode.HYBRID
    min_score: float = 0.0


class RetrievalResponse(BaseModel):
    query: str
    mode_requested: RetrievalMode
    mode_effective: RetrievalMode            # puede diferir si hubo degradación
    degraded: bool = False
    degraded_reason: str | None = None
    kb_version: str
    hits: list[RetrievalHit]
    took_ms: int
    retrieved_at: str = Field(default_factory=_now)


# --- Grafo de conocimiento (superficie visible del G-Brain) -------------------

class GraphNodeKind(str, enum.Enum):
    DOC = "doc"                  # documento de la KB
    PATTERN = "pattern"          # patrón de tesis
    ENTITY = "entity"            # persona / empresa / NIT
    CASE = "case"
    ALERT = "alert"
    EVIDENCE = "evidence"
    AGENT = "agent"


class GraphNode(BaseModel):
    id: str
    label: str
    kind: GraphNodeKind
    namespace: KbNamespace | None = None
    weight: float = 1.0                      # tamaño relativo en la gráfica
    case_id: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    source: str
    target: str
    kind: str                                # "cita", "coincide", "deriva", "aplica"...
    weight: float = 1.0
    meta: dict[str, Any] = Field(default_factory=dict)


class GraphResponse(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    source: str                              # "neo4j" | "kb_links" (degradado)
    degraded: bool = False
    degraded_reason: str | None = None
    kb_version: str
    generated_at: str = Field(default_factory=_now)


class KbStatus(BaseModel):
    kb_version: str
    kb_path: str
    documents: int
    chunks: int
    namespaces: dict[str, int]
    keyword_index: BackendStatus
    vector_backend: BackendStatus
    graph_backend: BackendStatus
    embedding_model: str
    loaded_at: str
    notes: list[str] = Field(default_factory=list)
