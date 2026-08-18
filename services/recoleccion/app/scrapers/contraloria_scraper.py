"""
Scraper para la Contraloría General de la República de Colombia.
Fuentes disponibles:
  1. Portal de Transparencia y Acceso a la Información: datos.gov.co datasets
  2. SIRECI (Sistema de Rendición de Cuentas): descarga masiva CSV/XLSX
  3. Informes de gestión y auditorías (descarga directa PDF)

La Contraloría no tiene API pública — los datos se obtienen vía:
  a) datasets ya publicados en datos.gov.co con origen CGR
  b) formularios de descarga masiva con requests HTTP
  c) Selenium para páginas con JS obligatorio
"""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Optional

import requests

from ..red import crear_sesion

logger = logging.getLogger(__name__)

# Datasets de la CGR publicados en datos.gov.co (API Socrata disponible)
DATASETS_CGR = {
    "cgr_hallazgos": {
        "id": "uc56-4b7c",
        "nombre": "Contraloría - Hallazgos de Auditoría",
        "descripcion": "Hallazgos fiscales, disciplinarios y penales de auditorías",
        "campos": ["entidad", "vigencia", "tipo_hallazgo", "cuantia", "descripcion"],
    },
    "cgr_sanciones": {
        "id": "tdax-4xfd",
        "nombre": "Contraloría - Sanciones y Multas",
        "descripcion": "Procesos de responsabilidad fiscal con fallo",
        "campos": ["entidad", "sancionado", "valor_fallo", "fecha_fallo", "estado"],
    },
}

# URLs de portales alternativos con datos CGR
URLS_ALTERNATIVAS = {
    "transparencia_cgr": "https://www.contraloria.gov.co/web/cgr/transparencia-y-acceso-a-informacion",
    "cuentas_cgr": "https://www.contraloria.gov.co/web/cgr/rendicion-de-cuentas",
}

# Términos para buscar datos CGR en el catálogo de datos.gov.co
TERMINOS_CGR = [
    "contraloría general",
    "hallazgos fiscales",
    "responsabilidad fiscal",
    "auditoría CGR",
    "rendición de cuentas contraloría",
]


