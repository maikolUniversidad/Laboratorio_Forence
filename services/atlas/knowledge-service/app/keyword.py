"""
Índice léxico BM25 en memoria — sin dependencias externas, a propósito.

En air-gap el índice léxico es el suelo firme: no necesita GPU, ni red, ni que
Qdrant esté vivo. Es la mitad "keyword" del retrieval híbrido y también el
plan B cuando el backend vectorial cae.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict

from app.schemas import KbChunk

K1 = 1.5
B = 0.75

TOKEN_RE = re.compile(r"[a-záéíóúñü0-9]+", re.IGNORECASE)

# Vacías del español + ruido documental. Se quitan del índice, no de la cita.
STOPWORDS = {
    "a", "al", "ante", "con", "contra", "de", "del", "desde", "en", "entre", "hacia",
    "hasta", "para", "por", "según", "sin", "sobre", "tras", "el", "la", "los", "las",
    "un", "una", "unos", "unas", "y", "o", "u", "e", "ni", "que", "se", "su", "sus",
    "lo", "le", "les", "es", "son", "ser", "fue", "han", "ha", "hay", "no", "si",
    "como", "más", "pero", "este", "esta", "estos", "estas", "ese", "esa", "esos",
    "esas", "cuando", "donde", "cual", "cuales", "qué", "cuál", "cuándo", "dónde",
}


def normalize(text: str) -> str:
    """Minúsculas + sin tildes: 'Peñalosa' y 'penalosa' deben indexar igual."""
    lowered = text.lower()
    decomposed = unicodedata.normalize("NFD", lowered)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(normalize(text)) if t not in STOPWORDS and len(t) > 1]


class Bm25Index:
    """BM25 Okapi clásico. Reconstruible en caliente cuando la KB se recarga."""

    def __init__(self) -> None:
        self._postings: dict[str, dict[str, int]] = defaultdict(dict)
        self._lengths: dict[str, int] = {}
        self._chunks: dict[str, KbChunk] = {}
        self._avg_len: float = 0.0

    @property
    def size(self) -> int:
        return len(self._chunks)

    def build(self, chunks: list[KbChunk]) -> None:
        self._postings = defaultdict(dict)
        self._lengths = {}
        self._chunks = {}
        for chunk in chunks:
            # El título y los encabezados pesan: repetirlos los sube de rango
            # sin necesidad de un campo aparte ni de boosting artificial.
            surface = " ".join([chunk.title, *chunk.heading_path, *chunk.tags])
            tokens = tokenize(f"{surface} {surface} {chunk.text}")
            if not tokens:
                continue
            self._chunks[chunk.id] = chunk
            self._lengths[chunk.id] = len(tokens)
            for term, count in Counter(tokens).items():
                self._postings[term][chunk.id] = count
        self._avg_len = (sum(self._lengths.values()) / len(self._lengths)) if self._lengths else 0.0

    def chunk(self, chunk_id: str) -> KbChunk | None:
        return self._chunks.get(chunk_id)

    def all_chunks(self) -> list[KbChunk]:
        return list(self._chunks.values())

    def search(
        self,
        query: str,
        top_k: int,
        allowed_ids: set[str] | None = None,
    ) -> list[tuple[str, float]]:
        terms = tokenize(query)
        if not terms or not self._chunks:
            return []
        total_docs = len(self._chunks)
        scores: dict[str, float] = defaultdict(float)

        for term in terms:
            postings = self._postings.get(term)
            if not postings:
                continue
            doc_freq = len(postings)
            idf = math.log(1 + (total_docs - doc_freq + 0.5) / (doc_freq + 0.5))
            for chunk_id, freq in postings.items():
                if allowed_ids is not None and chunk_id not in allowed_ids:
                    continue
                length = self._lengths[chunk_id]
                norm = 1 - B + B * (length / self._avg_len if self._avg_len else 1)
                scores[chunk_id] += idf * (freq * (K1 + 1)) / (freq + K1 * norm)

        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        return ranked[:top_k]


def grep_fallback(
    chunks: list[KbChunk],
    query: str,
    top_k: int,
    allowed_ids: set[str] | None = None,
) -> list[tuple[str, float]]:
    """
    Degradación final: coincidencia literal de términos sobre el markdown.
    Tosco pero honesto — cero downtime aunque se caiga todo lo demás.
    """
    terms = tokenize(query)
    if not terms:
        return []
    scored: list[tuple[str, float]] = []
    for chunk in chunks:
        if allowed_ids is not None and chunk.id not in allowed_ids:
            continue
        haystack = normalize(f"{chunk.title} {' '.join(chunk.heading_path)} {chunk.text}")
        hits = sum(haystack.count(term) for term in terms)
        if hits:
            distinct = sum(1 for term in terms if term in haystack)
            scored.append((chunk.id, hits + distinct * 2.0))
    scored.sort(key=lambda kv: kv[1], reverse=True)
    return scored[:top_k]


def build_excerpt(chunk: KbChunk, query: str, width: int = 320) -> str:
    """Extracto centrado en el primer término de la consulta que aparezca."""
    terms = tokenize(query)
    haystack = normalize(chunk.text)
    position = -1
    for term in terms:
        position = haystack.find(term)
        if position != -1:
            break
    if position == -1:
        return chunk.text[:width].strip()
    start = max(0, position - width // 3)
    end = min(len(chunk.text), start + width)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(chunk.text) else ""
    return f"{prefix}{chunk.text[start:end].strip()}{suffix}"
