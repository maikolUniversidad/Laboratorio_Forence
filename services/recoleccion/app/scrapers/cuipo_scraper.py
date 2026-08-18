"""
Scraper para el Presupuesto General de la Nación (PGN) y CUIPO.

CUIPO = Catálogo Único de Información Presupuestal y Operaciones.
Todos los datos son públicos vía Socrata en datos.gov.co.
Fuente primaria: Contraloría General de la República (OVCF).

Datasets cubiertos:
  xjxk-qhsc  Ejecución Presupuestal PGN      ~582  (MinHacienda, mensual)
  d9mu-h6ar  OVCF-CUIPO-Programación Gastos  trimestral
  4f7r-epif  OVCF-CUIPO-Ejecución Gastos     trimestral
  22ah-ddsj  OVCF-CUIPO-Programación Ingresos trimestral

El PGN complementa al SGR: mientras SGR son regalías de recursos naturales,
el PGN es el presupuesto nacional de todas las entidades del Estado.
"""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from typing import Generator, Optional

import requests

from ..red import crear_sesion

logger = logging.getLogger(__name__)

BASE_URL = "https://www.datos.gov.co/resource"
FUENTE = "minhacienda.gov.co"

DATASETS_CUIPO = {
    # ── Ejecución PGN (MinHacienda) ───────────────────────────────────────────
    "ejecucion_pgn": {
        "id": "xjxk-qhsc",
        "nombre": "Ejecución Presupuestal del Presupuesto General de la Nación",
        "descripcion": "Apropiación, compromisos, obligaciones y pagos por entidad y sector — PGN",
        "campo_id": None,
        "campo_fecha": None,
        "campos_clave": [
            "fuente_de_financiaci_n", "situacion_de_fondos",
            "recurso_presupuestal", "codigo_del_sector", "nombre_del_sector",
            "codigo_entidad", "nombre_entidad",
            "apropiaci_n_vigente", "compromisos", "obligaciones", "pagos",
        ],
        "tier": 1,
        "publisher": "MinHacienda",
    },
    # ── CUIPO Contraloría — trimestral ────────────────────────────────────────
    "cuipo_programacion_gastos": {
        "id": "d9mu-h6ar",
        "nombre": "OVCF-CUIPO - Programación de Gastos",
        "descripcion": "Programación presupuestal de gastos de todas las entidades nacionales",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "nombre_entidad",
            "bpin", "cuenta", "nombre_cuenta",
            "cod_sector", "nom_sector",
            "cod_programatico_mga", "nom_programatico_mga",
            "apropiacion_inicial", "apropiacion_definitiva",
            "cod_sectorial", "nom_sectorial",
        ],
        "tier": 2,
        "publisher": "Contraloría General",
    },
    "cuipo_ejecucion_gastos": {
        "id": "4f7r-epif",
        "nombre": "OVCF-CUIPO - Ejecución de Gastos",
        "descripcion": "Ejecución de gastos: compromisos, obligaciones y pagos por entidad y cuenta PGN",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "nombre_entidad",
            "bpin", "cuenta", "nombre_cuenta",
            "cod_sector", "nom_sector",
            "cod_programatico_mga", "nom_programatico_mga",
            "compromisos", "obligaciones", "pagos",
            "cod_fuentes_financiacion", "nom_fuentes_financiacion",
            "cod_situacion_de_fondos", "nom_situacion_de_fondos",
        ],
        "tier": 2,
        "publisher": "Contraloría General",
    },
    "cuipo_programacion_ingresos": {
        "id": "22ah-ddsj",
        "nombre": "OVCF-CUIPO - Programación de Ingresos",
        "descripcion": "Programación de ingresos presupuestales del Estado colombiano",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "nombre_entidad",
            "cuenta", "nombre_cuenta",
            "cod_detalle_sectorial", "nom_detalle_sectorial",
            "presupuesto_inicial", "presupuesto_definitivo",
        ],
        "tier": 2,
        "publisher": "Contraloría General",
    },
}


