"""
Pipeline de vectorización basado en Docling + sentence-transformers.

Flujo:
  1. DocumentConverter (Docling) convierte PDF/DOCX/HTML/Excel → DoclingDocument
  2. HybridChunker (Docling) divide en chunks respetando la estructura del documento
  3. sentence-transformers codifica cada chunk → vector de embeddings
  4. Chunks + vectores se guardan en chunks_vectores (SQLite)

Para registros JSON del scraper (sin archivo adjunto), el texto de los campos
clave se construye como un DoclingDocument programático y pasa por el mismo pipe.

Ejecutar desde Windows (no Docker) donde sentence-transformers y Docling están instalados.
"""

import json
import logging
import os
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Confianza TLS para las descargas de huggingface_hub (que usa httpx).
#
# Aqui habia un parche global: se reescribian httpx.Client.__init__,
# httpx.AsyncClient.__init__ y ssl._create_default_https_context para que TODO
# cliente creado despues naciera con verify=False. Al ejecutarse antes que los
# demas imports, cualquier codigo cargado a continuacion heredaba conexiones sin
# verificar -incluido el que calcula los hashes del corpus.
#
# En vez de desactivar, se AMPLIA el almacen de confianza cuando hace falta, con
# el mismo bundle que usa app/red.py. Un certificado que no encadene contra el
# sigue siendo rechazado.
#
# Nota de despliegue: en Zona 1 esto no deberia llegar a usarse nunca. Los
# modelos de embeddings van horneados en la imagen o montados desde volumen; un
# air-gap que intenta descargar de HuggingFace en tiempo de ejecucion no
# arranca, y con razon.
_ca_extra = os.getenv("RECOLECCION_CA_EXTRA", "").strip()
if _ca_extra:
    from ..red import _almacen_de_confianza

    _bundle = _almacen_de_confianza()
    os.environ.setdefault("SSL_CERT_FILE", _bundle)
    os.environ.setdefault("REQUESTS_CA_BUNDLE", _bundle)
    logger.warning("Almacen de confianza ampliado para descargas de modelos: %s", _ca_extra)

# ─── Dependencias opcionales (no disponibles en Docker) ───────────────────────
try:
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
    from docling_core.types import DoclingDocument
    from transformers import AutoTokenizer
    DOCLING_OK = True
except ImportError:
    DOCLING_OK = False
    logger.warning("docling no instalado — pipeline no disponible")

try:
    from sentence_transformers import SentenceTransformer
    ST_OK = True
except ImportError:
    ST_OK = False
    logger.warning("sentence-transformers no instalado")

EMBED_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MAX_TOKENS = 512

