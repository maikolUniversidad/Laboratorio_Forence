"""
Correlation Service — núcleo analítico del laboratorio.
Embeddings semánticos + búsqueda vectorial + grafo de contactos.
Corre con GPU. Principio Perseo: cada correlación cita su fuente.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, PointStruct
from neo4j import AsyncGraphDatabase

app = FastAPI(title="Correlation Service", docs_url=None, redoc_url=None)

QDRANT_URL = os.getenv("QDRANT_URL", "https://qdrant:6333")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY")
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://neo4j:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

VECTOR_DIM = 768          # nomic-embed-text
SIMILARITY_THRESHOLD = float(os.getenv("CORRELATION_CONFIDENCE_THRESHOLD", "0.75"))

_qdrant: QdrantClient | None = None
_neo4j = None


class CorrelationRequest(BaseModel):
    case_id: str
    text_chunks: list[str]
    entity_ids: list[str] = []
    search_across_cases: bool = True


class CorrelationResult(BaseModel):
    correlation_id: str
    case_id: str
    matches: list[dict]
    graph_connections: list[dict]
    confidence_score: float
    model_version: str
    kb_version: str
    generated_at: str


@app.on_event("startup")
async def startup():
    global _qdrant, _neo4j
    _qdrant = QdrantClient(
        url=QDRANT_URL,
        api_key=QDRANT_API_KEY,
        https=QDRANT_URL.startswith("https"),
    )
    driver = AsyncGraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    _neo4j = driver

    # Crear colecciones si no existen
    for collection in ["cases", "knowledge_base"]:
        try:
            _qdrant.get_collection(collection)
        except Exception:
            _qdrant.create_collection(
                collection_name=collection,
                vectors_config=VectorParams(size=VECTOR_DIM, distance=Distance.COSINE),
            )


@app.get("/health")
async def health():
    return {"status": "ok", "service": "correlation-service"}


@app.post("/correlate", response_model=CorrelationResult)
async def correlate(request: CorrelationRequest):
    """
    Correlaciona texto y entidades contra el acervo completo de casos.
    Toda coincidencia incluye: evidence_id, hash, modelo y versión de KB.
    """
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer("nomic-ai/nomic-embed-text-v1", trust_remote_code=True)
    embeddings = model.encode(request.text_chunks, normalize_embeddings=True)

    vector_matches = []
    for i, embedding in enumerate(embeddings):
        results = _qdrant.search(
            collection_name="cases",
            query_vector=embedding.tolist(),
            limit=10,
            score_threshold=SIMILARITY_THRESHOLD,
            query_filter={
                "must_not": [
                    {"key": "case_id", "match": {"value": request.case_id}}
                ]
            } if not request.search_across_cases else None,
        )
        for r in results:
            vector_matches.append({
                "chunk_index": i,
                "matched_case_id": r.payload.get("case_id"),
                "matched_evidence_id": r.payload.get("evidence_id"),
                "evidence_hash": r.payload.get("sha256"),
                "similarity_score": r.score,
                "excerpt": r.payload.get("text_excerpt", "")[:200],
                "model_version": "nomic-embed-text-v1",
            })

    graph_connections = await _query_graph_connections(request.entity_ids, request.case_id)

    overall_score = max((m["similarity_score"] for m in vector_matches), default=0.0)

    return CorrelationResult(
        correlation_id=str(uuid.uuid4()),
        case_id=request.case_id,
        matches=vector_matches,
        graph_connections=graph_connections,
        confidence_score=overall_score,
        model_version="nomic-embed-text-v1.0",
        kb_version=os.getenv("KB_VERSION", "v1.0"),
        generated_at=datetime.now(timezone.utc).isoformat(),
    )


@app.post("/index")
async def index_evidence(payload: dict):
    """Indexa evidencia normalizada en el vector store para correlación futura."""
    if not payload.get("text") or not payload.get("evidence_id"):
        raise HTTPException(400, "Requiere text y evidence_id")

    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer("nomic-ai/nomic-embed-text-v1", trust_remote_code=True)
    embedding = model.encode([payload["text"]], normalize_embeddings=True)[0]

    _qdrant.upsert(
        collection_name="cases",
        points=[PointStruct(
            id=str(uuid.uuid4()),
            vector=embedding.tolist(),
            payload={
                "case_id": payload["case_id"],
                "evidence_id": payload["evidence_id"],
                "sha256": payload.get("sha256"),
                "text_excerpt": payload["text"][:500],
            },
        )],
    )
    return {"status": "indexed"}


async def _query_graph_connections(entity_ids: list[str], case_id: str) -> list[dict]:
    if not entity_ids or not _neo4j:
        return []
    async with _neo4j.session() as session:
        result = await session.run(
            """
            MATCH (e:Entity)-[r]-(other:Entity)
            WHERE e.id IN $entity_ids AND other.case_id <> $case_id
            RETURN e.id as source, type(r) as relation,
                   other.id as target, other.case_id as target_case,
                   other.name as target_name
            LIMIT 50
            """,
            entity_ids=entity_ids,
            case_id=case_id,
        )
        return [dict(record) async for record in result]
