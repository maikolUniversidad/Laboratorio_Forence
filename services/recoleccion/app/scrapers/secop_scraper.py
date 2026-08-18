"""
Scraper dedicado para SECOP I y SECOP II vía API Socrata de datos.gov.co.
SECOP = Sistema Electrónico de Contratación Pública de Colombia.

Fuentes principales:
  - SECOP II Procesos:    datos.gov.co/resource/p6dx-8zbt.json  (~8.7M registros)
  - SECOP II Contratos:   datos.gov.co/resource/jbjy-vk9h.json  (contratos firmados)
  - SECOP I Histórico:    datos.gov.co/resource/c97q-5765.json
  - SECOP I Procesos:     datos.gov.co/resource/rpmr-utcd.json

Estrategia: paginación $limit/$offset, filtros por fecha para extracciones incrementales.
"""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Optional, Generator

import requests

from ..red import crear_sesion

logger = logging.getLogger(__name__)

DATASETS_SECOP = {
    "secop2_procesos": {
        "id": "p6dx-8zbt",
        "nombre": "SECOP II - Procesos de Contratación",
        "fuente": "colombiacompra.gov.co",
        "campos_clave": [
            "id_del_proceso", "entidad", "nit_entidad",
            "modalidad_de_contratacion", "estado_del_procedimiento",
            "precio_base", "valor_total_adjudicacion",
            "adjudicado", "nombre_del_proveedor",
            "fecha_de_publicacion_del", "urlproceso",
            "descripci_n_del_procedimiento", "nombre_del_procedimiento",
            "tipo_de_contrato", "departamento_entidad", "ciudad_entidad",
        ],
        "campo_fecha": "fecha_de_publicacion_del",
        "campo_id": "id_del_proceso",
    },
    "secop2_contratos": {
        "id": "jbjy-vk9h",
        "nombre": "SECOP II - Contratos Electrónicos",
        "fuente": "colombiacompra.gov.co",
        "campos_clave": [
            "id_contrato", "nombre_entidad", "nit_entidad",
            "estado_contrato", "valor_del_contrato",
            "proveedor_adjudicado", "documento_proveedor",
            "fecha_de_firma", "fecha_de_inicio_del_contrato",
            "fecha_de_fin_del_contrato", "objeto_del_contrato",
            "modalidad_de_contratacion", "urlproceso",
            "departamento", "ciudad",
        ],
        "campo_fecha": "fecha_de_firma",
        "campo_id": "id_contrato",
    },
    "secop1_historico": {
        "id": "c97q-5765",
        "nombre": "SECOP I - Procesos Históricos",
        "fuente": "colombiacompra.gov.co",
        "campos_clave": [
            "uid", "nombre_entidad", "nit_entidad",
            "proceso", "modalidad_de_contratacion",
            "objeto_a_contratar", "estado_proceso",
            "valor_proceso", "fecha_de_publicacion",
            "url_proceso",
        ],
        "campo_fecha": "fecha_de_publicacion",
        "campo_id": "uid",
    },
}

# Palabras clave de interés forense/laboratorio
FILTROS_FORENSE = [
    "laboratorio",
    "forense",
    "criminalística",
    "peritos",
    "medicina legal",
    "Instituto Nacional de Medicina Legal",
    "INMLCF",
    "Fiscalía",
    "CTI",
]


def _hash_registro(data: dict, campo_id: str) -> str:
    key = {campo_id: data.get(campo_id), "_src": data.get("__fuente")}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