# Campos de texto de cada fuente que se incluyen en el chunk
CAMPOS_TEXTO = {
    # ── SECOP ─────────────────────────────────────────────────────────────────
    "secop2_procesos": [
        "nombre_del_procedimiento", "descripci_n_del_procedimiento",
        "entidad", "modalidad_de_contratacion", "estado_del_procedimiento",
        "precio_base", "nombre_del_proveedor", "tipo_de_contrato",
    ],
    "secop2_contratos": [
        "objeto_del_contrato", "nombre_entidad", "proveedor_adjudicado",
        "estado_contrato", "valor_del_contrato", "modalidad_de_contratacion",
        "departamento", "ciudad",
    ],
    "secop1_historico": [
        "objeto_a_contratar", "nombre_entidad", "modalidad_de_contratacion",
        "estado_proceso", "valor_proceso",
    ],
    # ── SGR ───────────────────────────────────────────────────────────────────
    "dnp_proyectos_sgr": [
        "nombre", "entidadejecutora", "departamento", "sector",
        "estado", "valortotal", "ejecucionfisica", "ejecucionfinanciera",
        "nomocad", "codigobpin",
    ],
    "presupuestal_regalias": [
        "nombrefondo", "nombredepartamento", "nombreentidad",
        "nombrebolsaregional", "vigencia",
        "presupuestosgrinversion", "recursosaprobadosasignadosspgr",
    ],
    "ovcf_ejecucion_gastos": [
        "nombre_entidad", "nombre_cuenta", "nom_sector",
        "nom_programatico_mga", "periodo",
        "compromisos", "obligaciones", "pagos", "bpin",
    ],
    "ovcf_ejecucion_ingresos": [
        "nombre_entidad", "nombre_cuenta", "nom_terceros",
        "periodo", "recaudo", "bpin",
    ],
    # ── SUIFP / MapaInversiones ───────────────────────────────────────────────
    "proyectos_basicos": [
        "nombreproyecto", "objetivogeneral", "entidadresponsable",
        "sector", "estadoproyecto", "tipoproyecto",
        "valortotalproyecto", "valorpagoproyecto", "bpin",
    ],
    "proyectos_contratos": [
        "nombreproyecto", "objetodelcontrato", "proveedor",
        "estadocontrato", "valorcontrato", "entidadresponsable",
        "bpin", "vigenciacontrato",
    ],
    "ejecucion_financiera": [
        "nombre_del_proyecto", "entidadresponsable", "sector",
        "fuentedefinanciaci_n", "vigencia",
        "valorpagado", "valorobligado", "valorvigente", "bpin",
    ],
    "ejecucion_divipola": [
        "nombreproyecto", "entidadresponsable", "departamento",
        "municipio", "vigencia", "valorpagado", "bpin",
    ],
    # ── CUIPO / PGN ───────────────────────────────────────────────────────────
    "ejecucion_pgn": [
        "nombre_entidad", "nombre_del_sector", "recurso_presupuestal",
        "apropiaci_n_vigente", "compromisos", "obligaciones", "pagos",
        "fuente_de_financiaci_n",
    ],
    "cuipo_ejecucion_gastos": [
        "nombre_entidad", "nombre_cuenta", "nom_sector",
        "periodo", "compromisos", "obligaciones", "pagos",
    ],
    # ── Default ───────────────────────────────────────────────────────────────
    "default": [
        "titulo", "descripcion", "objeto_del_contrato", "nombre_del_procedimiento",
        "descripci_n_del_procedimiento", "objeto_a_contratar", "entidad",
        "nombre_entidad", "proveedor_adjudicado", "nombreproyecto",
        "objetivogeneral", "nombre", "entidadejecutora",
    ],
}


def _empacar_vector(vec: list) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _desempacar_vector(data: bytes) -> list:
    n = len(data) // 4
    return list(struct.unpack(f"{n}f", data))


def _similitud_coseno(a: list, b: list) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    mag_a = sum(x * x for x in a) ** 0.5
    mag_b = sum(x * x for x in b) ** 0.5
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


