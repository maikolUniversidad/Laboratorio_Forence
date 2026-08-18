"""
Scraper para el Sistema General de Regalías (SGR) de Colombia.

Fuentes: todos los datos son públicos vía API Socrata de datos.gov.co.

Datasets cubiertos:
  Tier 1 (diario/semanal — fuente primaria):
    mzgh-shtp  DNP-ProyectosSGR            ~35K registros
    g4qj-2p2e  Ejecución Presupuestal SGR  ~5K  (SPGR source)
    e624-d9uy  Situación de Caja Regalías  ~5K
    huta-f6fb  DNP-Liquidación             ~53K

  Tier 2 (trimestral — Contraloría OVCF):
    qkv4-ek54  OVCF-SGR-Ejecución Gastos   435K
    28y9-jj6s  OVCF-SGR-Ejecución Ingresos 347K
    xr2w-9eg2  OVCF-SGR-Programación Gastos 502K
    5ka2-and2  OVCF-SGR-Programación Ingresos 332K

  Tier 3 (mensual — histórico Contraloría):
    wtyw-nhcv  Presupuesto Gastos SGR Histórico
    rr3v-r3jc  Presupuesto Ingresos SGR Histórico

Estrategia deduplicación: SHA-256 del (dataset_id + campo_id).
Para datasets grandes sin timestamp usamos filtro por vigencia actual.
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
FUENTE = "sgr.gov.co"

DATASETS_SGR = {
    # ── Tier 1: DNP / diario-semanal ─────────────────────────────────────────
    "dnp_proyectos_sgr": {
        "id": "mzgh-shtp",
        "nombre": "DNP - Proyectos SGR",
        "descripcion": "Proyectos de inversión financiados con Regalías registrados en SUIFP-SGR",
        "campo_id": "codigobpin",
        "campo_fecha": None,
        "campos_clave": [
            "codigobpin", "nombre", "estado", "valortotal", "sector",
            "codejecutor", "entidadejecutora", "departamento",
            "ejecucionfisica", "ejecucionfinanciera",
            "nomocad", "interventor",
            "proyecto_paz", "proyecto_grupo_etnico", "proyecto_covid",
        ],
        "tier": 1,
    },
    "presupuestal_regalias": {
        "id": "g4qj-2p2e",
        "nombre": "Ejecución Presupuestal de Regalías (SPGR)",
        "descripcion": "Recursos aprobados vs. ejecutados por entidad y fondo — datos del SPGR",
        "campo_id": None,
        "campo_fecha": "vigencia",
        "campos_clave": [
            "vigencia", "codigofondo", "nombrefondo",
            "codigodanedepartamento", "nombredepartamento",
            "codigodaneentidad", "nombreentidad", "nombrebolsaregional",
            "presupuestosgrinversion", "recursosaprobadosasignadosspgr",
            "numeroproyectosaprobados",
        ],
        "tier": 1,
    },
    "situacion_caja_regalias": {
        "id": "e624-d9uy",
        "nombre": "Situación de Caja para Regalías",
        "descripcion": "Posición de caja: recaudo, pagos y saldo disponible por fondo y entidad",
        "campo_id": None,
        "campo_fecha": "vigencia",
        "campos_clave": [
            "vigencia", "codigofondo", "nombrefondo",
            "nombredepartamento", "nombreentidad", "nombrebolsaregional",
            "presupuestosgrinversion", "valorrecaudo",
            "recursosaprobadosasignadosspgr", "porcentajeaprobadoasigna",
            "totalpagado", "saldocaja", "cajadisponibledescontand",
        ],
        "tier": 1,
    },
    "dnp_liquidacion": {
        "id": "huta-f6fb",
        "nombre": "DNP - Liquidación de Regalías",
        "descripcion": "Montos de regalías liquidadas por entidad territorial y tipo de recurso natural",
        "campo_id": None,
        "campo_fecha": "vigencia",
        "campos_clave": [
            "vigencia", "departamento", "municipio",
            "tiporecursonatural", "recursonatural",
            "cantidadextraida", "regaliasliquidadas",
            "periodo", "unidadmedida",
        ],
        "tier": 1,
    },
    # ── Tier 2: Contraloría OVCF — trimestral ────────────────────────────────
    "ovcf_ejecucion_gastos": {
        "id": "qkv4-ek54",
        "nombre": "OVCF-SGR - Ejecución de Gastos",
        "descripcion": "Ejecución de gastos SGR: compromisos, obligaciones y pagos por entidad y cuenta",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "nombre_entidad",
            "cuenta", "nombre_cuenta", "bpin",
            "cod_sector", "nom_sector",
            "cod_programatico_mga", "nom_programatico_mga",
            "cod_fuentes_financiacion", "cod_tipo_recurso",
            "compromisos", "obligaciones", "pagos",
        ],
        "tier": 2,
    },
    "ovcf_ejecucion_ingresos": {
        "id": "28y9-jj6s",
        "nombre": "OVCF-SGR - Ejecución de Ingresos",
        "descripcion": "Ejecución de ingresos SGR por entidad, cuenta y tipo de recurso",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "nombre_entidad",
            "cuenta", "nombre_cuenta", "bpin",
            "cod_tipo_recurso", "cod_terceros", "nom_terceros",
            "cod_politica_publica", "cod_situacion_de_fondos", "recaudo",
        ],
        "tier": 2,
    },
    "ovcf_programacion_gastos": {
        "id": "xr2w-9eg2",
        "nombre": "OVCF-SGR - Programación de Gastos",
        "descripcion": "Programación presupuestal de gastos SGR: apropiación inicial y definitiva",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "bpin", "cuenta",
            "cod_sector", "nom_programatico_mga",
            "apropiacion_inicial", "apropiacion_definitiva",
            "cod_fuentes_financiacion", "cod_tipo_recurso",
            "cod_situacion_de_fondos",
        ],
        "tier": 2,
    },
    "ovcf_programacion_ingresos": {
        "id": "5ka2-and2",
        "nombre": "OVCF-SGR - Programación de Ingresos",
        "descripcion": "Programación presupuestal de ingresos SGR: presupuesto inicial y definitivo",
        "campo_id": None,
        "campo_fecha": "periodo",
        "campos_clave": [
            "periodo", "codigo_entidad", "cuenta", "bpin",
            "cod_tipo_recurso", "cod_situacion_de_fondos",
            "presupuesto_inicial", "presupuesto_definitivo",
        ],
        "tier": 2,
    },
    # ── Tier 3: histórico mensual Contraloría ─────────────────────────────────
    "historico_gastos": {
        "id": "wtyw-nhcv",
        "nombre": "Presupuesto Gastos SGR Histórico",
        "descripcion": "Histórico de presupuesto y ejecución de gastos SGR por entidad y BPIN",
        "campo_id": None,
        "campo_fecha": "ano",
        "campos_clave": [
            "ano", "periodotrimestral", "codigochip", "nombrechip",
            "codigodepartamento", "codigomunicipio", "codigocuenta",
            "codigorecurso", "nombresituacionfondos",
            "valorapropiacioninicial", "valorapropiaciondefinitiva",
            "valorcompromisos", "valorobligaciones", "valorpagos",
            "codigobpinsgr", "nombreproyecto",
        ],
        "tier": 3,
    },
    "historico_ingresos": {
        "id": "rr3v-r3jc",
        "nombre": "Presupuesto Ingresos SGR Histórico",
        "descripcion": "Histórico de presupuesto e ingresos SGR por entidad y BPIN",
        "campo_id": None,
        "campo_fecha": "ano",
        "campos_clave": [
            "ano", "periodotrimestral", "codigochip", "nombrechip",
            "codigodepartamento", "codigomunicipio", "codigocuenta",
            "codigorecurso", "nombresituacionfondos",
            "valorpresupuestoinicial", "valorpresupuestodefinitivo", "valorrecaudo",
            "codigobpinsgr", "nombreproyecto",
        ],
        "tier": 3,
    },
}


def _hash_registro(clave: str, data: dict) -> str:
    """Hash único por dataset + contenido serializado."""
    payload = {"_clave": clave, **{k: data.get(k) for k in sorted(data.keys())}}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class SgrScraper:
    """
    Extrae datos del Sistema General de Regalías (SGR) vía API Socrata de datos.gov.co.
    Cubre desde proyectos DNP hasta ejecución presupuestal Contraloría OVCF.
    """

    def __init__(self, db_manager, app_token: Optional[str] = None):
        self.db = db_manager
        self.session = crear_sesion("sgr")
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
        Extrae un dataset SGR completo con deduplicación por hash.

        Args:
            clave: key en DATASETS_SGR
            limite_registros: 0 = sin límite (todos)
            solo_vigencia: filtrar por año/período (ej: '2024')
        """
        cfg = DATASETS_SGR[clave]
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
                logger.error(f"Error guardando batch SGR {clave}: {e}")
                stats["errores"] += len(batch_insert)
            total_procesados += len(batch_insert)
            if total_procesados % 100_000 < len(batch_insert):
                logger.info(
                    f"  SGR [{clave}] progreso: {total_procesados:,} procesados "
                    f"({stats['nuevos']:,} nuevos, {stats['duplicados']:,} dups)"
                )

        stats["fin"] = datetime.now(timezone.utc).isoformat()
        logger.info(
            f"SGR [{clave}]: {stats['nuevos']} nuevos, "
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
        Extrae todos los datasets SGR según el tier seleccionado.

        Args:
            tiers: lista de tiers a incluir, ej. [1, 2]. None = todos
            limite_por_dataset: 0 = sin límite
            vigencia_actual: filtrar Tier 2/3 por año en curso (reduce volumen)
        """
        tiers_activos = tiers or [1, 2, 3]
        año = str(datetime.now().year)
        resultados = {}

        for clave, cfg in DATASETS_SGR.items():
            if cfg["tier"] not in tiers_activos:
                continue
            # Para Tier 2 y 3 (grandes), filtrar solo vigencia actual por defecto
            vig = None
            if vigencia_actual and cfg["tier"] >= 2 and cfg.get("campo_fecha"):
                vig = año
            try:
                stats = self.extraer_dataset(clave, limite_registros=limite_por_dataset, solo_vigencia=vig)
                resultados[clave] = stats
            except Exception as e:
                logger.error(f"Error extrayendo dataset SGR '{clave}': {e}")
                resultados[clave] = {"error": str(e)}

        total_nuevos = sum(r.get("nuevos", 0) for r in resultados.values())
        logger.info(f"SGR extracción completa — total nuevos: {total_nuevos}")
        return resultados

    # ── Búsqueda por entidad ──────────────────────────────────────────────────

    def buscar_proyectos_entidad(self, entidad: str, limite: int = 100) -> list:
        """Busca proyectos SGR de una entidad específica."""
        cfg = DATASETS_SGR["dnp_proyectos_sgr"]
        where = f"upper(entidadejecutora) like upper('%{entidad}%')"
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"], limite=limite):
            resultados.extend(batch)
        return resultados

    def buscar_proyectos_bpin(self, bpin: str) -> list:
        """Busca un proyecto SGR por su código BPIN."""
        cfg = DATASETS_SGR["dnp_proyectos_sgr"]
        where = f"codigobpin='{bpin}'"
        resultados = []
        for batch in self._paginar(cfg["id"], where=where, select=cfg["campos_clave"]):
            resultados.extend(batch)
        return resultados
