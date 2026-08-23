"""
Backend vectorial: embeddings locales (Ollama/vLLM) + Qdrant.

Regla de la casa: el estado se reporta como es — connected / not_configured /
error. Nada de fingir que hay semántica cuando el modelo no respondió; si esto
falla, `retrieval.py` degrada a léxico y lo dice en la respuesta.
"""
from __future__ import annotations

import os

import httpx

from app.schemas import BackendStatus, KbChunk
from shared.tls import verificacion_tls

QDRANT_URL = os.getenv("QDRANT_URL", "")
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "gbrain_forense")
EMBEDDING_URL = os.getenv("EMBEDDING_URL", "")           # p.ej. http://ollama:11434
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text-v1")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "768"))
# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.
TIMEOUT = float(os.getenv("VECTOR_TIMEOUT_SECONDS", "20"))


class VectorBackend:
    """Cliente delgado sobre Qdrant. No lanza al llamador: devuelve estado."""

    def __init__(self) -> None:
        self.status: BackendStatus = (
            BackendStatus.NOT_CONFIGURED
            if not (QDRANT_URL and EMBEDDING_URL)
            else BackendStatus.CONNECTED
        )
        self.last_error: str | None = None

    @property
    def configured(self) -> bool:
        return bool(QDRANT_URL and EMBEDDING_URL)

    def _mark_error(self, err: Exception) -> None:
        self.status = BackendStatus.ERROR
        self.last_error = f"{type(err).__name__}: {err}"

    # --- Embeddings ----------------------------------------------------------

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Embeddings vía API local estilo Ollama. None = no disponible."""
        if not self.configured or not texts:
            return None
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, verify=verificacion_tls(EMBEDDING_URL)) as client:
                vectors: list[list[float]] = []
                for text in texts:
                    resp = await client.post(
                        f"{EMBEDDING_URL}/api/embeddings",
                        json={"model": EMBEDDING_MODEL, "prompt": text},
                    )
                    resp.raise_for_status()
                    embedding = resp.json().get("embedding")
                    if not embedding:
                        raise ValueError("respuesta de embeddings sin campo 'embedding'")
                    vectors.append(embedding)
            self.status = BackendStatus.CONNECTED
            self.last_error = None
            return vectors
        except Exception as err:  # noqa: BLE001 — degradación deliberada
            self._mark_error(err)
            return None

    # --- Qdrant --------------------------------------------------------------

    async def ensure_collection(self) -> bool:
        if not self.configured:
            return False
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, verify=verificacion_tls(QDRANT_URL)) as client:
                headers = {"api-key": QDRANT_API_KEY} if QDRANT_API_KEY else {}
                existing = await client.get(
                    f"{QDRANT_URL}/collections/{QDRANT_COLLECTION}", headers=headers
                )
                if existing.status_code == 200:
                    return True
                created = await client.put(
                    f"{QDRANT_URL}/collections/{QDRANT_COLLECTION}",
                    headers=headers,
                    json={"vectors": {"size": EMBEDDING_DIM, "distance": "Cosine"}},
                )
                created.raise_for_status()
            return True
        except Exception as err:  # noqa: BLE001
            self._mark_error(err)
            return False

    async def upsert(self, chunks: list[KbChunk]) -> int:
        """Indexa chunks. Devuelve cuántos entraron (0 si el backend no está)."""
        if not chunks or not await self.ensure_collection():
            return 0
        vectors = await self.embed([c.text for c in chunks])
        if vectors is None:
            return 0
        points = [
            {
                "id": int(chunk.id[:12], 16),   # id numérico estable derivado del chunk_id
                "vector": vector,
                "payload": {
                    "chunk_id": chunk.id,
                    "doc_path": chunk.doc_path,
                    "namespace": chunk.namespace.value,
                    "case_id": chunk.case_id,
                    "kb_version": chunk.kb_version,
                },
            }
            for chunk, vector in zip(chunks, vectors, strict=False)
        ]
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT * 3, verify=verificacion_tls(QDRANT_URL)) as client:
                headers = {"api-key": QDRANT_API_KEY} if QDRANT_API_KEY else {}
                resp = await client.put(
                    f"{QDRANT_URL}/collections/{QDRANT_COLLECTION}/points?wait=true",
                    headers=headers,
                    json={"points": points},
                )
                resp.raise_for_status()
            return len(points)
        except Exception as err:  # noqa: BLE001
            self._mark_error(err)
            return 0

    async def search(
        self,
        query: str,
        top_k: int,
        namespaces: list[str] | None = None,
        case_id: str | None = None,
    ) -> list[tuple[str, float]] | None:
        """Devuelve [(chunk_id, score)] o None si el backend no pudo responder."""
        vectors = await self.embed([query])
        if not vectors:
            return None

        must: list[dict] = []
        if namespaces:
            must.append({"key": "namespace", "match": {"any": namespaces}})
        if case_id:
            must.append({"key": "case_id", "match": {"value": case_id}})

        body: dict = {"vector": vectors[0], "limit": top_k, "with_payload": True}
        if must:
            body["filter"] = {"must": must}

        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, verify=verificacion_tls(QDRANT_URL)) as client:
                headers = {"api-key": QDRANT_API_KEY} if QDRANT_API_KEY else {}
                resp = await client.post(
                    f"{QDRANT_URL}/collections/{QDRANT_COLLECTION}/points/search",
                    headers=headers,
                    json=body,
                )
                resp.raise_for_status()
                results = resp.json().get("result", [])
            self.status = BackendStatus.CONNECTED
            self.last_error = None
            return [
                (item["payload"]["chunk_id"], float(item["score"]))
                for item in results
                if item.get("payload", {}).get("chunk_id")
            ]
        except Exception as err:  # noqa: BLE001
            self._mark_error(err)
            return None