class DoclingVectorizador:
    """
    Pipeline completo: Docling parse → HybridChunk → SentenceTransformer embed → SQLite.
    """

    def __init__(self, db_manager, embed_model: str = EMBED_MODEL, max_tokens: int = MAX_TOKENS):
        if not DOCLING_OK:
            raise RuntimeError("Instala docling: pip install docling")
        if not ST_OK:
            raise RuntimeError("Instala sentence-transformers: pip install sentence-transformers")

        self.db = db_manager

        # Modelo de embeddings
        logger.info(f"Cargando modelo de embeddings: {embed_model}")
        self.embed_model = SentenceTransformer(embed_model)
        self._dim = self.embed_model.get_embedding_dimension()
        logger.info(f"Dimensión de embeddings: {self._dim}")

        # Chunker con tokenizer del modelo de embeddings
        hf_tok = HuggingFaceTokenizer(
            tokenizer=AutoTokenizer.from_pretrained(embed_model),
        )
        self.chunker = HybridChunker(tokenizer=hf_tok, max_tokens=max_tokens)

        # Convertidor de documentos (CPU, sin OCR por defecto — actívalo si se necesita)
        pipeline_opts = PdfPipelineOptions()
        pipeline_opts.do_ocr = False          # más rápido; cambiar a True para PDFs escaneados
        pipeline_opts.do_table_structure = True
        self.converter = DocumentConverter(
            format_options={"pdf": PdfFormatOption(pipeline_options=pipeline_opts)}
        )
        logger.info("DoclingVectorizador listo")

    # ─── Conversión de archivos ────────────────────────────────────────────────

    def convertir_archivo(self, ruta: Path) -> Optional[object]:
        """Convierte un archivo (PDF/DOCX/HTML/etc.) a DoclingDocument."""
        try:
            result = self.converter.convert(str(ruta))
            return result.document
        except Exception as e:
            logger.error(f"Error convirtiendo {ruta}: {e}")
            return None

    def convertir_url(self, url: str) -> Optional[object]:
        """Convierte una URL remota a DoclingDocument."""
        try:
            result = self.converter.convert(url)
            return result.document
        except Exception as e:
            logger.error(f"Error convirtiendo URL {url}: {e}")
            return None

    # ─── Construcción de DoclingDocument desde registros JSON ─────────────────

    def registro_a_documento(self, registro: dict, fuente_clave: str = "default") -> object:
        """
        Construye un DoclingDocument a partir de un registro JSON del scraper.
        Usa los campos de texto relevantes para la fuente, concatenados.
        """
        from docling_core.types.doc import DoclingDocument as DD
        from docling_core.types.doc import (
            TextItem, SectionHeaderItem, DocItemLabel, GroupLabel,
            GroupItem, NodeItem, ProvenanceItem, Size, BoundingBox, CoordOrigin
        )

        campos = CAMPOS_TEXTO.get(fuente_clave, CAMPOS_TEXTO["default"])
        partes = []
        for campo in campos:
            val = registro.get(campo)
            if val and str(val).strip() and str(val).strip() not in ("-", "None", "null"):
                partes.append(f"{campo.replace('_', ' ').title()}: {str(val).strip()}")

        if not partes:
            # Fallback: incluir todos los valores de string del registro
            for k, v in registro.items():
                if k.startswith("_") or not v:
                    continue
                if isinstance(v, str) and len(v) > 3:
                    partes.append(f"{k}: {v[:300]}")

        texto_completo = "\n".join(partes)

        # Crear un DoclingDocument mínimo con el texto como cuerpo
        doc = DD(name=registro.get("id_del_proceso") or registro.get("id_contrato") or "registro")
        doc.add_text(label=DocItemLabel.PARAGRAPH, text=texto_completo)
        return doc

    # ─── Chunking + Embeddings ─────────────────────────────────────────────────

    def chunkear_y_embeder(self, doc) -> list[dict]:
        """
        Aplica HybridChunker y genera embeddings para cada chunk.
        Retorna lista de dicts {texto, vector, metadata}.
        """
        chunks_data = []
        try:
            chunk_objs = list(self.chunker.chunk(doc))
        except Exception as e:
            logger.error(f"Error chunkeando documento: {e}")
            return []

        if not chunk_objs:
            return []

        textos = [self.chunker.contextualize(ch) for ch in chunk_objs]
        try:
            vectores = self.embed_model.encode(textos, batch_size=32, show_progress_bar=False)
        except Exception as e:
            logger.error(f"Error generando embeddings: {e}")
            return []

        for i, (chunk, texto, vector) in enumerate(zip(chunk_objs, textos, vectores)):
            meta = {}
            if hasattr(chunk, "meta") and chunk.meta:
                try:
                    meta = {
                        "headings": chunk.meta.headings if hasattr(chunk.meta, "headings") else [],
                        "origin": chunk.meta.origin.filename if hasattr(chunk.meta, "origin") and chunk.meta.origin else None,
                    }
                except Exception:
                    pass
            chunks_data.append({
                "texto": texto,
                "vector": vector.tolist(),
                "metadata": meta,
                "indice": i,
                "total_chunks": len(chunk_objs),
            })

        return chunks_data

    # ─── Guardado en BD ───────────────────────────────────────────────────────

    def guardar_chunks(
        self,
        chunks_data: list[dict],
        origen_id: int,
        origen_tipo: str,
        metadatos_extra: dict = None,
    ) -> int:
        """Guarda chunks + vectores en la tabla chunks_vectores. Retorna cuántos se guardaron."""
        guardados = 0
        from ..api.database import get_connection
        with get_connection() as conn:
            for ch in chunks_data:
                meta = {**(metadatos_extra or {}), **ch.get("metadata", {})}
                conn.execute(
                    """INSERT INTO chunks_vectores
                       (origen_id, origen_tipo, contenido, embedding, metadatos, modelo_embedding)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        origen_id,
                        origen_tipo,
                        ch["texto"],
                        _empacar_vector(ch["vector"]),
                        json.dumps(meta, ensure_ascii=False),
                        EMBED_MODEL,
                    ),
                )
                guardados += 1
        return guardados

    # ─── Procesamiento de archivos adjuntos ───────────────────────────────────

    def procesar_archivos_pendientes(self, limite: int = 50) -> dict:
        """
        Procesa archivos adjuntos de la tabla archivos_adjuntos que aún no tienen chunks.
        """
        from ..api.database import get_connection
        stats = {"procesados": 0, "chunks_generados": 0, "errores": 0}
        with get_connection() as conn:
            rows = conn.execute(
                """SELECT a.id, a.ruta_local, a.tipo_mime, a.nombre_archivo,
                          a.dataset_id
                   FROM archivos_adjuntos a
                   WHERE NOT EXISTS (
                       SELECT 1 FROM chunks_vectores c
                       WHERE c.origen_id = a.id AND c.origen_tipo = 'archivo'
                   )
                   LIMIT ?""",
                (limite,)
            ).fetchall()

        for row in rows:
            ruta = Path(row["ruta_local"]) if row["ruta_local"] else None
            if not ruta or not ruta.exists():
                logger.warning(f"Archivo no encontrado: {row['ruta_local']}")
                stats["errores"] += 1
                continue
            try:
                doc = self.convertir_archivo(ruta)
                if doc is None:
                    stats["errores"] += 1
                    continue
                chunks = self.chunkear_y_embeder(doc)
                saved = self.guardar_chunks(
                    chunks,
                    origen_id=row["id"],
                    origen_tipo="archivo",
                    metadatos_extra={"nombre_archivo": row["nombre_archivo"], "dataset_id": row["dataset_id"]},
                )
                stats["chunks_generados"] += saved
                stats["procesados"] += 1
            except Exception as e:
                logger.error(f"Error procesando archivo {row['id']}: {e}")
                stats["errores"] += 1

        return stats

    # ─── Procesamiento de registros scrapeados ────────────────────────────────

    def procesar_registros_pendientes(self, limite: int = 500, fuente: str = None) -> dict:
        """
        Vectoriza registros de registros_detalle que aún no tienen chunks.
        Convierte los campos de texto a DoclingDocument y aplica HybridChunker.
        """
        from ..api.database import get_connection
        stats = {"procesados": 0, "chunks_generados": 0, "errores": 0}

        where_fuente = "AND r.fuente = ?" if fuente else ""
        params = [limite]
        if fuente:
            params = [fuente, limite]

        with get_connection() as conn:
            query = f"""
                SELECT r.id, r.datos, r.fuente, r.dataset_id
                FROM registros_detalle r
                WHERE NOT EXISTS (
                    SELECT 1 FROM chunks_vectores c
                    WHERE c.origen_id = r.id AND c.origen_tipo = 'registro'
                )
                {where_fuente}
                LIMIT ?
            """
            if fuente:
                rows = conn.execute(query, (fuente, limite)).fetchall()
            else:
                rows = conn.execute(query, (limite,)).fetchall()

        for row in rows:
            try:
                datos = json.loads(row["datos"]) if isinstance(row["datos"], str) else {}
                fuente_clave = datos.get("__fuente", "default")
                doc = self.registro_a_documento(datos, fuente_clave)
                chunks = self.chunkear_y_embeder(doc)
                if not chunks:
                    continue
                saved = self.guardar_chunks(
                    chunks,
                    origen_id=row["id"],
                    origen_tipo="registro",
                    metadatos_extra={
                        "fuente": row["fuente"],
                        "dataset_id": row["dataset_id"],
                    },
                )
                stats["chunks_generados"] += saved
                stats["procesados"] += 1
            except Exception as e:
                logger.error(f"Error vectorizando registro {row['id']}: {e}")
                stats["errores"] += 1

        return stats

    # ─── Procesamiento de datasets (catálogo) ────────────────────────────────

    def procesar_datasets_pendientes(self, limite: int = 500, fuente: str = None) -> dict:
        """
        Vectoriza filas de la tabla datasets que aún no tienen chunks.
        Útil cuando los scrapers guardan en datasets (catálogo) en lugar de registros_detalle.
        """
        from ..api.database import get_connection
        stats = {"procesados": 0, "chunks_generados": 0, "errores": 0}

        where_extra = "AND fuente = ?" if fuente else ""
        params_q = ([fuente, limite] if fuente else [limite])

        with get_connection() as conn:
            rows = conn.execute(
                f"""SELECT d.id, d.titulo, d.descripcion, d.entidad, d.fuente,
                           d.clasificacion, d.url_dataset
                    FROM datasets d
                    WHERE NOT EXISTS (
                        SELECT 1 FROM chunks_vectores c
                        WHERE c.origen_id = d.id AND c.origen_tipo = 'dataset'
                    )
                    {where_extra}
                    LIMIT ?""",
                params_q,
            ).fetchall()

        for row in rows:
            try:
                partes = []
                if row["titulo"]:
                    partes.append(f"Título: {row['titulo']}")
                if row["descripcion"]:
                    partes.append(f"Descripción: {row['descripcion']}")
                if row["entidad"]:
                    partes.append(f"Entidad: {row['entidad']}")
                if not partes:
                    continue

                from docling_core.types.doc import DoclingDocument as DD, DocItemLabel
                doc = DD(name=str(row["id"]))
                doc.add_text(label=DocItemLabel.PARAGRAPH, text="\n".join(partes))

                chunks = self.chunkear_y_embeder(doc)
                if not chunks:
                    continue
                saved = self.guardar_chunks(
                    chunks,
                    origen_id=row["id"],
                    origen_tipo="dataset",
                    metadatos_extra={
                        "fuente": row["fuente"],
                        "titulo": row["titulo"],
                        "entidad": row["entidad"],
                        "url_dataset": row["url_dataset"],
                    },
                )
                stats["chunks_generados"] += saved
                stats["procesados"] += 1
            except Exception as e:
                logger.error(f"Error vectorizando dataset {row['id']}: {e}")
                stats["errores"] += 1

        return stats

    # ─── Procesamiento completo ───────────────────────────────────────────────

    def procesar_todo(self, limite_registros: int = 1000, limite_archivos: int = 50) -> dict:
        """Vectoriza archivos + registros pendientes + datasets del catálogo."""
        logger.info("Iniciando vectorización completa con Docling")
        r0 = self.procesar_datasets_pendientes(limite_registros)
        r1 = self.procesar_archivos_pendientes(limite_archivos)
        r2 = self.procesar_registros_pendientes(limite_registros)
        totales = {
            "datasets_procesados": r0["procesados"],
            "archivos_procesados": r1["procesados"],
            "registros_procesados": r2["procesados"],
            "chunks_generados": r0["chunks_generados"] + r1["chunks_generados"] + r2["chunks_generados"],
            "errores": r0["errores"] + r1["errores"] + r2["errores"],
            "fin": datetime.now(timezone.utc).isoformat(),
        }
        logger.info(f"Vectorización completa: {totales}")
        return totales

    # ─── Búsqueda semántica ───────────────────────────────────────────────────

    def buscar_similares(self, query: str, top_k: int = 10, fuente: str = None) -> list[dict]:
        """Búsqueda semántica por similitud coseno sobre los embeddings guardados."""
        query_vec = self.embed_model.encode([query], show_progress_bar=False)[0].tolist()

        from ..api.database import get_connection
        with get_connection() as conn:
            where = "WHERE modelo_embedding = ?"
            params = [EMBED_MODEL]
            if fuente:
                where += " AND json_extract(metadatos, '$.fuente') = ?"
                params.append(fuente)
            rows = conn.execute(
                f"SELECT id, origen_id, origen_tipo, contenido, embedding, metadatos FROM chunks_vectores {where}",
                params,
            ).fetchall()

        resultados = []
        for row in rows:
            try:
                vec = _desempacar_vector(row["embedding"])
                score = _similitud_coseno(query_vec, vec)
                resultados.append({
                    "score": round(score, 4),
                    "contenido": row["contenido"],
                    "origen_id": row["origen_id"],
                    "origen_tipo": row["origen_tipo"],
                    "metadatos": json.loads(row["metadatos"]) if row["metadatos"] else {},
                })
            except Exception:
                continue

        resultados.sort(key=lambda x: x["score"], reverse=True)
        return resultados[:top_k]

    # ─── Indexar documento desde URL (contratos con urlproceso) ───────────────

    def indexar_url_proceso(self, url: str, origen_id: int, metadatos: dict = None) -> int:
        """
        Descarga y vectoriza el documento de un proceso SECOP desde su URL.
        Retorna cuántos chunks se generaron.
        """
        doc = self.convertir_url(url)
        if doc is None:
            return 0
        chunks = self.chunkear_y_embeder(doc)
        return self.guardar_chunks(
            chunks,
            origen_id=origen_id,
            origen_tipo="url_proceso",
            metadatos_extra={**(metadatos or {}), "url": url},
        )
