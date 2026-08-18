"""
Scraper principal para datos.gov.co
Usa Selenium + API Socrata para extraer licitaciones, procesos y datasets completos
"""

import os
import time
import json
import hashlib
import logging
import requests
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Generator

from ..red import crear_sesion

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.common.exceptions import TimeoutException, NoSuchElementException
    SELENIUM_OK = True
except ImportError:
    SELENIUM_OK = False
    logger = __import__("logging").getLogger(__name__)
    logger.warning("selenium no instalado — modo solo API REST activo")

logger = logging.getLogger(__name__)

BASE_URL = "https://www.datos.gov.co"
API_CATALOG = f"{BASE_URL}/api/catalog/v1"
API_SOCRATA = f"{BASE_URL}/resource"

# Dataset IDs clave de SECOP (licitaciones y contratación pública)
DATASETS_PRIORITARIOS = {
    "secop_i_historico": "jbjy-vk9h",
    "secop_ii_contratos": "jbjy-vk9h",
    "secop_i_procesos": "c97q-5765",
    "contratacion_colombia": "p6dx-8zbt",
}

TERMINOS_BUSQUEDA = [
    "licitaciones",
    "contratacion publica",
    "secop",
    "procesos de compra",
    "adjudicacion",
    "convocatoria",
    "laboratorio forense",
    "peritos",
    "criminalistica",
    "medicina legal",
]


def _build_driver(headless: bool = True):
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--lang=es-CO")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    prefs = {
        "download.default_directory": str(Path("data/raw").resolve()),
        "download.prompt_for_download": False,
        "plugins.always_open_pdf_externally": True,
    }
    opts.add_experimental_option("prefs", prefs)

    # Soporte para Chromium en Docker (ruta diferente a Chrome en Windows)
    chrome_bin = os.environ.get("CHROME_BIN")
    chromedriver_path = os.environ.get("CHROMEDRIVER_PATH")
    if chrome_bin:
        opts.binary_location = chrome_bin
    if chromedriver_path:
        service = Service(executable_path=chromedriver_path)
        driver = webdriver.Chrome(service=service, options=opts)
    else:
        driver = webdriver.Chrome(options=opts)

    driver.execute_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    return driver


def _record_hash(record: dict) -> str:
    """Genera hash único para evitar duplicados."""
    key_fields = {
        k: record.get(k)
        for k in [
            "id", "proceso_de_compra", "referencia_del_contrato",
            "nombre_entidad", "valor_del_contrato", "fecha_de_firma",
        ]
        if record.get(k)
    }
    return hashlib.sha256(json.dumps(key_fields, sort_keys=True).encode()).hexdigest()


