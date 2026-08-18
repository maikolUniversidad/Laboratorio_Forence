"""
Scraper para SUIFP / MapaInversiones — inversión pública colombiana.

SUIFP = Sistema Unificado de Inversiones y Finanzas Públicas (DNP).
Los datos se exponen públicamente a través de MapaInversiones en datos.gov.co.

Datasets cubiertos (todos via Socrata API, publisher: DNP):
  cf9k-55fw  proyectos_datos_basicos       ~core metadata
  7mxf-bp6x  SeguimientoProyecto          534K  (avance físico/financiero)
  v4ap-cvae  EjecucionFinancieraProy      1.1M  (ejecución por vigencia — mensual)
  uwns-mbwd  ProyectosContratos           1.6M  (vínculo proyecto-contrato SECOP — diario)
  epzv-8ck4  EntidadEjecutoraProyecto     diario
  xikz-44ja  LocalizacionProyecto         semestral
  u3qu-swda  EjecucionProyectoDivipola    diario

Clave de cruce: BPIN — código único de proyecto en SUIFP.
Vincula con datos del SGR (codigobpin) y con SECOP (urlproceso → BPIN).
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
FUENTE = "suifp.dnp.gov.co"

DATASETS_SUIFP = {
    # ── Proyectos base ────────────────────────────────────────────────────────
    "proyectos_basicos": {
        "id": "cf9k-55fw",
        "nombre": "DNP - Proyectos Inversión Pública (datos básicos)",
        "descripcion": "Registro central de proyectos de inversión pública: PGN, SGR y SGP",
        "campo_id": "bpin",
        "campo_fecha": None,
        "campos_clave": [
            "bpin", "nombreproyecto", "objetivogeneral", "estadoproyecto",
            "horizonte", "sector", "entidadresponsable",
            "programapresupuestal", "tipoproyecto", "plandesarrollonacional",
            "valortotalproyecto", "valorvigenteproyecto",
            "valorobligacionproyecto", "valorpagoproyecto",
            "subestadoproyecto", "codigoentidadresponsable", "totalbeneficiario",
        ],
        "tier": 1,
    },
    "seguimiento_proyecto": {
        "id": "7mxf-bp6x",
        "nombre": "DNP - Seguimiento a Proyectos de Inversión",
        "descripcion": "Avance físico y financiero por proyecto y período (fuente: SPI/PIIP)",
        "campo_id": None,
        "campo_fecha": None,
        "campos_clave": [
            "bpin", "avancefisico", "avancefinanciero",
            "nombreproyecto", "horizonte", "sectorproyecto",
            "valorvigente", "entidadresponsable",
        ],
        "tier": 1,
    },
    "ejecucion_financiera": {
        "id": "v4ap-cvae",
        "nombre": "DNP - Ejecución Financiera por Proyecto",
        "descripcion": "Ejecución presupuestal detallada por BPIN, vigencia y fuente de financiación",
        "campo_id": None,
        "campo_fecha": "vigencia",
        "campos_clave": [
            "bpin", "nombre_del_proyecto", "sector",
            "fuentedefinanciaci_n", "vigencia",
            "valorsolicitado", "valorinicial", "valorvigente",
            "valorcomprometido", "valorobligado", "valorpagado",
            "entidadresponsable", "tipoentidadfuentefinanciacion",
            "codigoentidadfuentefinanciacion", "entidadfuentefinanciacion",
            "tiporecursofuentefinanciacion",
        ],
        "tier": 2,
    },
    # ── Vínculo proyecto-contrato SECOP ──────────────────────────────────────
    "proyectos_contratos": {
        "id": "uwns-mbwd",
        "nombre": "DNP - Proyectos y Contratos (BPIN-SECOP)",
        "descripcion": "Vínculo entre proyectos BPIN y contratos SECOP con objeto y valor",
        "campo_id": None,
        "campo_fecha": "vigenciacontrato",
        "campos_clave": [
            "bpin", "nombreproyecto", "estadoproyecto", "tipoproyecto",
            "tipodocproveedor", "documentoproveedor", "proveedor",
            "estadocontrato", "referenciacontrato", "valorcontrato",
            "urlproceso", "vigenciacontrato", "objetodelcontrato",
        ],
        "tier": 1,
    },
    # ── Entidad ejecutora ─────────────────────────────────────────────────────
    "entidad_ejecutora": {
        "id": "epzv-8ck4",
        "nombre": "DNP - Entidad Ejecutora por Proyecto",
        "descripcion": "Entidades responsables de la ejecución de cada proyecto de inversión",
        "campo_id": None,
        "campo_fecha": None,
        "campos_clave": [
            "bpin", "nombreproyecto", "entidadresponsable",
            "codigoentidadresponsable", "entidadejecutora",
            "codigoentidadejecutora", "sector",
        ],
        "tier": 2,
    },
    # ── Localización geográfica ───────────────────────────────────────────────
    "localizacion_proyecto": {
        "id": "xikz-44ja",
        "nombre": "DNP - Localización de Proyectos",
        "descripcion": "Localización geográfica (departamento/municipio) de cada proyecto",
        "campo_id": None,
        "campo_fecha": None,
        "campos_clave": [
            "bpin", "nombreproyecto", "departamento", "municipio",
            "codigodepartamento", "codigomunicipio", "sector",
            "entidadresponsable",
        ],
        "tier": 2,
    },
    # ── Ejecución por región ──────────────────────────────────────────────────
    "ejecucion_divipola": {
        "id": "u3qu-swda",
        "nombre": "DNP - Ejecución por Región (DIVIPOLA)",
        "descripcion": "Ejecución financiera de proyectos desagregada por departamento y municipio",
        "campo_id": None,
        "campo_fecha": "vigencia",
        "campos_clave": [
            "bpin", "nombreproyecto", "vigencia",
            "codigodepartamento", "departamento",
            "codigomunicipio", "municipio",
            "valorpagado", "valorvigente", "valorobligado",
            "entidadresponsable", "sector",
        ],
        "tier": 1,
    },
}


def _hash_registro(clave: str, data: dict) -> str:
    payload = {"_clave": clave, **{k: data.get(k) for k in sorted(data.keys())}}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class SuifpScraper:
    """
    Extrae datos de inversión pública (SUIFP/MapaInversiones) vía Socrata API.
    Clave de cruce BPIN permite vincular con SGR, SECOP y Contraloría.
    """

    def __init__(self, db_manager, app_token: Optional[str] = None):
        self.db = db_manager
        self.session = crear_sesion("suifp")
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
        solo_vigencia: Optional[str] = None,
    ) -> dict:
        """
        Extrae un dataset SUIFP/MapaInversiones con deduplicación por hash.

        Args:
            clave: key en DATASETS_SUIFP
            limite_registros: 0 = sin límite
            solo_vigencia: filtrar por año/período (ej: '2024')
        """
        cfg = DATASETS_SUIFP[clave]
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
        if solo_vigencia and cfg.get("campo_fecha"):
            campo = cfg["campo_fecha"]
            where = f"{campo}='{solo_vigencia}'"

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
                logger.error(f"Error guardando batch SUIFP {clave}: {e}")
                stats["errores"] += len(batch_insert)
            total_procesados += len(batch_insert)
            if total_procesados % 100_000 < len(batch_insert):
                logger.info(
                    f"  SUIFP [{clave}] progreso: {total_procesados:,} procesados "
                    f"({stats['nuevos']:,} nuevos, {stats['duplicados']:,} dups)"
                )

        stats["fin"] = datetime.now(timezone.utc).isoformat()
        logger.info(
            f"SUIFP [{clave}]: {stats['nuevos']} nuevos, "
            f"{stats['duplicados']} duplicados, {stats['errores']} errores"
        )
        return stats

    # ── Extracción completa ───────────────────────────────────────────────────

    def ejecutar_extraccion_completa(
        self,
        tiers: list = None,
        limite_por_dataset: int = 0,
        vigencia_actual: bool = True,
    ) -> dict:
        """
        Extrae todos los datasets SUIFP según el tier.

        Args:
            tiers: [1], [1,2] o None para todos
            limite_por_dataset: 0 = sin límite
            vigencia_actual: filtra Tier 2 por año en curso (reduce volumen inicial)
        """
        tiers_activos = tiers or [1, 2]
        año = str(datetime.now().year)
        resultados = {}

        for clave, cfg in DATASETS_SUIFP.items():
            if cfg["tier"] not in tiers_activos:
                continue
            vig = None
            if vigencia_actual and cfg["tier"] == 2 and cfg.get("campo_fecha"):
                vig = año
            try:
                stats = self.extraer_dataset(clave, limite_registros=limite_por_dataset, solo_vigencia=vig)
                resultados[clave] = stats
            except Exception as e:
                logger.error(f"Error extrayendo SUIFP '{clave}': {e}")
                resultados[clave] = {"error": str(e)}

        total_nuevos = sum(r.get("nuevos", 0) for r in resultados.values())
        logger.info(f"SUIFP extracción completa — total nuevos: {total_nuevos}")
        return resultados

    # ── Búsquedas específicas ─────────────────────────────────────────────────

    def buscar_proyectos_entidad(self, entidad: str, limite: int = 100) -> list:
        """Busca proyectos de inversión de una entidad."""
        cfg = DATASETS_SUIFP["proyectos_basicos"]
        where = f"upper(entidadresponsable) like upper('%{entidad}%')"
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"], limite=limite):
            resultados.extend(batch)
        return resultados

    def buscar_contratos_proyecto(self, bpin: str) -> list:
        """Devuelve todos los contratos SECOP vinculados a un proyecto BPIN."""
        cfg = DATASETS_SUIFP["proyectos_contratos"]
        where = f"bpin='{bpin}'"
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"]):
            resultados.extend(batch)
        return resultados

    def buscar_por_proveedor(self, nit_o_nombre: str, limite: int = 200) -> list:
        """Busca contratos de inversión por proveedor (NIT o nombre)."""
        cfg = DATASETS_SUIFP["proyectos_contratos"]
        where = (
            f"upper(proveedor) like upper('%{nit_o_nombre}%') "
            f"OR documentoproveedor='{nit_o_nombre}'"
        )
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"], limite=limite):
            resultados.extend(batch)
        return resultados