def _hash_registro(clave: str, data: dict) -> str:
    payload = {"_clave": clave, **{k: data.get(k) for k in sorted(data.keys())}}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class CuipoScraper:
    """
    Extrae datos del Presupuesto General de la Nación (PGN) y CUIPO
    vía API Socrata de datos.gov.co. Fuente: MinHacienda + Contraloría.
    """

    def __init__(self, db_manager, app_token: Optional[str] = None):
        self.db = db_manager
        self.session = crear_sesion("cuipo")
        headers = {"Accept": "application/json"}
        if app_token:
            headers["X-App-Token"] = app_token
        self.session.headers.update(headers)

    # ── Paginación Socrata ────────────────────────────────────────────────────

    def _paginar(
        self,
        dataset_id: str,
        where: Optional[str] = None,
        select: Optional[list] = None,
        page_size: int = 10000,
        limite: int = 0,
    ) -> Generator[list, None, None]:
        url = f"{BASE_URL}/{dataset_id}.json"
        offset = 0
        total_vistos = 0
        while True:
            eff_limit = page_size
            if limite > 0:
                restante = limite - total_vistos
                if restante <= 0:
                    break
                eff_limit = min(page_size, restante)
            params: dict = {"$limit": eff_limit, "$offset": offset, "$order": ":id"}
            if where:
                params["$where"] = where
            if select:
                params["$select"] = ", ".join(select)
            try:
                resp = self.session.get(url, params=params, timeout=60)
                resp.raise_for_status()
                batch = resp.json()
            except Exception as e:
                logger.error(f"Error paginando {dataset_id} offset={offset}: {e}")
                break
            if not batch:
                break
            yield batch
            total_vistos += len(batch)
            if len(batch) < eff_limit:
                break
            offset += len(batch)
            time.sleep(0.3)

    # ── Extracción de un dataset ──────────────────────────────────────────────

    def extraer_dataset(
        self,
        clave: str,
        limite_registros: int = 0,
        solo_periodo: Optional[str] = None,
    ) -> dict:
        """
        Extrae un dataset CUIPO/PGN con deduplicación por hash.

        Args:
            clave: key en DATASETS_CUIPO
            limite_registros: 0 = sin límite
            solo_periodo: filtrar por período (ej: '2024' o '2024T1')
        """
        cfg = DATASETS_CUIPO[clave]
        ds_id = cfg["id"]
        inicio = datetime.now(timezone.utc).isoformat()
        stats = {
            "dataset": clave,
            "fuente": FUENTE,
            "nuevos": 0,
            "duplicados": 0,
            "errores": 0,
            "inicio": inicio,
        }

        where = None
        if solo_periodo and cfg.get("campo_fecha"):
            campo = cfg["campo_fecha"]
            where = f"{campo} like '{solo_periodo}%'"

        select = cfg.get("campos_clave") or None

        total_procesados = 0
        for page in self._paginar(ds_id, where=where, select=select, limite=limite_registros):
            batch_insert = []
            for rec in page:
                rec["__fuente"] = clave
                rec["__dataset_id"] = ds_id
                h = _hash_registro(clave, rec)
                batch_insert.append({"_dataset_id": ds_id, "_datos": rec, "_hash": h})
            try:
                nuevos, dups = self.db.guardar_registros_batch(batch_insert, FUENTE)
                stats["nuevos"] += nuevos
                stats["duplicados"] += dups
            except Exception as e:
                logger.error(f"Error guardando batch CUIPO {clave}: {e}")
                stats["errores"] += len(batch_insert)
            total_procesados += len(batch_insert)
            if total_procesados % 100_000 < len(batch_insert):
                logger.info(
                    f"  CUIPO [{clave}] progreso: {total_procesados:,} procesados "
                    f"({stats['nuevos']:,} nuevos, {stats['duplicados']:,} dups)"
                )

        stats["fin"] = datetime.now(timezone.utc).isoformat()
        logger.info(
            f"CUIPO [{clave}]: {stats['nuevos']} nuevos, "
            f"{stats['duplicados']} duplicados, {stats['errores']} errores"
        )
        return stats

    # ── Extracción completa ───────────────────────────────────────────────────

    def ejecutar_extraccion_completa(
        self,
        tiers: list = None,
        limite_por_dataset: int = 0,
        periodo_actual: bool = True,
    ) -> dict:
        """
        Extrae todos los datasets CUIPO/PGN.

        Args:
            tiers: [1], [1,2] o None para todos
            limite_por_dataset: 0 = sin límite
            periodo_actual: filtrar Tier 2 por año en curso
        """
        tiers_activos = tiers or [1, 2]
        año = str(datetime.now().year)
        resultados = {}

        for clave, cfg in DATASETS_CUIPO.items():
            if cfg["tier"] not in tiers_activos:
                continue
            periodo = None
            if periodo_actual and cfg["tier"] == 2 and cfg.get("campo_fecha"):
                periodo = año
            try:
                stats = self.extraer_dataset(clave, limite_registros=limite_por_dataset, solo_periodo=periodo)
                resultados[clave] = stats
            except Exception as e:
                logger.error(f"Error extrayendo CUIPO '{clave}': {e}")
                resultados[clave] = {"error": str(e)}

        total_nuevos = sum(r.get("nuevos", 0) for r in resultados.values())
        logger.info(f"CUIPO extracción completa — total nuevos: {total_nuevos}")
        return resultados

    # ── Búsquedas específicas ─────────────────────────────────────────────────

    def buscar_ejecucion_entidad(self, entidad: str, limite: int = 200) -> list:
        """Busca ejecución presupuestal de una entidad específica."""
        cfg = DATASETS_CUIPO["cuipo_ejecucion_gastos"]
        where = f"upper(nombre_entidad) like upper('%{entidad}%')"
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"], limite=limite):
            resultados.extend(batch)
        return resultados

    def buscar_ejecucion_sector(self, sector: str, limite: int = 500) -> list:
        """Busca ejecución presupuestal por sector."""
        cfg = DATASETS_CUIPO["cuipo_ejecucion_gastos"]
        where = f"upper(nom_sector) like upper('%{sector}%')"
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"], limite=limite):
            resultados.extend(batch)
        return resultados