class SecopScraper:
    """
    Extrae datos de SECOP I y II directamente de la API Socrata de datos.gov.co.
    Soporta extracción completa e incremental (solo registros nuevos desde fecha).
    """

    def __init__(self, db_manager, app_token: Optional[str] = None):
        self.db = db_manager
        self.session = crear_sesion("secop")
        headers = {"Accept": "application/json"}
        if app_token:
            headers["X-App-Token"] = app_token
        self.session.headers.update(headers)
        self.base_url = "https://www.datos.gov.co/resource"

    # ─── Paginación API Socrata ──────────────────────────────────────────────────

    def _paginar(
        self,
        dataset_id: str,
        where_clause: str = None,
        select_cols: list = None,
        page_size: int = 10000,
    ) -> Generator[list, None, None]:
        """Genera páginas de registros con paginación $limit/$offset."""
        url = f"{self.base_url}/{dataset_id}.json"
        offset = 0
        while True:
            params = {
                "$limit": page_size,
                "$offset": offset,
                "$order": ":id",
            }
            if where_clause:
                params["$where"] = where_clause
            if select_cols:
                params["$select"] = ", ".join(select_cols)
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
            if len(batch) < page_size:
                break
            offset += page_size
            time.sleep(0.4)

    def _total_registros(self, dataset_id: str) -> int:
        url = f"{self.base_url}/{dataset_id}.json"
        try:
            r = self.session.get(url, params={"$select": "count(*)"}, timeout=30)
            data = r.json()
            return int(data[0].get("count", 0))
        except Exception:
            return -1

    # ─── Extracción por dataset ──────────────────────────────────────────────────

    def extraer_dataset(
        self,
        clave: str,
        solo_desde: Optional[datetime] = None,
        solo_forense: bool = False,
        limite_registros: int = 0,
    ) -> dict:
        """
        Extrae un dataset SECOP completo o incremental.

        Args:
            clave: key en DATASETS_SECOP ('secop2_procesos', etc.)
            solo_desde: solo registros nuevos desde esta fecha (incremental)
            solo_forense: filtra solo registros relacionados con forense/lab
            limite_registros: 0 = sin límite
        """
        cfg = DATASETS_SECOP[clave]
        ds_id = cfg["id"]
        campo_fecha = cfg["campo_fecha"]
        campo_id = cfg["campo_id"]

        # Construir filtro WHERE de Socrata
        where_parts = []
        if solo_desde:
            fecha_str = solo_desde.strftime("%Y-%m-%dT%H:%M:%S")
            where_parts.append(f"{campo_fecha} > '{fecha_str}'")
        if solo_forense:
            terminos = " OR ".join(
                f"upper(objeto_a_contratar) like upper('%{t}%')" for t in FILTROS_FORENSE[:4]
            )
            where_parts.append(f"({terminos})")
        where = " AND ".join(where_parts) if where_parts else None

        stats = {
            "dataset": clave,
            "nuevos": 0,
            "duplicados": 0,
            "errores": 0,
            "inicio": datetime.now(timezone.utc).isoformat(),
        }

        logger.info(f"SECOP extracción: {cfg['nombre']} — filtro: {where or 'ninguno'}")
        total_procesados = 0

        for page in self._paginar(ds_id, where_clause=where, select_cols=cfg["campos_clave"]):
            batch_insert = []
            for reg in page:
                reg["__fuente"] = clave
                reg["__dataset_id"] = ds_id
                h = _hash_registro(reg, campo_id)
                batch_insert.append({"_dataset_id": ds_id, "_datos": reg, "_hash": h})
                total_procesados += 1
                if limite_registros and total_procesados >= limite_registros:
                    break
            try:
                nuevos, dups = self.db.guardar_registros_batch(batch_insert, cfg["fuente"])
                stats["nuevos"] += nuevos
                stats["duplicados"] += dups
            except Exception as e:
                logger.error(f"Error guardando batch SECOP {clave}: {e}")
                stats["errores"] += len(batch_insert)
            if limite_registros and total_procesados >= limite_registros:
                break

        stats["fin"] = datetime.now(timezone.utc).isoformat()
        stats["total_procesados"] = total_procesados
        logger.info(f"SECOP completado: {stats}")
        return stats

    # ─── Búsqueda puntual ───────────────────────────────────────────────────────

    def buscar_por_entidad(self, nombre_entidad: str, dataset_clave: str = "secop2_contratos") -> list:
        """Busca contratos de una entidad específica."""
        cfg = DATASETS_SECOP[dataset_clave]
        where = f"upper(nombre_entidad) like upper('%{nombre_entidad}%')"
        resultados = []
        for batch in self._paginar(cfg["id"], where_clause=where, page_size=1000):
            resultados.extend(batch)
            if len(resultados) >= 5000:
                break
        return resultados

    def buscar_forense_reciente(self, dias: int = 90) -> list:
        """Retorna licitaciones forenses de los últimos N días en SECOP II."""
        desde = datetime.now(timezone.utc) - timedelta(days=dias)
        resultados = []
        for clave in ["secop2_procesos", "secop2_contratos"]:
            cfg = DATASETS_SECOP[clave]
            campo_fecha = cfg["campo_fecha"]
            fecha_str = desde.strftime("%Y-%m-%dT%H:%M:%S")
            terminos_or = " OR ".join(
                f"upper(descripcion_del_procedimiento) like upper('%{t}%')"
                if clave == "secop2_procesos"
                else f"upper(objeto_del_contrato) like upper('%{t}%')"
                for t in FILTROS_FORENSE
            )
            where = f"{campo_fecha} > '{fecha_str}' AND ({terminos_or})"
            try:
                for batch in self._paginar(cfg["id"], where_clause=where, page_size=1000):
                    for rec in batch:
                        rec["_tipo"] = clave
                    resultados.extend(batch)
                    if len(resultados) > 2000:
                        break
            except Exception as e:
                logger.error(f"Error búsqueda forense {clave}: {e}")
        return resultados

    # ─── Extracción completa ─────────────────────────────────────────────────────

    def ejecutar_extraccion_completa(
        self,
        incremental: bool = True,
        solo_forense: bool = False,
        limite_por_dataset: int = 50000,
    ) -> dict:
        """
        Extrae todos los datasets SECOP.
        incremental=True: solo registros nuevos desde la última extracción.
        """
        desde = None
        if incremental:
            # Buscar la fecha del registro más reciente guardado
            from ..api.database import get_connection
            with get_connection() as conn:
                row = conn.execute(
                    "SELECT MAX(fecha_extraccion) FROM registros_detalle WHERE fuente='colombiacompra.gov.co'"
                ).fetchone()
                if row and row[0]:
                    try:
                        desde = datetime.fromisoformat(row[0].replace("Z", "+00:00"))
                        desde = desde - timedelta(hours=6)  # margen de seguridad
                        logger.info(f"Extracción incremental desde: {desde}")
                    except Exception:
                        desde = None

        totales = {"datasets_procesados": 0, "nuevos": 0, "duplicados": 0, "errores": 0}
        for clave in DATASETS_SECOP:
            try:
                stats = self.extraer_dataset(
                    clave,
                    solo_desde=desde,
                    solo_forense=solo_forense,
                    limite_registros=limite_por_dataset,
                )
                totales["nuevos"] += stats["nuevos"]
                totales["duplicados"] += stats["duplicados"]
                totales["errores"] += stats["errores"]
                totales["datasets_procesados"] += 1
            except Exception as e:
                logger.error(f"Error dataset {clave}: {e}")
                totales["errores"] += 1

        self.db.guardar_log_extraccion({
            "inicio": datetime.now(timezone.utc).isoformat(),
            "fin": datetime.now(timezone.utc).isoformat(),
            "terminos_procesados": len(DATASETS_SECOP),
            "datasets_encontrados": totales["datasets_procesados"],
            "registros_nuevos": totales["nuevos"],
            "registros_duplicados": totales["duplicados"],
            "errores": totales["errores"],
        })
        return totales
