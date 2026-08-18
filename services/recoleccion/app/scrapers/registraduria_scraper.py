"""
Scraper para la Registraduría Nacional del Estado Civil de Colombia.
La Registraduría bloquea scrapers automatizados (403 Forbidden) en su portal web.
Fuentes accesibles:
  1. datos.gov.co — datasets publicados por la RNEC (API Socrata)
  2. Archivos Excel/CSV de resultados electorales en datos.gov.co
  3. Portal de transparencia con archivos de descarga directa
"""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests

from ..red import crear_sesion

logger = logging.getLogger(__name__)

# Datasets RNEC en datos.gov.co (Registraduría Nacional)
DATASETS_RNEC = {
    "rnec_cedulas": {
        "id": "3amu-bvgx",
        "nombre": "Registraduría - Cédulas de Ciudadanía Expedidas",
        "descripcion": "Estadísticas de documentos expedidos por departamento",
    },
    "rnec_electoral": {
        "id": "89c7-4vc5",
        "nombre": "Registraduría - Resultados Electorales",
        "descripcion": "Resultados de elecciones colombianas por municipio/candidato",
    },
    "rnec_censo": {
        "id": "7gkb-2w5t",
        "nombre": "Registraduría - Censo Electoral",
        "descripcion": "Potencial votante por municipio y departamento",
    },
}

# Términos de búsqueda en catálogo datos.gov.co
TERMINOS_RNEC = [
    "registraduría nacional",
    "resultados electorales",
    "cédula ciudadanía",
    "censo electoral",
    "inscripciones candidatos",
    "RNEC",
]

# URLs de descarga directa de archivos Excel/CSV (cuando estén disponibles)
ARCHIVOS_DESCARGA = [
    # Estos archivos son de acceso público sin bloqueo (a diferencia del portal HTML)
]