class ContraloriaScraper:
    """
    Extrae datos de la Contraloría General de la República.
    Estrategia primaria: buscar datasets CGR en datos.gov.co (API disponible).
    Estrategia secundaria: descargar reportes CSV/XLSX del portal CGR cuando esté disponible.
    """

    def __init__(self, db_manager):
        self.db = db_manager
        self.session = crear_sesion("contraloria")
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; ExtraccionLab/1.0; investigacion-forense)",
            "Accept": "application/json, text/html, */*",
        })
        self.socrata_base = "https://www.datos.gov.co/resource"
        self.catalogo_base = "https://www.datos.gov.co/api/catalog/v1"
        self.datos_dir = Path("data/raw/contraloria")
        self.datos_dir.mkdir(parents=True, exist_ok=True)

    # ─── Búsqueda en catálogo de datos.gov.co ──────────────────────────────────

    def buscar_datasets_cgr(self) -> list:
        """
        Busca en datos.gov.co todos los datasets publicados por la CGR.
        Retorna lista de dataset IDs y metadatos.
        """
        encontrados = []
        vistos = set()
        for termino in TERMINOS_CGR:
            try:
                params = {
                    "q": termino,
                    "limit": 100,
                    "only": "dataset",
                }
                resp = self.session.get(self.catalogo_base, params=params, timeout=30)
                resp.raise_for_status()
                data = resp.json()
                for resultado in data.get("results", []):
                    resource = resultado.get("resource", {})
                    ds_id = resource.get("id")
                    attribution = (resource.get("attribution") or "").lower()
                    if ds_id and ds_id not in vistos and (
                        "contralor" in attribution or "contralor" in termino
                    ):
                        vistos.add(ds_id)
                        encontrados.append({
                            "id": ds_id,
                            "nombre": resource.get("name"),
                            "entidad": resource.get("attribution"),
                            "descripcion": resource.get("description"),
                            "fecha_actualizacion": resource.get("data_updated_at"),
                            "termino_busqueda": termino,
                        })
                time.sleep(0.5)
            except Exception as e:
                logger.error(f"Error buscando CGR con '{termino}': {e}")
        logger.info(f"CGR datasets encontrados: {len(encontrados)}")
        return encontrados

    # ─── Extracción vía API Socrata ────────────────────────────────────────────

    def extraer_dataset_socrata(self, dataset_id: str, nombre: str = "", limit: int = 50000) -> dict:
        """Descarga un dataset CGR completo de datos.gov.co."""
        url = f"{self.socrata_base}/{dataset_id}.json"
        stats = {"nuevos": 0, "duplicados": 0, "errores": 0}
        offset = 0
        page_size = min(limit, 10000)
        while True:
            params = {"$limit": page_size, "$offset": offset, "$order": ":id"}
            try:
                resp = self.session.get(url, params=params, timeout=60)
                resp.raise_for_status()
                batch = resp.json()
            except Exception as e:
                logger.error(f"Error extrayendo {dataset_id} offset={offset}: {e}")
                break
            if not batch:
                break
            batch_insert = []
            for reg in batch:
                reg["_dataset_id"] = dataset_id
                reg["_fuente"] = "contraloria.gov.co"
                reg["_nombre_dataset"] = nombre
                h = hashlib.sha256(
                    json.dumps({dataset_id: reg}, sort_keys=True).encode()
                ).hexdigest()
                batch_insert.append({"_dataset_id": dataset_id, "_datos": reg, "_hash": h})
            try:
                nuevos, dups = self.db.guardar_registros_batch(batch_insert, "contraloria.gov.co")
                stats["nuevos"] += nuevos
                stats["duplicados"] += dups
            except Exception as e:
                logger.error(f"Error guardando batch Contraloría {dataset_id}: {e}")
                stats["errores"] += len(batch_insert)
            if len(batch) < page_size:
                break
            offset += page_size
            time.sleep(0.4)
        return stats

    # ─── Descarga directa de reportes CSV/XLSX ────────────────────────────────

    def descargar_reporte_csv(self, url: str, nombre_archivo: str) -> Optional[Path]:
        """
        Intenta descargar un reporte CSV/XLSX del portal CGR.
        Retorna el path al archivo guardado, o None si falla.
        """
        try:
            resp = self.session.get(url, timeout=120, stream=True)
            resp.raise_for_status()
            dest = self.datos_dir / nombre_archivo
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            logger.info(f"Descargado: {dest} ({dest.stat().st_size} bytes)")
            return dest
        except Exception as e:
            logger.warning(f"No se pudo descargar {url}: {e}")
            return None

    def procesar_csv_descargado(self, csv_path: Path, fuente_nombre: str) -> dict:
        """Lee un CSV descargado y guarda registros en la BD."""
        import csv
        stats = {"nuevos": 0, "duplicados": 0, "errores": 0}
        try:
            with open(csv_path, encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    row["_fuente"] = "contraloria.gov.co"
                    row["_archivo"] = csv_path.name
                    h = hashlib.sha256(
                        json.dumps(dict(row), sort_keys=True).encode()
                    ).hexdigest()
                    if self.db.registro_existe(h):
                        stats["duplicados"] += 1
                    else:
                        try:
                            self.db.guardar_registro_detalle(
                                dataset_id=fuente_nombre,
                                datos=dict(row),
                                hash_registro=h,
                                fuente="contraloria.gov.co",
                            )
                            stats["nuevos"] += 1
                        except Exception as e:
                            logger.error(f"Error guardando CSV row: {e}")
                            stats["errores"] += 1
        except Exception as e:
            logger.error(f"Error procesando CSV {csv_path}: {e}")
        return stats

    # ─── Extracción completa ──────────────────────────────────────────────────

    def ejecutar_extraccion_completa(self) -> dict:
        totales = {"nuevos": 0, "duplicados": 0, "errores": 0, "datasets": 0}

        # Paso 1: Datasets conocidos con IDs fijos
        for clave, cfg in DATASETS_CGR.items():
            logger.info(f"Extrayendo dataset CGR: {cfg['nombre']}")
            try:
                stats = self.extraer_dataset_socrata(cfg["id"], nombre=cfg["nombre"])
                totales["nuevos"] += stats["nuevos"]
                totales["duplicados"] += stats["duplicados"]
                totales["errores"] += stats["errores"]
                totales["datasets"] += 1
            except Exception as e:
                logger.error(f"Error dataset {clave}: {e}")
                totales["errores"] += 1

        # Paso 2: Descubrimiento dinámico en el catálogo
        datasets_encontrados = self.buscar_datasets_cgr()
        ids_conocidos = {cfg["id"] for cfg in DATASETS_CGR.values()}
        for ds in datasets_encontrados:
            if ds["id"] in ids_conocidos:
                continue
            logger.info(f"Extrayendo dataset dinámico: {ds['nombre']}")
            try:
                stats = self.extraer_dataset_socrata(ds["id"], nombre=ds["nombre"], limit=20000)
                totales["nuevos"] += stats["nuevos"]
                totales["duplicados"] += stats["duplicados"]
                totales["errores"] += stats["errores"]
                totales["datasets"] += 1
                ids_conocidos.add(ds["id"])
            except Exception as e:
                logger.error(f"Error dataset dinámico {ds['id']}: {e}")
                totales["errores"] += 1

        self.db.guardar_log_extraccion({
            "inicio": datetime.now(timezone.utc).isoformat(),
            "fin": datetime.now(timezone.utc).isoformat(),
            "terminos_procesados": len(TERMINOS_CGR),
            "datasets_encontrados": totales["datasets"],
            "registros_nuevos": totales["nuevos"],
            "registros_duplicados": totales["duplicados"],
            "errores": totales["errores"],
        })
        return totales
