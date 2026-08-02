"""
Retrieval híbrido con fusión por rango recíproco (RRF) y degradación en cascada.

    híbrido (BM25 + Qdrant) → léxico (BM25) → grep literal

Cada escalón se anota en la respuesta (`mode_effective`, `degraded_reason`) para
que el perito sepa con qué calidad de búsqueda se produjo un hallazgo. Un
peritaje no puede depender de que un servicio estuviera arriba en silencio.

RRF en vez de mezclar scores crudos: BM25 y coseno no son comparables, pero sus
rangos sí. Fórmula estándar: score(d) = Σ 1 / (k + rank_i(d)), con k=60.
"""
from __future__ import annotations

import time

from app.keyword import Bm25Index, build_excerpt, grep_fallback
from app.schemas import (
    BackendStatus,
    KbChunk,
    KbNamespace,
    RetrievalHit,
    RetrievalMode,
    RetrievalQuery,
    RetrievalResponse,
)
from app.vectors import VectorBackend

RRF_K = 60
CANDIDATE_MULTIPLIER = 3       # se piden más candidatos por rama antes de fusionar

# Namespaces transversales: lo que un agente puede ver sin declarar caso.
DEFAULT_NAMESPACES = [
    KbNamespace.PATRONES,
    KbNamespace.LEGAL,
    KbNamespace.JERGA,
    KbNamespace.METODOLOGIA,
]


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]],
    k: int = RRF_K,
) -> list[tuple[str, float]]:
    """Fusiona listas rankeadas. Un doc en top-3 de ambas gana a un top-1 de una."""
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, doc_id in enumerate(ranked, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


class RetrievalEngine:
    """Orquesta las dos ramas de búsqueda sobre la misma memoria compartida."""

    def __init__(self, index: Bm25Index, vectors: VectorBackend, kb_version: str) -> None:
        self.index = index
        self.vectors = vectors
        self.kb_version = kb_version

    def _allowed_ids(self, query: RetrievalQuery) -> set[str]:
        """
        Aislamiento entre casos: el conocimiento de un caso solo es visible si el
        llamador declara ese `case_id`. Sin esto, el G-Brain filtraría evidencia
        de un expediente a otro — inaceptable.
        """
        namespaces = query.namespaces or DEFAULT_NAMESPACES
        wanted = set(namespaces)
        allowed: set[str] = set()
        for chunk in self.index.all_chunks():
            if chunk.namespace == KbNamespace.CASO:
                if query.case_id and chunk.case_id == query.case_id:
                    allowed.add(chunk.id)
                continue
            if chunk.namespace in wanted:
                allowed.add(chunk.id)
        return allowed

    def _to_hits(
        self,
        ranked: list[tuple[str, float]],
        query: RetrievalQuery,
        mode: RetrievalMode,
        keyword_ranks: dict[str, int],
        semantic_ranks: dict[str, int],
    ) -> list[RetrievalHit]:
        hits: list[RetrievalHit] = []
        for chunk_id, score in ranked:
            chunk: KbChunk | None = self.index.chunk(chunk_id)
            if chunk is None or score < query.min_score:
                continue
            hits.append(
                RetrievalHit(
                    chunk_id=chunk.id,
                    doc_path=chunk.doc_path,
                    namespace=chunk.namespace,
                    title=chunk.title,
                    heading_path=chunk.heading_path,
                    excerpt=build_excerpt(chunk, query.query),
                    score=round(score, 6),
                    rank_keyword=keyword_ranks.get(chunk_id),
                    rank_semantic=semantic_ranks.get(chunk_id),
                    chunk_sha256=chunk.sha256,
                    kb_version=chunk.kb_version,
                    retrieved_by=mode,
                )
            )
            if len(hits) >= query.top_k:
                break
        return hits

    async def search(self, query: RetrievalQuery) -> RetrievalResponse:
        started = time.perf_counter()
        allowed = self._allowed_ids(query)
        candidates = query.top_k * CANDIDATE_MULTIPLIER

        keyword_ranked: list[tuple[str, float]] = []
        semantic_ranked: list[tuple[str, float]] = []
        degraded = False
        reason: str | None = None
        effective = query.mode

        want_keyword = query.mode in (RetrievalMode.HYBRID, RetrievalMode.KEYWORD)
        want_semantic = query.mode in (RetrievalMode.HYBRID, RetrievalMode.SEMANTIC)

        if want_keyword:
            keyword_ranked = self.index.search(query.query, candidates, allowed)

        if want_semantic:
            namespaces = [ns.value for ns in (query.namespaces or DEFAULT_NAMESPACES)]
            if query.case_id:
                namespaces.append(KbNamespace.CASO.value)
            raw = await self.vectors.search(query.query, candidates, namespaces, query.case_id)
            if raw is None:
                degraded = True
                reason = (
                    self.vectors.last_error
                    if self.vectors.status == BackendStatus.ERROR
                    else "backend vectorial no configurado"
                )
                # Si el usuario pidió semántica pura y no la hay, se baja a léxico
                # antes que devolver vacío: el perito prefiere resultados tibios
                # a una pantalla en blanco sin explicación.
                if query.mode == RetrievalMode.SEMANTIC:
                    keyword_ranked = self.index.search(query.query, candidates, allowed)
                    effective = RetrievalMode.KEYWORD
                else:
                    effective = RetrievalMode.KEYWORD
            else:
                semantic_ranked = [(cid, s) for cid, s in raw if cid in allowed]

        keyword_ranks = {cid: i for i, (cid, _) in enumerate(keyword_ranked, start=1)}
        semantic_ranks = {cid: i for i, (cid, _) in enumerate(semantic_ranked, start=1)}

        if keyword_ranked and semantic_ranked:
            fused = reciprocal_rank_fusion(
                [[cid for cid, _ in keyword_ranked], [cid for cid, _ in semantic_ranked]]
            )
            effective = RetrievalMode.HYBRID
        elif semantic_ranked:
            fused = semantic_ranked
            effective = RetrievalMode.SEMANTIC
        elif keyword_ranked:
            fused = keyword_ranked
            if effective == RetrievalMode.HYBRID:
                effective = RetrievalMode.KEYWORD
        else:
            # Último escalón: literal sobre el markdown. Cero downtime.
            fused = grep_fallback(self.index.all_chunks(), query.query, candidates, allowed)
            effective = RetrievalMode.FALLBACK_GREP
            degraded = True
            reason = reason or "sin resultados en índice léxico ni vectorial"

        hits = self._to_hits(fused, query, effective, keyword_ranks, semantic_ranks)
        took_ms = int((time.perf_counter() - started) * 1000)

        return RetrievalResponse(
            query=query.query,
            mode_requested=query.mode,
            mode_effective=effective,
            degraded=degraded,
            degraded_reason=reason,
            kb_version=self.kb_version,
            hits=hits,
            took_ms=took_ms,
        )
