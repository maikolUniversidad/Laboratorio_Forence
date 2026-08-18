"""
Script autónomo de extracción — ejecútalo directamente para extraer sin levantar la API.
Útil para pruebas iniciales o ejecución manual desde terminal.

Uso:
    python extraer_ahora.py
    python extraer_ahora.py --keyword "licitaciones" --keyword "secop"
"""

import argparse
import logging
import sys
from pathlib import Path

# Agregar el directorio raíz al path
sys.path.insert(0, str(Path(__file__).parent))

from app.api.database import DatabaseManager
from app.scrapers.datos_gov_scraper import DatosGovScraper, TERMINOS_BUSQUEDA

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/extraccion.log", encoding="utf-8"),
    ]
)


def main():
    parser = argparse.ArgumentParser(description="Extracción de datos.gov.co")
    parser.add_argument("--keyword", action="append", dest="keywords",
                        help="Término de búsqueda (puede repetirse)")
    parser.add_argument("--no-headless", action="store_true",
                        help="Muestra el navegador Chrome durante la extracción")
    parser.add_argument("--solo-api", action="store_true",
                        help="Usa solo la API Socrata (sin Selenium)")
    args = parser.parse_args()

    keywords = args.keywords or TERMINOS_BUSQUEDA
    headless = not args.no_headless

    print(f"\n{'='*60}")
    print(f"  ExtraccionLab — datos.gov.co")
    print(f"  Términos: {', '.join(keywords[:4])}{'...' if len(keywords) > 4 else ''}")
    print(f"  Modo: {'Headless' if headless else 'Visible'}")
    print(f"{'='*60}\n")

    db = DatabaseManager()
    scraper = DatosGovScraper(db, headless=headless)

    stats = scraper.ejecutar_extraccion_completa(keywords)

    print(f"\n{'='*60}")
    print(f"  Extracción completada")
    print(f"  Datasets encontrados:   {stats['datasets_encontrados']}")
    print(f"  Registros nuevos:       {stats['registros_nuevos']}")
    print(f"  Registros duplicados:   {stats['registros_duplicados']}")
    print(f"  Errores:                {stats['errores']}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
