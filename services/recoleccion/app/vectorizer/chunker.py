"""
Motor de chunking y vectorización con sentence-transformers (local, sin costo API).
Convierte datasets, registros y archivos en chunks + embeddings para búsqueda IA.
"""

import json
import logging
import struct
from pathlib import Path
from typing import Optional
import numpy as np

from shared.chunking import partir_por_ventana
from shared.chunking.documentos import extraer_texto

logger = logging.getLogger(__name__)

MODELO_EMBEDDING = "paraphrase-multilingual-MiniLM-L12-v2"  # soporta español

# El troceo vive ahora en shared/chunking/texto.py. Aqui quedaba una copia con
# la misma idea pero distinto criterio que la del G-Brain, y unificarlas en una
# sola funcion habria empeorado ambas: esta trocea texto raspado sin estructura
# -campos JSON concatenados de SECOP- donde no hay parrafos que respetar, y la
# del G-Brain trocea doctrina en Markdown donde partir a mitad de una definicion
# arruina la cita. Son dos estrategias con nombre propio, no una duplicada.


def _cargar_modelo():
    try:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(MODELO_EMBEDDING)
        logger.info(f"Modelo cargado: {MODELO_EMBEDDING}")
        return model
    except ImportError:
        logger.warning("sentence-transformers no instalado; vectorización deshabilitada")
        return None


def _chunkar_texto(texto: str) -> list[str]:
    """
    Trocea en ventanas de tamano fijo con solape.

    OJO con lo que ya NO hace: la version anterior aplicaba, antes de trocear,
    un filtro que borraba todo caracter fuera de una lista blanca. Sobre datos
    colombianos de contratacion eso destruia informacion real -"Calle 100 # 15-20"
    perdia el numeral, "$5.000.000" la moneda, "PEREZ & CIA" quedaba en
    "PEREZ  CIA"-. El trozo guardado dejaba de coincidir con la fuente, asi que
    una alerta que lo citara citaria un texto que no existe, y su hash
    certificaria la version mutilada.

    Ahora solo se normalizan espacios (shared/chunking/texto.py).
    """
    return partir_por_ventana(texto)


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
            # La extraccion vive en shared/chunking/documentos.py como extra
            # opcional: el nucleo de troceo tiene que seguir importandose sin
            # pdfplumber instalado.
            texto = extraer_texto(path)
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