class DatosGovScraper:
    """
    Scraper combinado API + Selenium para datos.gov.co.
    Prioriza la API Socrata para velocidad; usa Selenium para páginas
    que requieren interacción o descarga de archivos adjuntos.
    """

    def __init__(self, db_manager, headless: bool = True):
        self.db = db_manager
        self.headless = headless
        self.driver: Optional[webdriver.Chrome] = None
        self.session = crear_sesion("datos_gov")
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; ExtraccionLab/1.0; +forensic-research)",
            "Accept": "application/json",
        })

    # ─── API Socrata ────────────────────────────────────────────────────────────

    def buscar_catalogo(
        self,
        termino: str,
        limit: int = 100,
        offset: int = 0,
        tipo: str = "dataset",
    ) -> dict:
        params = {
            "q": termino,
            "limit": limit,
            "offset": offset,
            "order": "updatedAt DESC",
        }
        if tipo:
            params["only"] = tipo
        resp = self.session.get(API_CATALOG, params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def paginar_catalogo(
        self, termino: str, page_size: int = 100
    ) -> Generator[dict, None, None]:
        """Itera todas las páginas del catálogo para un término."""
        offset = 0
        while True:
            data = self.buscar_catalogo(termino, limit=page_size, offset=offset)
            results = data.get("results", [])
            if not results:
                break
            yield from results
            if len(results) < page_size:
                break
            offset += page_size
            time.sleep(0.5)  # respeto al servidor

    def extraer_dataset_api(
        self, dataset_id: str, where_clause: str = None, limit: int = 50000
    ) -> list[dict]:
        """Descarga registros completos de un dataset via API OData/SoSQL."""
        url = f"{API_SOCRATA}/{dataset_id}.json"
        params = {"$limit": limit, "$order": ":updated_at DESC"}
        if where_clause:
            params["$where"] = where_clause
        all_records = []
        offset = 0
        while True:
            params["$offset"] = offset
            try:
                resp = self.session.get(url, params=params, timeout=60)
                resp.raise_for_status()
                batch = resp.json()
            except Exception as e:
                logger.error(f"Error API dataset {dataset_id} offset={offset}: {e}")
                break
            if not batch:
                break
            all_records.extend(batch)
            if len(batch) < limit:
                break
            offset += limit
            time.sleep(0.3)
        return all_records

    def descargar_exportacion(self, dataset_id: str, formato: str = "csv") -> bytes:
        """Descarga exportación completa en CSV, JSON o XLSX."""
        url = f"{API_SOCRATA}/{dataset_id}.{formato}"
        resp = self.session.get(url, timeout=120)
        resp.raise_for_status()
        return resp.content

    # ─── Selenium ───────────────────────────────────────────────────────────────

    def _iniciar_driver(self):
        if not SELENIUM_OK:
            raise RuntimeError("Selenium no disponible en este entorno — use modo API REST")
        if self.driver is None:
            self.driver = _build_driver(self.headless)
            logger.info("Driver Chrome iniciado")

    def _cerrar_driver(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            self.driver = None

    def buscar_con_selenium(self, termino: str) -> list[dict]:
        """
        Búsqueda interactiva via Selenium cuando la API no cubre el caso.
        Retorna lista de datasets encontrados con sus metadatos.
        """
        self._iniciar_driver()
        results = []
        try:
            url = f"{BASE_URL}/browse?q={requests.utils.quote(termino)}&sortBy=newest"
            self.driver.get(url)
            wait = WebDriverWait(self.driver, 15)

            # Esperar resultados
            wait.until(EC.presence_of_element_located(
                (By.CSS_SELECTOR, ".browse2-result, .result-card")
            ))
            time.sleep(2)

            # Extraer tarjetas de resultado
            cards = self.driver.find_elements(
                By.CSS_SELECTOR, ".browse2-result, .result-card, article"
            )
            for card in cards:
                try:
                    titulo_el = card.find_element(By.CSS_SELECTOR, "h2 a, .browse2-result-name a")
                    titulo = titulo_el.text.strip()
                    url_dataset = titulo_el.get_attribute("href")
                    desc = ""
                    try:
                        desc = card.find_element(
                            By.CSS_SELECTOR, ".browse2-result-description, p"
                        ).text.strip()
                    except NoSuchElementException:
                        pass
                    results.append({
                        "titulo": titulo,
                        "url": url_dataset,
                        "descripcion": desc,
                        "termino_busqueda": termino,
                        "fuente": "datos.gov.co",
                    })
                except NoSuchElementException:
                    continue
        except TimeoutException:
            logger.warning(f"Timeout buscando '{termino}' en Selenium")
        return results

    def extraer_detalle_dataset_selenium(self, url: str) -> dict:
        """Extrae metadatos completos de la página de un dataset."""
        self._iniciar_driver()
        self.driver.get(url)
        wait = WebDriverWait(self.driver, 15)
        data = {"url": url}
        try:
            wait.until(EC.presence_of_element_located((By.TAG_NAME, "h1")))
            time.sleep(1)
            data["titulo"] = self.driver.find_element(By.TAG_NAME, "h1").text.strip()
            # Metadatos del sidebar
            meta_items = self.driver.find_elements(By.CSS_SELECTOR, ".metadata-pair, .sidebar-item")
            for item in meta_items:
                try:
                    label = item.find_element(By.CSS_SELECTOR, "label, dt, strong").text.strip()
                    value = item.find_element(By.CSS_SELECTOR, "span, dd, p").text.strip()
                    data[label.lower().replace(" ", "_")] = value
                except NoSuchElementException:
                    continue
            # Botones de descarga disponibles
            download_btns = self.driver.find_elements(
                By.CSS_SELECTOR, "a[href*='export'], a[href*='.csv'], a[href*='.xlsx']"
            )
            data["formatos_descarga"] = list({
                btn.get_attribute("href") for btn in download_btns
            })
        except TimeoutException:
            logger.warning(f"Timeout extrayendo detalle: {url}")
        return data

    # ─── Orquestación principal ──────────────────────────────────────────────────

    def ejecutar_extraccion_completa(self, keywords: list[str] = None) -> dict:
        """
        Extrae todo el catálogo relevante y datos detallados.
        Evita duplicados usando hash. Registra todo en la base de datos.
        """
        keywords = keywords or TERMINOS_BUSQUEDA
        stats = {
            "inicio": datetime.now(timezone.utc).isoformat(),
            "terminos_procesados": 0,
            "datasets_encontrados": 0,
            "registros_nuevos": 0,
            "registros_duplicados": 0,
            "errores": 0,
        }

        logger.info(f"Iniciando extracción con {len(keywords)} términos")

        for termino in keywords:
            logger.info(f"Procesando término: {termino}")
            try:
                for resultado in self.paginar_catalogo(termino):
                    resource = resultado.get("resource", {})
                    record = {
                        "id_externo": resource.get("id"),
                        "titulo": resource.get("name"),
                        "descripcion": resource.get("description"),
                        "tipo": resource.get("type"),
                        "entidad": resource.get("attribution"),
                        "url_entidad": resource.get("attribution_link"),
                        "fecha_actualizacion": resource.get("data_updated_at"),
                        "fecha_creacion": resource.get("createdAt"),
                        "columnas": json.dumps(resource.get("columns_name", [])),
                        "termino_busqueda": termino,
                        "fuente": "datos.gov.co",
                        "clasificacion": json.dumps(
                            resultado.get("classification", {}).get("categories", [])
                        ),
                        "url_dataset": f"{BASE_URL}/d/{resource.get('id')}",
                        "vistas_total": resource.get("page_views", {}).get("page_views_total", 0),
                        "hash_registro": _record_hash(resource),
                        "fecha_extraccion": datetime.now(timezone.utc).isoformat(),
                    }

                    if self.db.registro_existe(record["hash_registro"]):
                        stats["registros_duplicados"] += 1
                    else:
                        self.db.guardar_dataset(record)
                        stats["registros_nuevos"] += 1
                    stats["datasets_encontrados"] += 1

            except Exception as e:
                logger.error(f"Error procesando término '{termino}': {e}")
                stats["errores"] += 1

            stats["terminos_procesados"] += 1
            time.sleep(1)

        # Extracción profunda de datasets prioritarios
        for nombre, ds_id in DATASETS_PRIORITARIOS.items():
            logger.info(f"Extracción profunda: {nombre} ({ds_id})")
            try:
                registros = self.extraer_dataset_api(ds_id, limit=10000)
                for reg in registros:
                    hash_r = _record_hash(reg)
                    if not self.db.registro_existe(hash_r):
                        self.db.guardar_registro_detalle(
                            dataset_id=ds_id,
                            datos=reg,
                            hash_registro=hash_r,
                            fuente=nombre,
                        )
                        stats["registros_nuevos"] += 1
                    else:
                        stats["registros_duplicados"] += 1
            except Exception as e:
                logger.error(f"Error extracción profunda {nombre}: {e}")
                stats["errores"] += 1

        stats["fin"] = datetime.now(timezone.utc).isoformat()
        self.db.guardar_log_extraccion(stats)
        logger.info(f"Extracción completa: {stats}")
        self._cerrar_driver()
        return stats
