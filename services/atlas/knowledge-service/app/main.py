"""
Knowledge Service — G-Brain Forense (Libro V y VI de Perseo).

Una sola memoria compartida para todos los agentes. No hay memoria privada por
agente: si el agente SECOP aprende un patrón, el agente multicaso lo ve.

Reglas duras:
  - Markdown en disco es la fuente de verdad (auditable, versionable en git).
  - Todo hit sale con `chunk_sha256` + `kb_version` → cita directa en la alerta.
  - Aislamiento entre casos: namespace `caso` solo se abre con `case_id` explícito.
  - Degradación en cascada antes que error: híbrido → léxico → grep.
  - Read-only sobre la KB: el servicio jamás escribe evidencia ni conclusiones.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.chunker import load_kb
from app.graph import GraphBackend, kb_link_graph
from app.keyword import Bm25Index
from app.retrieval import DEFAULT_NAMESPACES, RetrievalEngine
from app.schemas import (
    BackendStatus,
    GraphResponse,
    KbNamespace,
    KbStatus,
    RetrievalMode,
    RetrievalQuery,
    RetrievalResponse,
)
from app.vectors import EMBEDDING_MODEL, VectorBackend

from shared.tls import verificacion_tls

KB_PATH = Path(os.getenv("KB_PATH", "/kb"))
KB_VERSION = os.getenv("KB_VERSION", "kb-patrones-v1.0")
REQUIRE_AUTH = os.getenv("REQUIRE_AUTH", "true").lower() == "true"
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-service:9000")

app = FastAPI(title="Knowledge Service — G-Brain Forense", docs_url=None, redoc_url=None)
bearer = HTTPBearer(auto_error=REQUIRE_AUTH)

_index = Bm25Index()
_vectors = VectorBackend()
_graph = GraphBackend()
_engine = RetrievalEngine(_index, _vectors, KB_VERSION)
_loaded_at = ""
_notes: list[str] = []


async def _require_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
) -> dict:
    """Zero Trust: cada request se verifica contra auth-service (Zona 1)."""
    if not REQUIRE_AUTH:
        return {"sub": "local", "role": "dev"}
    if credentials is None:
        raise HTTPException(401, "Token requerido")
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10, verify=verificacion_tls(AUTH_SERVICE_URL)) as client:
            resp = await client.post(
                f"{AUTH_SERVICE_URL}/auth/verify", json={"token": credentials.credentials}
            )
    except Exception as err:  # noqa: BLE001
        raise HTTPException(503, f"auth-service no disponible: {err}") from err
    if resp.status_code != 200 or not resp.json().get("valid"):
        raise HTTPException(401, "No autorizado")
    payload = resp.json()["payload"]
    if payload.get("zone") != "zona1":
        raise HTTPException(403, "El G-Brain solo se consulta desde Zona 1")
    return payload


def _reload_index() -> None:
    global _loaded_at, _notes
    chunks = load_kb(KB_PATH, KB_VERSION)
    _index.build(chunks)
    _loaded_at = datetime.now(timezone.utc).isoformat()
    _notes = []
    if not chunks:
        _notes.append(f"KB vacía o inexistente en {KB_PATH}")
    if not _vectors.configured:
        _notes.append("Sin backend vectorial: el retrieval opera en modo léxico")
    if not _graph.configured:
        _notes.append("Sin Neo4j: el grafo se deriva de los wikilinks de la KB")


@app.on_event("startup")
async def startup() -> None:
    _reload_index()


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "knowledge-service",
        "zone": "zona1",
        "kb_version": KB_VERSION,
        "chunks": _index.size,
    }


@app.get("/kb/status", response_model=KbStatus)
async def status(actor: dict = Depends(_require_auth)) -> KbStatus:
    """Estado honesto de cada backend. Nunca reporta 'connected' por defecto."""
    chunks = _index.all_chunks()
    per_namespace: dict[str, int] = {}
    for chunk in chunks:
        per_namespace[chunk.namespace.value] = per_namespace.get(chunk.namespace.value, 0) + 1
    return KbStatus(
        kb_version=KB_VERSION,
        kb_path=str(KB_PATH),
        documents=len({c.doc_path for c in chunks}),
        chunks=len(chunks),
        namespaces=per_namespace,
        keyword_index=BackendStatus.CONNECTED if _index.size else BackendStatus.DEGRADED,
        vector_backend=_vectors.status,
        graph_backend=_graph.status,
        embedding_model=EMBEDDING_MODEL,
        loaded_at=_loaded_at,
        notes=_notes,
    )


@app.post("/kb/query", response_model=RetrievalResponse)
async def query(request: RetrievalQuery, actor: dict = Depends(_require_auth)) -> RetrievalResponse:
    """
    Consulta híbrida. Es la puerta única por la que los agentes leen doctrina:
    ningún agente abre la KB por su cuenta ni cachea su propia copia.
    """
    return await _engine.search(request)


class SearchShortcut(BaseModel):
    """Atajo para agentes: consulta en texto plano con defaults sensatos."""

    q: str
    case_id: str | None = None
    top_k: int = 6


@app.post("/kb/search", response_model=RetrievalResponse)
async def search(request: SearchShortcut, actor: dict = Depends(_require_auth)) -> RetrievalResponse:
    return await _engine.search(
        RetrievalQuery(
            query=request.q,
            top_k=request.top_k,
            case_id=request.case_id,
            namespaces=list(DEFAULT_NAMESPACES),
            mode=RetrievalMode.HYBRID,
        )
    )


@app.get("/kb/documents")
async def documents(
    namespace: KbNamespace | None = None,
    actor: dict = Depends(_require_auth),
) -> dict:
    """Inventario de la KB — lo que el informe pericial declara como fuente."""
    seen: dict[str, dict] = {}
    for chunk in _index.all_chunks():
        if namespace and chunk.namespace != namespace:
            continue
        entry = seen.setdefault(
            chunk.doc_path,
            {
                "doc_path": chunk.doc_path,
                "title": chunk.title,
                "namespace": chunk.namespace.value,
                "tags": chunk.tags,
                "case_id": chunk.case_id,
                "chunks": 0,
            },
        )
        entry["chunks"] += 1
    return {"kb_version": KB_VERSION, "documents": sorted(seen.values(), key=lambda d: d["doc_path"])}


@app.get("/kb/chunks/{chunk_id}")
async def chunk_detail(chunk_id: str, actor: dict = Depends(_require_auth)) -> dict:
    """Texto completo de un chunk citado — para que el perito verifique la cita."""
    chunk = _index.chunk(chunk_id)
    if chunk is None:
        raise HTTPException(404, f"Chunk {chunk_id} no encontrado en {KB_VERSION}")
    return chunk.model_dump(mode="json")


@app.get("/kb/graph", response_model=GraphResponse)
async def knowledge_graph(actor: dict = Depends(_require_auth)) -> GraphResponse:
    """Grafo de la doctrina (documentos y sus citas cruzadas)."""
    return kb_link_graph(_index.all_chunks(), KB_VERSION)


@app.get("/kb/graph/case/{case_id}", response_model=GraphResponse)
async def case_graph(case_id: str, actor: dict = Depends(_require_auth)) -> GraphResponse:
    """
    Grafo del caso desde Neo4j. Si Neo4j no responde se devuelve el grafo de
    doctrina marcado como degradado — nunca un 500 con la pantalla en blanco.
    """
    result = await _graph.case_graph(case_id)
    if result is None:
        fallback = kb_link_graph(_index.all_chunks(), KB_VERSION)
        fallback.degraded = True
        fallback.degraded_reason = _graph.last_error or "Neo4j no configurado"
        return fallback
    nodes, edges = result
    return GraphResponse(nodes=nodes, edges=edges, source="neo4j", kb_version=KB_VERSION)


@app.post("/kb/reload")
async def reload_kb(actor: dict = Depends(_require_auth)) -> dict:
    """
    Recarga la KB desde disco. Cambiar doctrina en medio de un caso altera los
    resultados, así que el evento queda en el audit log y `kb_version` debe
    subirse a mano en el despliegue.
    """
    if actor.get("role") not in {"admin", "supervisor", "dev"}:
        raise HTTPException(403, "Solo admin o supervisor pueden recargar la KB")
    _reload_index()
    return {"reloaded": True, "kb_version": KB_VERSION, "chunks": _index.size, "at": _loaded_at}


@app.post("/kb/index/vectors")
async def index_vectors(
    limit: int = Query(default=0, ge=0, description="0 = todos los chunks"),
    actor: dict = Depends(_require_auth),
) -> dict:
    """Embebe la KB en Qdrant. Idempotente: el id del punto deriva del chunk_id."""
    if actor.get("role") not in {"admin", "supervisor", "dev"}:
        raise HTTPException(403, "Solo admin o supervisor pueden indexar")
    chunks = _index.all_chunks()
    if limit:
        chunks = chunks[:limit]
    indexed = await _vectors.upsert(chunks)
    return {
        "indexed": indexed,
        "total_chunks": len(chunks),
        "vector_backend": _vectors.status.value,
        "error": _vectors.last_error,
    }
