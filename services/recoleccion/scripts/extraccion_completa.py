"""
Extracción completa y ordenada de todas las fuentes de datos públicos colombianos.

Ejecutar: venv/Scripts/python extraccion_completa.py [--fase N] [--fuente NOMBRE]

Fases:
  1  datos.gov.co      — Catálogo general (~2000 datasets, incremental)
  2  SECOP I/II        — Contratos (~8.7M, incremental por fecha)
  3  SUIFP             — Inversión pública BPIN (~3M, diario)
  4  SGR               — Regalías (~600K, semanal)
  5  CUIPO/PGN         — Presupuesto nacional (~800K, mensual)
  6  Contraloría       — Hallazgos y sanciones (~200K, trimestral)
  7  Registraduría     — Electoral (~500K, quincenal)

Histórico en: data/historico_extraccion.json
"""

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ─── Logging ────────────────────────────────────────────────────────────────────
LOG_DIR = Path("data/logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)
log_file = LOG_DIR / f"extraccion_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(log_file, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("extraccion_completa")

# ─── Histórico ───────────────────────────────────────────────────────────────────
HISTORICO_PATH = Path("data/historico_extraccion.json")


def cargar_historico() -> dict:
    if HISTORICO_PATH.exists():
        return json.loads(HISTORICO_PATH.read_text(encoding="utf-8"))
    return {"sesiones": [], "totales_acumulados": {}, "ultima_actualizacion": None}


def guardar_historico(hist: dict):
    HISTORICO_PATH.write_text(
        json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def registrar_sesion(hist: dict, sesion: dict):
    hist["sesiones"].append(sesion)
    # Acumular totales
    for fuente, stats in sesion.get("por_fuente", {}).items():
        if fuente not in hist["totales_acumulados"]:
            hist["totales_acumulados"][fuente] = {"nuevos": 0, "duplicados": 0, "errores": 0, "sesiones": 0}
        t = hist["totales_acumulados"][fuente]
        t["nuevos"] += stats.get("nuevos", 0)
        t["duplicados"] += stats.get("duplicados", 0)
        t["errores"] += stats.get("errores", 0)
        t["sesiones"] += 1
        t["ultima_ejecucion"] = sesion["inicio"]
    hist["ultima_actualizacion"] = datetime.now(timezone.utc).isoformat()
    guardar_historico(hist)


# ─── Utilidades ──────────────────────────────────────────────────────────────────

def estado_db(db) -> dict:
    """Retorna snapshot del estado actual de la BD."""
    from app.api.database import get_connection
    with get_connection() as conn:
        return {
            "datasets": conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0],
            "registros_detalle": conn.execute("SELECT COUNT(*) FROM registros_detalle").fetchone()[0],
            "chunks": conn.execute("SELECT COUNT(*) FROM chunks_vectores").fetchone()[0],
            "por_fuente": {
                r[0]: r[1] for r in conn.execute(
                    "SELECT fuente, COUNT(*) FROM registros_detalle GROUP BY fuente"
                ).fetchall()
            },
        }


def imprimir_progreso(fase: str, stats: dict, elapsed: float):
    total = stats.get("nuevos", 0) + stats.get("duplicados", 0)
    rate = total / elapsed if elapsed > 0 else 0
    logger.info(
        f"  [{fase}] nuevos={stats.get('nuevos',0):,} "
        f"dups={stats.get('duplicados',0):,} "
        f"errores={stats.get('errores',0)} "
        f"tiempo={elapsed:.0f}s vel={rate:.0f}/s"
    )


def imprimir_banner(texto: str):
    sep = "=" * 60
    logger.info(f"\n{sep}")
    logger.info(f"  {texto}")
    logger.info(f"{sep}")


# ─── Fases de extracción ─────────────────────────────────────────────────────────

def fase_datos_gov(db, limite=0) -> dict:
    """Fase 1 — Catálogo datos.gov.co."""
    imprimir_banner("FASE 1: datos.gov.co — Catálogo general")
    from app.scrapers.datos_gov_scraper import DatosGovScraper
    scraper = DatosGovScraper(db)
    keywords = [
        "contratos", "inversión", "presupuesto", "licitación", "regalías",
        "salud", "educación", "infraestructura", "obras", "pensiones",
        "impuestos", "tributario", "municipios", "departamentos", "colombia",
        "secretaría", "ministerio", "alcaldía", "gobernación", "DANE",
        "SENA", "ICBF", "Registraduría", "Contraloría", "Procuraduría",
    ]
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    try:
        stats = scraper.ejecutar_extraccion_completa(keywords=keywords)
        total["nuevos"] += stats.get("registros_nuevos", 0)
        total["duplicados"] += stats.get("registros_duplicados", 0)
        total["errores"] += stats.get("errores", 0)
        logger.info(f"    datos.gov.co → nuevos={total['nuevos']:,} datasets={stats.get('datasets_encontrados',0):,}")
    except Exception as e:
        logger.error(f"    datos.gov.co ERROR: {e}")
        total["errores"] += 1
    imprimir_progreso("datos.gov.co", total, time.time() - t0)
    return total


def fase_secop(db, limite=0) -> dict:
    """Fase 2 — SECOP I/II contratación pública."""
    imprimir_banner("FASE 2: SECOP I/II — Contratos y procesos")
    from app.scrapers.secop_scraper import SecopScraper
    scraper = SecopScraper(db)
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    datasets = ["secop2_procesos", "secop2_contratos", "secop1_historico"]
    for ds in datasets:
        try:
            t1 = time.time()
            stats = scraper.extraer_dataset(ds, limite_registros=limite)
            total["nuevos"] += stats.get("nuevos", 0)
            total["duplicados"] += stats.get("duplicados", 0)
            total["errores"] += stats.get("errores", 0)
            imprimir_progreso(f"SECOP/{ds}", stats, time.time() - t1)
        except Exception as e:
            logger.error(f"    SECOP/{ds} ERROR: {e}")
            total["errores"] += 1
    imprimir_progreso("SECOP total", total, time.time() - t0)
    return total


def fase_suifp(db, limite=0) -> dict:
    """Fase 3 — SUIFP/MapaInversiones inversión pública BPIN."""
    imprimir_banner("FASE 3: SUIFP/MapaInversiones — Inversión pública")
    from app.scrapers.suifp_scraper import SuifpScraper
    scraper = SuifpScraper(db)
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    # Orden: primero los grandes/diarios, luego los complementarios
    orden = [
        ("proyectos_contratos",   0),    # 1.5M — vínculo BPIN-SECOP
        ("ejecucion_divipola",    0),    # alto volumen diario
        ("ejecucion_financiera",  0),    # 1.1M mensual
        ("seguimiento_proyecto",  0),    # 534K
        ("proyectos_basicos",     0),    # core metadata
        ("entidad_ejecutora",     0),    # complementario
        ("localizacion_proyecto", 0),    # geográfico semestral
    ]
    for clave, lim in orden:
        lim_ef = limite if limite > 0 else lim
        try:
            t1 = time.time()
            stats = scraper.extraer_dataset(clave, limite_registros=lim_ef)
            total["nuevos"] += stats.get("nuevos", 0)
            total["duplicados"] += stats.get("duplicados", 0)
            total["errores"] += stats.get("errores", 0)
            imprimir_progreso(f"SUIFP/{clave}", stats, time.time() - t1)
        except Exception as e:
            logger.error(f"    SUIFP/{clave} ERROR: {e}")
            total["errores"] += 1
    imprimir_progreso("SUIFP total", total, time.time() - t0)
    return total


def fase_sgr(db, limite=0) -> dict:
    """Fase 4 — SGR regalías."""
    imprimir_banner("FASE 4: SGR — Sistema General de Regalías")
    from app.scrapers.sgr_scraper import SgrScraper
    scraper = SgrScraper(db)
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    # Tier 1 primero (alta prioridad), luego Tier 2 y 3
    from app.scrapers.sgr_scraper import DATASETS_SGR
    for tier in [1, 2, 3]:
        for clave, cfg in DATASETS_SGR.items():
            if cfg["tier"] != tier:
                continue
            try:
                t1 = time.time()
                stats = scraper.extraer_dataset(clave, limite_registros=limite)
                total["nuevos"] += stats.get("nuevos", 0)
                total["duplicados"] += stats.get("duplicados", 0)
                total["errores"] += stats.get("errores", 0)
                imprimir_progreso(f"SGR/{clave}", stats, time.time() - t1)
            except Exception as e:
                logger.error(f"    SGR/{clave} ERROR: {e}")
                total["errores"] += 1
    imprimir_progreso("SGR total", total, time.time() - t0)
    return total


def fase_cuipo(db, limite=0) -> dict:
    """Fase 5 — CUIPO/PGN presupuesto nacional."""
    imprimir_banner("FASE 5: CUIPO/PGN — Presupuesto General Nación")
    from app.scrapers.cuipo_scraper import CuipoScraper
    scraper = CuipoScraper(db)
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    from app.scrapers.cuipo_scraper import DATASETS_CUIPO
    for tier in [1, 2]:
        for clave, cfg in DATASETS_CUIPO.items():
            if cfg["tier"] != tier:
                continue
            try:
                t1 = time.time()
                stats = scraper.extraer_dataset(clave, limite_registros=limite)
                total["nuevos"] += stats.get("nuevos", 0)
                total["duplicados"] += stats.get("duplicados", 0)
                total["errores"] += stats.get("errores", 0)
                imprimir_progreso(f"CUIPO/{clave}", stats, time.time() - t1)
            except Exception as e:
                logger.error(f"    CUIPO/{clave} ERROR: {e}")
                total["errores"] += 1
    imprimir_progreso("CUIPO total", total, time.time() - t0)
    return total


def fase_contraloria(db, limite=0) -> dict:
    """Fase 6 — Contraloría General de la República."""
    imprimir_banner("FASE 6: Contraloría — Hallazgos y sanciones fiscales")
    from app.scrapers.contraloria_scraper import ContraloriaScraper
    scraper = ContraloriaScraper(db)
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    try:
        stats = scraper.ejecutar_extraccion_completa()
        if isinstance(stats, dict):
            total["nuevos"] += stats.get("nuevos", 0)
            total["duplicados"] += stats.get("duplicados", 0)
            total["errores"] += stats.get("errores", 0)
    except Exception as e:
        logger.error(f"    Contraloría ERROR: {e}")
        total["errores"] += 1
    imprimir_progreso("Contraloría total", total, time.time() - t0)
    return total


def fase_registraduria(db, limite=0) -> dict:
    """Fase 7 — Registraduría Nacional del Estado Civil."""
    imprimir_banner("FASE 7: Registraduría — Datos electorales")
    from app.scrapers.registraduria_scraper import RegistraduriaScraper
    scraper = RegistraduriaScraper(db)
    t0 = time.time()
    total = {"nuevos": 0, "duplicados": 0, "errores": 0}
    try:
        stats = scraper.ejecutar_extraccion_completa()
        if isinstance(stats, dict):
            total["nuevos"] += stats.get("nuevos", 0)
            total["duplicados"] += stats.get("duplicados", 0)
            total["errores"] += stats.get("errores", 0)
    except Exception as e:
        logger.error(f"    Registraduría ERROR: {e}")
        total["errores"] += 1
    imprimir_progreso("Registraduría total", total, time.time() - t0)
    return total


# ─── Main ────────────────────────────────────────────────────────────────────────

FASES = {
    1: ("datos_gov",     fase_datos_gov),
    2: ("secop",         fase_secop),
    3: ("suifp",         fase_suifp),
    4: ("sgr",           fase_sgr),
    5: ("cuipo",         fase_cuipo),
    6: ("contraloria",   fase_contraloria),
    7: ("registraduria", fase_registraduria),
}

FUENTE_A_FASE = {
    "datos.gov.co": 1, "secop": 2, "secop2": 2,
    "suifp": 3, "sgr": 4, "cuipo": 5,
    "contraloria": 6, "registraduria": 7,
}


def main():
    parser = argparse.ArgumentParser(description="Extracción completa fuentes Colombia")
    parser.add_argument("--fase", type=int, help="Ejecutar solo una fase (1-7)")
    parser.add_argument("--fuente", type=str, help="Ejecutar solo una fuente por nombre")
    parser.add_argument("--limite", type=int, default=0,
                        help="Límite por dataset (0=sin límite)")
    parser.add_argument("--desde", type=int, default=1, help="Iniciar desde la fase N")
    args = parser.parse_args()

    from app.api.database import DatabaseManager
    db = DatabaseManager()

    hist = cargar_historico()
    inicio_sesion = datetime.now(timezone.utc).isoformat()
    snap_inicio = estado_db(db)

    logger.info(f"\nINICIO EXTRACCIÓN COMPLETA — {inicio_sesion}")
    logger.info(f"Estado inicial: {snap_inicio['registros_detalle']:,} registros en BD")

    # Determinar qué fases ejecutar
    fases_a_correr = {}
    if args.fase:
        fases_a_correr = {args.fase: FASES[args.fase]}
    elif args.fuente:
        n = FUENTE_A_FASE.get(args.fuente.lower())
        if n:
            fases_a_correr = {n: FASES[n]}
        else:
            logger.error(f"Fuente desconocida: {args.fuente}")
            sys.exit(1)
    else:
        fases_a_correr = {k: v for k, v in FASES.items() if k >= args.desde}

    # Ejecutar fases
    resultados_sesion = {}
    t_total = time.time()

    for num_fase, (nombre, fn) in sorted(fases_a_correr.items()):
        snap_pre = estado_db(db)
        try:
            stats = fn(db, limite=args.limite)
        except Exception as e:
            logger.error(f"FASE {num_fase} falló completamente: {e}")
            stats = {"nuevos": 0, "duplicados": 0, "errores": 1}
        snap_post = estado_db(db)
        stats["_registros_antes"] = snap_pre["registros_detalle"]
        stats["_registros_despues"] = snap_post["registros_detalle"]
        stats["_delta"] = snap_post["registros_detalle"] - snap_pre["registros_detalle"]
        resultados_sesion[nombre] = stats
        logger.info(
            f"\n  → Fase {num_fase} completada. "
            f"BD: {snap_post['registros_detalle']:,} registros "
            f"(+{stats['_delta']:,} esta fase)"
        )

    elapsed_total = time.time() - t_total
    snap_fin = estado_db(db)

    # Registrar sesión en histórico
    sesion = {
        "inicio": inicio_sesion,
        "fin": datetime.now(timezone.utc).isoformat(),
        "duracion_s": round(elapsed_total),
        "fases_ejecutadas": list(fases_a_correr.keys()),
        "limite_por_dataset": args.limite,
        "por_fuente": resultados_sesion,
        "snapshot_inicio": snap_inicio,
        "snapshot_fin": snap_fin,
        "total_nuevos": sum(r.get("nuevos", 0) for r in resultados_sesion.values()),
        "total_duplicados": sum(r.get("duplicados", 0) for r in resultados_sesion.values()),
        "total_errores": sum(r.get("errores", 0) for r in resultados_sesion.values()),
    }
    registrar_sesion(hist, sesion)

    # Resumen final
    imprimir_banner("RESUMEN FINAL")
    logger.info(f"  Tiempo total:      {elapsed_total/60:.1f} min")
    logger.info(f"  Registros al inicio: {snap_inicio['registros_detalle']:,}")
    logger.info(f"  Registros al final:  {snap_fin['registros_detalle']:,}")
    logger.info(f"  Nuevos esta sesión:  {sesion['total_nuevos']:,}")
    logger.info(f"  Duplicados:          {sesion['total_duplicados']:,}")
    logger.info(f"  Errores:             {sesion['total_errores']}")
    logger.info(f"\nPOR FUENTE (esta sesión):")
    for fuente, s in resultados_sesion.items():
        logger.info(
            f"  {fuente:<20} +{s.get('nuevos',0):>8,} nuevos  "
            f"delta_bd=+{s.get('_delta',0):>8,}"
        )
    logger.info(f"\nHISTÓRICO ACUMULADO:")
    for fuente, t in hist["totales_acumulados"].items():
        logger.info(
            f"  {fuente:<20} {t['nuevos']:>10,} nuevos  "
            f"{t['sesiones']} sesiones  última={t.get('ultima_ejecucion','')[:10]}"
        )
    logger.info(f"\nLog completo en: {log_file}")
    logger.info(f"Histórico en:    {HISTORICO_PATH}")


if __name__ == "__main__":
    main()
