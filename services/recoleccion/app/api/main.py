"""
API REST con FastAPI — panel de control y consulta del sistema de extracción.
"""

import logging
from datetime import datetime
from pathlib import Path
from typing import Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from .database import DatabaseManager
from ..scrapers.datos_gov_scraper import DatosGovScraper, TERMINOS_BUSQUEDA
from ..scheduler.job_runner import JobRunner

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Intentar Docling primero, fallback al chunker básico
try:
    from ..vectorizer.docling_pipeline import DoclingVectorizador
    DOCLING_OK = True
    VECTORIZER_OK = True
    logger.info("DoclingVectorizador disponible")
except ImportError:
    DOCLING_OK = False
    try:
        from ..vectorizer.chunker import VectorizadorDocumentos
        VECTORIZER_OK = True
    except ImportError:
        VECTORIZER_OK = False

db = DatabaseManager()
scheduler = JobRunner(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Registrar fuentes en BD al arrancar
    from .database import get_connection
    fuentes = [
        ("datos.gov.co", "Portal de Datos Abiertos Colombia", "https://www.datos.gov.co", "socrata_api"),
        ("colombiacompra.gov.co", "SECOP I y II - Colombia Compra Eficiente", "https://colombiacompra.gov.co", "socrata_api"),
        ("contraloria.gov.co", "Contraloría General de la República", "https://www.contraloria.gov.co", "socrata_api"),
        ("registraduria.gov.co", "Registraduría Nacional del Estado Civil", "https://www.registraduria.gov.co", "socrata_api"),
        ("sgr.gov.co", "Sistema General de Regalías (SGR)", "https://www.sgr.gov.co", "socrata_api"),
        ("suifp.dnp.gov.co", "SUIFP / MapaInversiones - Inversión Pública DNP", "https://suifp.dnp.gov.co", "socrata_api"),
        ("minhacienda.gov.co", "Presupuesto General de la Nación (PGN / CUIPO)", "https://www.minhacienda.gov.co", "socrata_api"),
    ]
    with get_connection() as conn:
        for nombre, descripcion, url, tipo in fuentes:
            conn.execute(
                """INSERT OR IGNORE INTO fuentes (nombre, descripcion, url_base, tipo_acceso, activa)
                   VALUES (?, ?, ?, ?, 1)""",
                (nombre, descripcion, url, tipo),
            )
    scheduler.iniciar()
    logger.info("Scheduler iniciado — 7 fuentes registradas")
    yield
    scheduler.detener()


app = FastAPI(
    title="ExtraccionLab - Portal Forense de Datos",
    description="Sistema de extracción automatizada y vectorización de datos públicos colombianos",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Modelos ─────────────────────────────────────────────────────────────────


FUENTES_DISPONIBLES = [
    "datos.gov.co",
    "colombiacompra.gov.co",
    "contraloria.gov.co",
    "registraduria.gov.co",
    "sgr.gov.co",
    "suifp.dnp.gov.co",
    "minhacienda.gov.co",
    "todas",
]


class ExtraccionRequest(BaseModel):
    keywords: list[str] = TERMINOS_BUSQUEDA
    headless: bool = True
    fuente: str = "datos.gov.co"
    incremental: bool = True


class ProgramacionRequest(BaseModel):
    nombre: str
    cron_expresion: str  # ej: "0 6 * * *" = todos los días a las 6am
    fuente: str = "datos.gov.co"
    keywords: list[str] = TERMINOS_BUSQUEDA


class BusquedaRequest(BaseModel):
    termino: Optional[str] = None
    entidad: Optional[str] = None
    fuente: Optional[str] = None
    limit: int = 50
    offset: int = 0


# ─── Endpoints ───────────────────────────────────────────────────────────────


_FRONTEND = Path(__file__).parent.parent / "frontend" / "index.html"


@app.get("/", response_class=HTMLResponse)
async def raiz():
    return FileResponse(str(_FRONTEND))


@app.get("/api/stats")
async def estadisticas():
    return db.estadisticas()


@app.get("/api/monitor")
async def monitor_completo():
    """Estado en tiempo real: progreso por fuente, cola Docling, errores recientes."""
    from .monitor import obtener_estado_completo
    return obtener_estado_completo()


@app.get("/api/logs")
async def logs_extraccion(limit: int = Query(20, le=100)):
    return db.obtener_logs(limit)


@app.get("/api/datasets")
async def listar_datasets(
    termino: Optional[str] = None,
    entidad: Optional[str] = None,
    fuente: Optional[str] = None,
    limit: int = Query(50, le=500),
    offset: int = 0,
):
    return {
        "resultados": db.buscar_datasets(termino, entidad, fuente, limit, offset),
        "limit": limit,
        "offset": offset,
    }


@app.get("/api/fuentes-disponibles")
async def fuentes_disponibles():
    return {"fuentes": FUENTES_DISPONIBLES}


@app.post("/api/extraer")
async def iniciar_extraccion(req: ExtraccionRequest, background_tasks: BackgroundTasks):
    """Lanza una extracción en background y retorna inmediatamente."""
    job_id = f"manual_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    def _run():
        fuente = req.fuente.lower()
        try:
            if fuente in ("colombiacompra.gov.co", "secop"):
                from ..scrapers.secop_scraper import SecopScraper
                scraper = SecopScraper(db)
                stats = scraper.ejecutar_extraccion_completa(incremental=req.incremental)
            elif fuente in ("contraloria.gov.co", "contraloria", "cgr"):
                from ..scrapers.contraloria_scraper import ContraloriaScraper
                scraper = ContraloriaScraper(db)
                stats = scraper.ejecutar_extraccion_completa()
            elif fuente in ("registraduria.gov.co", "registraduria", "rnec"):
                from ..scrapers.registraduria_scraper import RegistraduriaScraper
                scraper = RegistraduriaScraper(db)
                stats = scraper.ejecutar_extraccion_completa()
            elif fuente in ("sgr.gov.co", "sgr"):
                from ..scrapers.sgr_scraper import SgrScraper
                scraper = SgrScraper(db)
                stats = scraper.ejecutar_extraccion_completa(tiers=[1], vigencia_actual=True)
            elif fuente in ("suifp.dnp.gov.co", "suifp", "mapainversiones", "dnp"):
                from ..scrapers.suifp_scraper import SuifpScraper
                scraper = SuifpScraper(db)
                stats = scraper.ejecutar_extraccion_completa(tiers=[1], vigencia_actual=True)
            elif fuente in ("minhacienda.gov.co", "cuipo", "pgn", "minhacienda"):
                from ..scrapers.cuipo_scraper import CuipoScraper
                scraper = CuipoScraper(db)
                stats = scraper.ejecutar_extraccion_completa(tiers=[1, 2], periodo_actual=True)
            elif fuente == "todas":
                stats_total = {}
                from ..scrapers.datos_gov_scraper import DatosGovScraper
                from ..scrapers.secop_scraper import SecopScraper
                from ..scrapers.contraloria_scraper import ContraloriaScraper
                from ..scrapers.registraduria_scraper import RegistraduriaScraper
                from ..scrapers.sgr_scraper import SgrScraper
                from ..scrapers.suifp_scraper import SuifpScraper
                from ..scrapers.cuipo_scraper import CuipoScraper
                for nombre_s, cls, extra in [
                    ("datos_gov", DatosGovScraper, {"headless": True}),
                    ("secop", SecopScraper, {}),
                    ("contraloria", ContraloriaScraper, {}),
                    ("registraduria", RegistraduriaScraper, {}),
                    ("sgr", SgrScraper, {}),
                    ("suifp", SuifpScraper, {}),
                    ("cuipo", CuipoScraper, {}),
                ]:
                    try:
                        s = cls(db, **extra) if nombre_s == "datos_gov" else cls(db)
                        if nombre_s == "datos_gov":
                            stats_total[nombre_s] = s.ejecutar_extraccion_completa(req.keywords)
                        elif nombre_s == "secop":
                            stats_total[nombre_s] = s.ejecutar_extraccion_completa(incremental=req.incremental)
                        elif nombre_s in ("sgr", "suifp"):
                            stats_total[nombre_s] = s.ejecutar_extraccion_completa(tiers=[1], vigencia_actual=True)
                        else:
                            stats_total[nombre_s] = s.ejecutar_extraccion_completa()
                    except Exception as e:
                        stats_total[nombre_s] = {"error": str(e)}
                stats = stats_total
            else:
                scraper = DatosGovScraper(db, headless=req.headless)
                stats = scraper.ejecutar_extraccion_completa(req.keywords)
            logger.info(f"Job {job_id} completado: {stats}")
        except Exception as e:
            logger.error(f"Job {job_id} error: {e}")

    background_tasks.add_task(_run)
    return {"job_id": job_id, "estado": "iniciado", "fuente": req.fuente, "keywords": req.keywords}


@app.post("/api/programaciones")
async def crear_programacion(req: ProgramacionRequest):
    try:
        scheduler.agregar_programacion(
            nombre=req.nombre,
            cron_expr=req.cron_expresion,
            fuente=req.fuente,
            keywords=req.keywords,
        )
        return {"mensaje": f"Programación '{req.nombre}' creada", "cron": req.cron_expresion}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/programaciones")
async def listar_programaciones():
    return scheduler.listar_programaciones()


@app.delete("/api/programaciones/{nombre}")
async def eliminar_programacion(nombre: str):
    scheduler.eliminar_programacion(nombre)
    return {"mensaje": f"Programación '{nombre}' eliminada"}


class VectorizarRequest(BaseModel):
    limite_registros: int = 500
    limite_archivos: int = 50
    fuente: Optional[str] = None


@app.post("/api/vectorizar")
async def vectorizar_pendientes(background_tasks: BackgroundTasks, req: VectorizarRequest = VectorizarRequest()):
    """
    Vectoriza documentos y registros pendientes con Docling + sentence-transformers.
    Nota: Este endpoint requiere que Docling esté instalado en el entorno de ejecución.
    En Docker (sin Docling) usar el script Windows: make -C ../.. recoleccion-vectorizar
    """
    if not VECTORIZER_OK:
        return {
            "estado": "no_disponible",
            "mensaje": "Docling/sentence-transformers no instalado en este entorno Docker.",
            "instruccion": "Ejecuta en Windows: .\\venv\\Scripts\\python vectorizar_ahora.py",
        }

    def _run():
        if DOCLING_OK:
            vec = DoclingVectorizador(db)
            stats = vec.procesar_todo(
                limite_registros=req.limite_registros,
                limite_archivos=req.limite_archivos,
            )
        else:
            vec = VectorizadorDocumentos(db)
            stats = vec.procesar_pendientes(req.limite_registros)
        logger.info(f"Vectorización completada: {stats}")

    background_tasks.add_task(_run)
    return {
        "estado": "vectorización iniciada",
        "motor": "docling" if DOCLING_OK else "chunker_basico",
        "limite_registros": req.limite_registros,
        "limite_archivos": req.limite_archivos,
    }


@app.get("/api/buscar-semantico")
async def buscar_semantico(
    q: str,
    top_k: int = Query(10, le=50),
    fuente: Optional[str] = None,
):
    """Búsqueda semántica sobre chunks vectorizados con Docling."""
    if not VECTORIZER_OK:
        return {
            "query": q,
            "resultados": [],
            "mensaje": "Vectorización no disponible. Ejecuta vectorizar_ahora.py en Windows primero.",
        }
    if DOCLING_OK:
        vec = DoclingVectorizador(db)
        resultados = vec.buscar_similares(q, top_k=top_k, fuente=fuente)
    else:
        vec = VectorizadorDocumentos(db)
        resultados = vec.buscar_similares(q, top_k=top_k)
    return {"query": q, "motor": "docling" if DOCLING_OK else "basico", "resultados": resultados}


@app.post("/api/indexar-url")
async def indexar_url_proceso(url: str, background_tasks: BackgroundTasks):
    """Descarga y vectoriza el documento de una URL de proceso SECOP con Docling."""
    if not DOCLING_OK:
        return {"estado": "no_disponible", "mensaje": "Docling no instalado en este entorno"}

    def _run():
        vec = DoclingVectorizador(db)
        n = vec.indexar_url_proceso(url, origen_id=0, metadatos={"url_manual": url})
        logger.info(f"URL indexada: {url} — {n} chunks")

    background_tasks.add_task(_run)
    return {"estado": "indexación iniciada", "url": url}


@app.get("/api/fuentes")
async def listar_fuentes():
    from .database import get_connection
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM fuentes ORDER BY nombre").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/secop/buscar-forense")
async def buscar_contratos_forense(dias: int = 90, background_tasks: BackgroundTasks = None):
    """Busca en SECOP II contratos relacionados con forensía de los últimos N días."""
    from ..scrapers.secop_scraper import SecopScraper
    scraper = SecopScraper(db)
    resultados = scraper.buscar_forense_reciente(dias=dias)
    return {"total": len(resultados), "dias": dias, "resultados": resultados[:200]}


@app.post("/api/secop/buscar-entidad")
async def buscar_contratos_entidad(entidad: str, dataset: str = "secop2_contratos"):
    """Busca contratos de una entidad específica en SECOP II."""
    from ..scrapers.secop_scraper import SecopScraper
    scraper = SecopScraper(db)
    resultados = scraper.buscar_por_entidad(entidad, dataset_clave=dataset)
    return {"total": len(resultados), "entidad": entidad, "resultados": resultados[:500]}


@app.get("/api/sgr/proyectos")
async def sgr_proyectos_entidad(entidad: str, limite: int = Query(100, le=500)):
    """Busca proyectos SGR de una entidad ejecutora."""
    from ..scrapers.sgr_scraper import SgrScraper
    scraper = SgrScraper(db)
    resultados = scraper.buscar_proyectos_entidad(entidad, limite=limite)
    return {"total": len(resultados), "entidad": entidad, "resultados": resultados}


@app.get("/api/sgr/proyectos/{bpin}")
async def sgr_proyecto_bpin(bpin: str):
    """Consulta un proyecto SGR por su código BPIN."""
    from ..scrapers.sgr_scraper import SgrScraper
    scraper = SgrScraper(db)
    resultados = scraper.buscar_proyectos_bpin(bpin)
    return {"bpin": bpin, "resultados": resultados}


@app.get("/api/suifp/proyectos")
async def suifp_proyectos_entidad(entidad: str, limite: int = Query(100, le=500)):
    """Busca proyectos de inversión pública de una entidad."""
    from ..scrapers.suifp_scraper import SuifpScraper
    scraper = SuifpScraper(db)
    resultados = scraper.buscar_proyectos_entidad(entidad, limite=limite)
    return {"total": len(resultados), "entidad": entidad, "resultados": resultados}


@app.get("/api/suifp/contratos/{bpin}")
async def suifp_contratos_proyecto(bpin: str):
    """Devuelve contratos SECOP vinculados a un proyecto BPIN."""
    from ..scrapers.suifp_scraper import SuifpScraper
    scraper = SuifpScraper(db)
    resultados = scraper.buscar_contratos_proyecto(bpin)
    return {"bpin": bpin, "total": len(resultados), "resultados": resultados}


@app.get("/api/suifp/proveedor")
async def suifp_buscar_proveedor(q: str, limite: int = Query(200, le=1000)):
    """Busca contratos de inversión pública por NIT o nombre de proveedor."""
    from ..scrapers.suifp_scraper import SuifpScraper
    scraper = SuifpScraper(db)
    resultados = scraper.buscar_por_proveedor(q, limite=limite)
    return {"total": len(resultados), "query": q, "resultados": resultados}


@app.get("/api/cuipo/entidad")
async def cuipo_ejecucion_entidad(entidad: str, limite: int = Query(200, le=1000)):
    """Consulta ejecución presupuestal PGN de una entidad."""
    from ..scrapers.cuipo_scraper import CuipoScraper
    scraper = CuipoScraper(db)
    resultados = scraper.buscar_ejecucion_entidad(entidad, limite=limite)
    return {"total": len(resultados), "entidad": entidad, "resultados": resultados}


@app.get("/api/cuipo/sector")
async def cuipo_ejecucion_sector(sector: str, limite: int = Query(500, le=2000)):
    """Consulta ejecución presupuestal PGN por sector."""
    from ..scrapers.cuipo_scraper import CuipoScraper
    scraper = CuipoScraper(db)
    resultados = scraper.buscar_ejecucion_sector(sector, limite=limite)
    return {"total": len(resultados), "sector": sector, "resultados": resultados}


@app.get("/health")
async def health():
    stats = db.estadisticas()
    return {"status": "ok", "db": stats}
