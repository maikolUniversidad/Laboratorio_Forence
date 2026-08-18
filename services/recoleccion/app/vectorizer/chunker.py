"""
Motor de chunking y vectorización con sentence-transformers (local, sin costo API).
Convierte datasets, registros y archivos en chunks + embeddings para búsqueda IA.
"""

import json
import logging
import struct
import re
from pathlib import Path
from typing import Optional
import numpy as np

logger = logging.getLogger(__name__)

MODELO_EMBEDDING = "paraphrase-multilingual-MiniLM-L12-v2"  # soporta español
CHUNK_SIZE = 512       # caracteres por chunk
CHUNK_OVERLAP = 64     # solapamiento entre chunks


def _cargar_modelo():
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(MODELO_EMBEDDING)
        logger.info(f"Modelo cargado: {MODELO_EMBEDDING}")
        return model
    except ImportError:
        logger.warning("sentence-transformers no instalado; vectorización deshabilitada")
        return None


def _limpiar_texto(texto: str) -> str:
    texto = re.sub(r"\s+", " ", texto or "").strip()
    texto = re.sub(r"[^\w\s.,;:()\"'/%-]", "", texto)
    return texto


def _chunkar_texto(texto: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Divide texto en chunks con solapamiento."""
    texto = _limpiar_texto(texto)
    if len(texto) <= size:
        return [texto] if texto else []
    chunks = []
    start = 0
    while start < len(texto):
        end = min(start + size, len(texto))
        chunk = texto[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(texto):
            break
        start += size - overlap
    return chunks


def _embedding_a_bytes(embedding: np.ndarray) -> bytes:
    return struct.pack(f"{len(embedding)}f", *embedding.tolist())


def _bytes_a_embedding(data: bytes) -> np.ndarray:
    n = len(data) // 4
    return np.array(struct.unpack(f"{n}f", data))


def _similitud_coseno(a: np.ndarray, b: np.ndarray) -> float:
    norm_a = np.linalg.norm(a)
    norm_b = np.linalg.norm(b)
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))


class VectorizadorDocumentos:
    def __init__(self, db_manager):
        self.db = db_manager
        self._model = None

    @property
    def model(self):
        if self._model is None:
            self._model = _cargar_modelo()
        return self._model

    def _vectorizar_chunk(self, texto: str) -> Optional[bytes]:
        if not self.model:
            return None
        try:
            embedding = self.model.encode(texto, normalize_embeddings=True)
            return _embedding_a_bytes(embedding)
        except Exception as e:
            logger.error(f"Error vectorizando chunk: {e}")
            return None

    def procesar_dataset(self, dataset: dict) -> int:
        """Genera chunks + embeddings de un dataset."""
        texto_base = f"{dataset.get('titulo', '')} {dataset.get('descripcion', '')} "
        if dataset.get("columnas"):
            try:
                cols = json.loads(dataset["columnas"])
                texto_base += " ".join(cols)
            except Exception:
                pass

        chunks = _chunkar_texto(texto_base)
        count = 0
        for chunk in chunks:
            embedding = self._vectorizar_chunk(chunk)
            if embedding:
                self.db.guardar_chunk_vector(
                    origen_tipo="dataset",
                    origen_id=dataset["id"],
                    contenido=chunk,
                    embedding=embedding,
                    modelo=MODELO_EMBEDDING,
                    metadatos={
                        "titulo": dataset.get("titulo"),
                        "entidad": dataset.get("entidad"),
                        "fuente": dataset.get("fuente"),
                        "url": dataset.get("url_dataset"),
                    },
                )
                count += 1
        return count

    def procesar_registro(self, registro: dict) -> int:
        """Genera chunks + embeddings de un registro detalle."""
        try:
            datos = json.loads(registro.get("datos", "{}"))
        except Exception:
            datos = {}

        texto = " ".join(str(v) for v in datos.values() if v)
        chunks = _chunkar_texto(texto)
        count = 0
        for chunk in chunks:
            embedding = self._vectorizar_chunk(chunk)
            if embedding:
                self.db.guardar_chunk_vector(
                    origen_tipo="registro",
                    origen_id=registro["id"],
                    contenido=chunk,
                    embedding=embedding,
                    modelo=MODELO_EMBEDDING,
                    metadatos={
                        "dataset_id": registro.get("dataset_id"),
                        "fuente": registro.get("fuente"),
                    },
                )
                count += 1
        return count

    def procesar_archivo(self, ruta: str, origen_id: int) -> int:
        """Extrae texto de PDF/DOCX/XLSX y lo vectoriza."""
        path = Path(ruta)
        texto = ""
        try:
            if path.suffix.lower() == ".pdf":
                texto = self._extraer_pdf(path)
            elif path.suffix.lower() in (".docx", ".doc"):
                texto = self._extraer_docx(path)
            elif path.suffix.lower() in (".xlsx", ".xls"):
                texto = self._extraer_excel(path)
            elif path.suffix.lower() == ".txt":
                texto = path.read_text(encoding="utf-8", errors="ignore")
        except Exception as e:
            logger.error(f"Error extrayendo texto de {ruta}: {e}")

        chunks = _chunkar_texto(texto)
        count = 0
        for chunk in chunks:
            embedding = self._vectorizar_chunk(chunk)
            if embedding:
                self.db.guardar_chunk_vector(
                    origen_tipo="archivo",
                    origen_id=origen_id,
                    contenido=chunk,
                    embedding=embedding,
                    modelo=MODELO_EMBEDDING,
                    metadatos={"ruta": ruta, "tipo": path.suffix},
                )
                count += 1
        return count

    def _extraer_pdf(self, path: Path) -> str:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return " ".join(
                p.extract_text() or "" for p in pdf.pages
            )

    def _extraer_docx(self, path: Path) -> str:
        from docx import Document
        doc = Document(str(path))
        return " ".join(p.text for p in doc.paragraphs)

    def _extraer_excel(self, path: Path) -> str:
        import openpyxl
        wb = openpyxl.load_workbook(str(path), data_only=True)
        texts = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                texts.append(" ".join(str(c) for c in row if c is not None))
        return " ".join(texts)

    def procesar_pendientes(self, limite: int = 100) -> dict:
        """Procesa todos los ítems aún no vectorizados."""
        pendientes = self.db.obtener_no_vectorizados(limite)
        procesados = 0
        for item in pendientes:
            try:
                if item["tipo"] == "dataset":
                    n = self.procesar_dataset(item)
                else:
                    n = self.procesar_registro(item)
                if n > 0:
                    self.db.marcar_vectorizado(
                        "datasets" if item["tipo"] == "dataset" else "registros_detalle",
                        item["id"]
                    )
                    procesados += 1
            except Exception as e:
                logger.error(f"Error vectorizando {item.get('id')}: {e}")
        return {"procesados": procesados, "pendientes_restantes": len(pendientes) - procesados}

    def buscar_similares(self, query: str, top_k: int = 10) -> list[dict]:
        """Búsqueda semántica por similitud coseno en todos los chunks."""
        if not self.model:
            return []
        query_emb = self.model.encode(query, normalize_embeddings=True)

        from .database import get_connection
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, origen_tipo, origen_id, contenido, embedding, metadatos FROM chunks_vectores"
            ).fetchall()

        resultados = []
        for row in rows:
            if not row["embedding"]:
                continue
            emb = _bytes_a_embedding(row["embedding"])
            score = _similitud_coseno(query_emb, emb)
            resultados.append({
                "score": round(score, 4),
                "contenido": row["contenido"],
                "origen_tipo": row["origen_tipo"],
                "origen_id": row["origen_id"],
                "metadatos": json.loads(row["metadatos"] or "{}"),
            })

        resultados.sort(key=lambda x: x["score"], reverse=True)
        return resultados[:top_k]
