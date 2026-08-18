"""
Monitor de progreso para extracciones y vectorización.
Retorna estado en tiempo real desde la BD + totales conocidos de APIs.
"""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ─── Totales conocidos por dataset_id (obtenidos de las APIs Socrata) ──────────
# Formato: dataset_id → {fuente, nombre, total_estimado, tier}
TOTALES_CONOCIDOS = {
    # SUIFP / MapaInversiones
    "uwns-mbwd": {"fuente": "suifp.dnp.gov.co", "nombre": "Proyectos-Contratos BPIN-SECOP",      "total": 1_523_562, "tier": 1},
    "cf9k-55fw": {"fuente": "suifp.dnp.gov.co", "nombre": "Proyectos Básicos BPIN",              "total": 405_000,  "tier": 1},
    "7mxf-bp6x": {"fuente": "suifp.dnp.gov.co", "nombre": "Seguimiento Proyectos (SPI)",         "total": 534_000,  "tier": 1},
    "v4ap-cvae": {"fuente": "suifp.dnp.gov.co", "nombre": "Ejecución Financiera por Proyecto",   "total": 1_100_000,"tier": 2},
    "epzv-8ck4": {"fuente": "suifp.dnp.gov.co", "nombre": "Entidad Ejecutora por Proyecto",      "total": 410_000,  "tier": 2},
    "xikz-44ja": {"fuente": "suifp.dnp.gov.co", "nombre": "Localización de Proyectos",           "total": 320_000,  "tier": 2},
    "u3qu-swda": {"fuente": "suifp.dnp.gov.co", "nombre": "Ejecución por Región (DIVIPOLA)",     "total": 620_000,  "tier": 1},
    # SGR
    "mzgh-shtp": {"fuente": "sgr.gov.co", "nombre": "DNP - Proyectos Inversión SGR",             "total": 55_000,   "tier": 1},
    "g4qj-2p2e": {"fuente": "sgr.gov.co", "nombre": "SPGR - Presupuestal Regalías",              "total": 25_500,   "tier": 1},
    "e624-d9uy": {"fuente": "sgr.gov.co", "nombre": "SPGR - Situación de Caja",                  "total": 5_300,    "tier": 1},
    "huta-f6fb": {"fuente": "sgr.gov.co", "nombre": "DNP - Liquidación Proyecto",                "total": 83_400,   "tier": 1},
    "qkv4-ek54": {"fuente": "sgr.gov.co", "nombre": "OVCF - Ejecución Gastos",                   "total": 580_000,  "tier": 2},
    "28y9-jj6s": {"fuente": "sgr.gov.co", "nombre": "OVCF - Ejecución Ingresos",                 "total": 850_000,  "tier": 2},
    "xr2w-9eg2": {"fuente": "sgr.gov.co", "nombre": "OVCF - Programación Gastos",                "total": 125_000,  "tier": 2},
    "5ka2-and2": {"fuente": "sgr.gov.co", "nombre": "OVCF - Programación Ingresos",              "total": 110_000,  "tier": 2},
    "wtyw-nhcv": {"fuente": "sgr.gov.co", "nombre": "Histórico Gastos",                          "total": 500_000,  "tier": 3},
    "rr3v-r3jc": {"fuente": "sgr.gov.co", "nombre": "Histórico Ingresos",                        "total": 400_000,  "tier": 3},
    # CUIPO / PGN
    "xjxk-qhsc": {"fuente": "minhacienda.gov.co", "nombre": "PGN - Ejecución Presupuestal",      "total": 22_000,   "tier": 1},
    "d9mu-h6ar": {"fuente": "minhacienda.gov.co", "nombre": "CUIPO - Programación Gastos",       "total": 3_200_000,"tier": 2},
    "4f7r-epif": {"fuente": "minhacienda.gov.co", "nombre": "CUIPO - Ejecución Gastos",          "total": 490_000,  "tier": 2},
    "22ah-ddsj": {"fuente": "minhacienda.gov.co", "nombre": "CUIPO - Programación Ingresos",     "total": 115_000,  "tier": 2},
    # SECOP
    "p6dx-8zbt": {"fuente": "colombiacompra.gov.co", "nombre": "SECOP II - Procesos",            "total": 520_000,  "tier": 1},
    "jbjy-vk9h": {"fuente": "colombiacompra.gov.co", "nombre": "SECOP II - Contratos",           "total": 8_000_000,"tier": 1},
    "c97q-5765": {"fuente": "colombiacompra.gov.co", "nombre": "SECOP I - Histórico",            "total": 3_200_000,"tier": 2},
}