class RegistraduriaScraper:
    """
    Extrae datos de la Registraduría Nacional vía:
    1. API Socrata de datos.gov.co (prioridad — sin bloqueo)
    2. Descarga directa de archivos Excel/CSV
    3. Búsqueda dinámica en catálogo datos.gov.co
    """

    def __init__(self, db_manager):
        self.db = db_manager
        self.session = crear_sesion("registraduria")
        self.session.headers.update({
            # Header de navegador real para evitar 403 en descargas directas
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/html, application/vnd.ms-excel, */*",
            "Accept-Language": "es-CO,es;q=0.9",
            "Referer": "https://www.datos.gov.co/",
        })
        self.socrata_base = "https://www.datos.gov.co/resource"
        self.catalogo_base = "https://www.datos.gov.co/api/catalog/v1"
        self.datos_dir = Path("data/raw/registraduria")
        self.datos_dir.mkdir(parents=True, exist_ok=True)

    # ─── API Socrata (datos.gov.co) ────────────────────────────────────────────

    def extraer_dataset_socrata(self, dataset_id: str, nombre: str = "", limit: int = 100000) -> dict:
        url = f"{self.socrata_base}/{dataset_id}.json"
        stats = {"nuevos": 0, "duplicados": 0, "errores": 0}
        offset = 0
        page_size = 10000
        while True:
            params = {"$limit": page_size, "$offset": offset, "$order": ":id"}
            try:
                resp = self.session.get(url, params=params, timeout=60)
                resp.raise_for_status()
                batch = resp.json()
            except requests.HTTPError as e:
                if e.response.status_code == 404:
                    logger.warning(f"Dataset {dataset_id} no encontrado (404) — omitiendo")
                else:
                    logger.error(f"HTTP error {dataset_id}: {e}")
                break
            except Exception as e:
                logger.error(f"Error extrayendo {dataset_id}: {e}")
                break
            if not batch:
                break
            batch_insert = []
            for reg in batch:
                reg["_dataset_id"] = dataset_id
                reg["_fuente"] = "registraduria.gov.co"
                reg["_nombre_dataset"] = nombre
                h = hashlib.sha256(
                    json.dumps({dataset_id: reg}, sort_keys=True).encode()
                ).hexdigest()
                batch_insert.append({"_dataset_id": dataset_id, "_datos": reg, "_hash": h})
            try:
                nuevos, dups = self.db.guardar_registros_batch(batch_insert, "registraduria.gov.co")
                stats["nuevos"] += nuevos
                stats["duplicados"] += dups
            except Exception as e:
                logger.error(f"Error guardando batch RNEC {dataset_id}: {e}")
                stats["errores"] += len(batch_insert)
            if len(batch) < page_size:
                break
            offset += page_size
            time.sleep(0.4)
        return stats

    # ─── Descubrimiento dinámico en catálogo ──────────────────────────────────

    def buscar_datasets_rnec(self) -> list:
        """Busca en datos.gov.co todos los datasets publicados por la RNEC."""
        encontrados = []
        vistos = set()
        for termino in TERMINOS_RNEC:
            try:
                params = {"q": termino, "limit": 100, "only": "dataset"}
                resp = self.session.get(self.catalogo_base, params=params, timeout=30)
                resp.raise_for_status()
                data = resp.json()
                for resultado in data.get("results", []):
                    resource = resultado.get("resource", {})
                    ds_id = resource.get("id")
                    attribution = (resource.get("attribution") or "").lower()
                    if ds_id and ds_id not in vistos and (
                        "registradur" in attribution or "rnec" in attribution
                    ):
                        vistos.add(ds_id)
                        encontrados.append({
                            "id": ds_id,
                            "nombre": resource.get("name"),
                            "entidad": resource.get("attribution"),
                            "descripcion": resource.get("description"),
                            "fecha_actualizacion": resource.get("data_updated_at"),
                        })
                time.sleep(0.5)
            except Exception as e:
                logger.error(f"Error buscando RNEC con '{termino}': {e}")
        logger.info(f"RNEC datasets encontrados: {len(encontrados)}")
        return encontrados

    # ─── Descarga de archivos Excel ───────────────────────────────────────────

    def descargar_excel(self, url: str, nombre_archivo: str) -> Optional[Path]:
        """Descarga un archivo Excel del portal RNEC o datos.gov.co."""
        try:
            resp = self.session.get(url, timeout=120, stream=True)
            resp.raise_for_status()
            dest = self.datos_dir / nombre_archivo
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            logger.info(f"Excel descargado: {dest}")
            return dest
        except Exception as e:
            logger.warning(f"No se pudo descargar Excel {url}: {e}")
            return None

    def procesar_excel(self, excel_path: Path, nombre_fuente: str) -> dict:
        """Procesa un Excel descargado e ingresa los registros a la BD."""
        try:
            import openpyxl
            wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
            stats = {"nuevos": 0, "duplicados": 0, "errores": 0}
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows = list(ws.iter_rows(values_only=True))
                if not rows:
                    continue
                headers = [str(h).strip() if h else f"col_{i}" for i, h in enumerate(rows[0])]
                batch_insert = []
                for row in rows[1:]:
                    if not any(row):
                        continue
                    reg = {headers[i]: str(v) if v is not None else None for i, v in enumerate(row)}
                    reg["_fuente"] = "registraduria.gov.co"
                    reg["_hoja"] = sheet_name
                    reg["_archivo"] = excel_path.name
                    h = hashlib.sha256(json.dumps(reg, sort_keys=True).encode()).hexdigest()
                    batch_insert.append({"_dataset_id": nombre_fuente, "_datos": reg, "_hash": h})
                try:
                    nuevos, dups = self.db.guardar_registros_batch(batch_insert, "registraduria.gov.co")
                    stats["nuevos"] += nuevos
                    stats["duplicados"] += dups
                except Exception as e:
                    logger.error(f"Error guardando batch Excel RNEC {excel_path.name}: {e}")
                    stats["errores"] += len(batch_insert)
            return stats
        except Exception as e:
            logger.error(f"Error procesando Excel RNEC {excel_path}: {e}")
            return {"nuevos": 0, "duplicados": 0, "errores": 1}

    # ─── Exportación CSV desde API Socrata ────────────────────────────────────

    def exportar_csv_socrata(self, dataset_id: str) -> Optional[Path]:
        """Descarga la exportación CSV completa de un dataset Socrata."""
        url = f"{self.socrata_base}/{dataset_id}.csv"
        dest = self.datos_dir / f"{dataset_id}_export.csv"
        try:
            resp = self.session.get(url, timeout=300, stream=True)
            resp.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=32768):
                    f.write(chunk)
            logger.info(f"CSV exportado: {dest} ({dest.stat().st_size:,} bytes)")
            return dest
        except Exception as e:
            logger.warning(f"Error exportando CSV {dataset_id}: {e}")
            return None

    # ─── Extracción completa ──────────────────────────────────────────────────

    def ejecutar_extraccion_completa(self) -> dict:
        totales = {"nuevos": 0, "duplicados": 0, "errores": 0, "datasets": 0}

        # Datasets RNEC conocidos
        for clave, cfg in DATASETS_RNEC.items():
            logger.info(f"Extrayendo RNEC: {cfg['nombre']}")
            try:
                stats = self.extraer_dataset_socrata(cfg["id"], nombre=cfg["nombre"])
                totales["nuevos"] += stats["nuevos"]
                totales["duplicados"] += stats["duplicados"]
                totales["errores"] += stats["errores"]
                totales["datasets"] += 1
            except Exception as e:
                logger.error(f"Error dataset RNEC {clave}: {e}")
                totales["errores"] += 1

        # Búsqueda dinámica de más datasets RNEC
        datasets_dinamicos = self.buscar_datasets_rnec()
        ids_conocidos = {cfg["id"] for cfg in DATASETS_RNEC.values()}
        for ds in datasets_dinamicos:
            if ds["id"] in ids_conocidos:
                continue
            logger.info(f"Dataset RNEC dinámico: {ds['nombre']}")
            try:
                stats = self.extraer_dataset_socrata(ds["id"], nombre=ds["nombre"], limit=50000)
                totales["nuevos"] += stats["nuevos"]
                totales["duplicados"] += stats["duplicados"]
                totales["errores"] += stats["errores"]
                totales["datasets"] += 1
                ids_conocidos.add(ds["id"])
            except Exception as e:
                logger.error(f"Error dataset dinámico RNEC {ds['id']}: {e}")
                totales["errores"] += 1

        self.db.guardar_log_extraccion({
            "inicio": datetime.now(timezone.utc).isoformat(),
            "fin": datetime.now(timezone.utc).isoformat(),
            "terminos_procesados": len(TERMINOS_RNEC),
            "datasets_encontrados": totales["datasets"],
            "registros_nuevos": totales["nuevos"],
            "registros_duplicados": totales["duplicados"],
            "errores": totales["errores"],
        })
        return totales