# Totales estimados por fuente (para la barra global)
TOTALES_FUENTE = {
    "suifp.dnp.gov.co":      {"nombre": "SUIFP / MapaInversiones",          "total": 4_912_562, "icon": "📊"},
    "sgr.gov.co":            {"nombre": "SGR - Sistema Gral. Regalías",     "total": 2_733_200, "icon": "💰"},
    "minhacienda.gov.co":    {"nombre": "CUIPO / PGN - Presupuesto",        "total": 3_920_000, "icon": "🏦"},
    "colombiacompra.gov.co": {"nombre": "SECOP I/II - Contratación",        "total": 11_720_000,"icon": "📋"},
    "contraloria.gov.co":    {"nombre": "Contraloría - Hallazgos",          "total": 200_000,   "icon": "🔍"},
    "registraduria.gov.co":  {"nombre": "Registraduría - Electoral",        "total": 800_000,   "icon": "🗳️"},
    "datos.gov.co":          {"nombre": "Catálogo datos.gov.co",            "total": 5_000,     "icon": "🌐"},
}


def _get_connection():
    import sqlite3
    from .database import DB_PATH
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def obtener_estado_completo() -> dict:
    """Retorna estado completo del sistema para el monitor."""
    try:
        conn = _get_connection()
    except Exception as e:
        return {"error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}

    try:
        # ── Totales globales ────────────────────────────────────────────────────
        total_registros = conn.execute("SELECT COUNT(*) FROM registros_detalle").fetchone()[0]
        total_datasets  = conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0]
        total_chunks    = conn.execute("SELECT COUNT(*) FROM chunks_vectores").fetchone()[0]
        pend_vec_reg    = conn.execute("SELECT COUNT(*) FROM registros_detalle WHERE procesado_vector=0").fetchone()[0]
        pend_vec_ds     = conn.execute("SELECT COUNT(*) FROM datasets WHERE procesado_vector=0").fetchone()[0]
        total_pend_vec  = pend_vec_reg + pend_vec_ds

        # ── Por fuente ──────────────────────────────────────────────────────────
        fuentes_db = {}
        for row in conn.execute(
            "SELECT fuente, COUNT(*) as cnt, MAX(fecha_extraccion) as ultima "
            "FROM registros_detalle GROUP BY fuente"
        ).fetchall():
            fuentes_db[row["fuente"]] = {
                "cnt": row["cnt"],
                "ultima": row["ultima"],
            }
        # datos.gov.co vive en la tabla datasets, no en registros_detalle
        datos_gov_cnt = conn.execute(
            "SELECT COUNT(*) FROM datasets WHERE fuente='datos.gov.co'"
        ).fetchone()[0]
        datos_gov_ultima = conn.execute(
            "SELECT MAX(fecha_extraccion) FROM datasets WHERE fuente='datos.gov.co'"
        ).fetchone()[0]
        if datos_gov_cnt:
            fuentes_db["datos.gov.co"] = {"cnt": datos_gov_cnt, "ultima": datos_gov_ultima}

        # Construir estado por fuente
        fuentes_estado = {}
        for fuente_id, meta in TOTALES_FUENTE.items():
            en_db = fuentes_db.get(fuente_id, {}).get("cnt", 0)
            ultima = fuentes_db.get(fuente_id, {}).get("ultima", None)
            total  = meta["total"]
            pct    = min(100.0, round(en_db / total * 100, 1)) if total > 0 else 0
            fuentes_estado[fuente_id] = {
                "nombre": meta["nombre"],
                "icon":   meta["icon"],
                "en_db":  en_db,
                "total":  total,
                "pct":    pct,
                "ultima": ultima,
                "estado": _estado_fuente(pct),
            }

        # ── Por dataset ─────────────────────────────────────────────────────────
        datasets_db = {}
        for row in conn.execute(
            "SELECT dataset_id, fuente, COUNT(*) as cnt, MAX(fecha_extraccion) as ultima "
            "FROM registros_detalle GROUP BY dataset_id, fuente"
        ).fetchall():
            datasets_db[row["dataset_id"]] = {
                "cnt": row["cnt"],
                "fuente": row["fuente"],
                "ultima": row["ultima"],
            }

        datasets_estado = {}
        for ds_id, meta in TOTALES_CONOCIDOS.items():
            en_db = datasets_db.get(ds_id, {}).get("cnt", 0)
            total = meta["total"]
            pct   = min(100.0, round(en_db / total * 100, 1)) if total > 0 else 0
            datasets_estado[ds_id] = {
                "nombre": meta["nombre"],
                "fuente": meta["fuente"],
                "tier":   meta["tier"],
                "en_db":  en_db,
                "total":  total,
                "pct":    pct,
                "ultima": datasets_db.get(ds_id, {}).get("ultima"),
                "estado": _estado_fuente(pct),
            }

        # Datasets que están en DB pero no tienen total conocido
        for ds_id, info in datasets_db.items():
            if ds_id not in datasets_estado:
                datasets_estado[ds_id] = {
                    "nombre": ds_id,
                    "fuente": info["fuente"],
                    "tier":   0,
                    "en_db":  info["cnt"],
                    "total":  None,
                    "pct":    None,
                    "ultima": info["ultima"],
                    "estado": "desconocido",
                }

        # ── Cola Docling ────────────────────────────────────────────────────────
        chunks_por_fuente = {}
        for row in conn.execute(
            "SELECT origen_tipo, COUNT(*) as cnt FROM chunks_vectores GROUP BY origen_tipo"
        ).fetchall():
            chunks_por_fuente[row["origen_tipo"]] = row["cnt"]

        total_vectorizable = total_registros + total_datasets
        pct_vec = round(total_chunks / total_vectorizable * 100, 3) if total_vectorizable > 0 else 0

        cola_docling = {
            "total_vectorizable": total_vectorizable,
            "chunks_generados":   total_chunks,
            "pendiente_registros": pend_vec_reg,
            "pendiente_datasets":  pend_vec_ds,
            "pct_completado":     pct_vec,
            "chunks_por_tipo":    chunks_por_fuente,
            "velocidad_estimada": "~500 chunks/min (CPU)",
            "tiempo_estimado_min": round(total_pend_vec / 500) if total_pend_vec > 0 else 0,
        }

        # ── Errores recientes de logs ────────────────────────────────────────────
        errores_recientes = _leer_errores_recientes()

        # ── Histórico sesiones ───────────────────────────────────────────────────
        hist_path = Path("data/historico_extraccion.json")
        historico = {"sesiones": [], "totales_acumulados": {}}
        if hist_path.exists():
            try:
                historico = json.loads(hist_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        conn.close()
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "globales": {
                "total_registros": total_registros,
                "total_datasets_catalogo": total_datasets,
                "total_chunks": total_chunks,
                "grand_total_estimado": sum(m["total"] for m in TOTALES_FUENTE.values()),
                "pct_global": round(total_registros / sum(m["total"] for m in TOTALES_FUENTE.values()) * 100, 2),
            },
            "fuentes": fuentes_estado,
            "datasets": datasets_estado,
            "cola_docling": cola_docling,
            "errores_recientes": errores_recientes,
            "sesiones_historicas": historico.get("sesiones", [])[-5:],
        }
    except Exception as e:
        logger.error(f"Error en monitor: {e}")
        try: conn.close()
        except: pass
        return {"error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}


def _estado_fuente(pct: float) -> str:
    if pct is None:  return "desconocido"
    if pct >= 99.9:  return "completo"
    if pct >= 50:    return "en_progreso"
    if pct > 0:      return "iniciado"
    return "pendiente"


def _leer_errores_recientes(max_errores: int = 30) -> list:
    """Lee los últimos errores de los archivos de log."""
    log_dir = Path("data/logs")
    if not log_dir.exists():
        return []
    errores = []
    logs = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    for log_path in logs:
        try:
            lineas = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            for linea in lineas:
                if "[ERROR]" in linea or "Error guardando" in linea or "database is locked" in linea:
                    errores.append({
                        "log": log_path.name,
                        "mensaje": linea.strip()[:200],
                        "tipo": "lock" if "locked" in linea else "error",
                    })
        except Exception:
            pass
    return errores[-max_errores:]
