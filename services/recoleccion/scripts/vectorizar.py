"""
Script Windows para vectorizacion con Docling + sentence-transformers.
Ejecutar desde la raiz del proyecto con el venv activo:

    venv\\Scripts\\python vectorizar_ahora.py
    venv\\Scripts\\python vectorizar_ahora.py --fuente colombiacompra.gov.co
    venv\\Scripts\\python vectorizar_ahora.py --registros 2000 --archivos 100
    venv\\Scripts\\python vectorizar_ahora.py --query "laboratorio forense bogota"
    venv\\Scripts\\python vectorizar_ahora.py --url https://url-proceso-secop/...
"""
# Bypass SSL en httpx + stdlib — ANTES de cualquier otro import
# La verificacion TLS se dejo activa a proposito.
#
# Aqui habia un parche global -ssl._create_default_https_context y
# httpx.Client.__init__ reescritos con verify=False- colocado antes que
# cualquier otro import, de modo que todo lo cargado despues heredaba conexiones
# sin verificar. Si un portal tiene la cadena rota, se amplia el almacen de
# confianza con RECOLECCION_CA_EXTRA (ver app/red.py); no se desactiva.
import os

import argparse
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vectorizar_ahora")


def main():
    parser = argparse.ArgumentParser(description="Vectorización Docling — ExtraccionLab")
    parser.add_argument("--registros", type=int, default=500, help="Máx. registros a vectorizar")
    parser.add_argument("--archivos", type=int, default=50, help="Máx. archivos adjuntos")
    parser.add_argument("--fuente", default=None, help="Filtrar por fuente (ej: colombiacompra.gov.co)")
    parser.add_argument("--query", default=None, help="Búsqueda semántica de prueba tras vectorizar")
    parser.add_argument("--top-k", type=int, default=5, help="Resultados de búsqueda semántica")
    parser.add_argument("--url", default=None, help="Indexar directamente una URL de proceso SECOP")
    parser.add_argument("--ocr", action="store_true", help="Activar OCR para PDFs escaneados (más lento)")
    args = parser.parse_args()

    # Importar DB y pipeline
    try:
        from app.api.database import DatabaseManager
        from app.vectorizer.docling_pipeline import DoclingVectorizador
    except ImportError as e:
        logger.error(f"Importación fallida: {e}")
        logger.error("Asegúrate de ejecutar desde la raíz del proyecto con el venv activo.")
        sys.exit(1)

    db = DatabaseManager()
    logger.info("Inicializando DoclingVectorizador (carga modelos por primera vez puede tomar ~30s)...")

    try:
        vec = DoclingVectorizador(db)
    except Exception as e:
        logger.error(f"Error iniciando vectorizador: {e}")
        sys.exit(1)

    # Modo: indexar URL directa
    if args.url:
        logger.info(f"Indexando URL: {args.url}")
        n = vec.indexar_url_proceso(args.url, origen_id=0, metadatos={"url_manual": True})
        logger.info(f"Chunks generados desde URL: {n}")
        return

    # Modo: vectorización completa
    logger.info(f"Vectorizando — registros: {args.registros}, archivos: {args.archivos}, fuente: {args.fuente or 'todas'}")
    vacio = {"procesados": 0, "chunks_generados": 0, "errores": 0}
    stats_datasets = vec.procesar_datasets_pendientes(args.registros, fuente=args.fuente) if args.registros > 0 else vacio
    stats_archivos = vec.procesar_archivos_pendientes(args.archivos) if args.archivos > 0 else vacio
    stats_registros = vec.procesar_registros_pendientes(args.registros, fuente=args.fuente) if args.registros > 0 else vacio

    total_chunks = stats_datasets['chunks_generados'] + stats_archivos['chunks_generados'] + stats_registros['chunks_generados']
    total_errores = stats_datasets['errores'] + stats_archivos['errores'] + stats_registros['errores']

    print("\n" + "="*55)
    print("  Vectorización Docling completada")
    print("="*55)
    print(f"  Datasets procesados : {stats_datasets['procesados']}")
    print(f"  Archivos procesados : {stats_archivos['procesados']}")
    print(f"  Registros procesados: {stats_registros['procesados']}")
    print(f"  Chunks generados    : {total_chunks}")
    print(f"  Errores             : {total_errores}")
    print("="*55 + "\n")

    # Modo: búsqueda semántica de prueba
    if args.query:
        logger.info(f"Búsqueda semántica: '{args.query}'")
        resultados = vec.buscar_similares(args.query, top_k=args.top_k)
        print(f"\nTop {args.top_k} resultados para: '{args.query}'\n")
        for i, r in enumerate(resultados, 1):
            score_pct = f"{r['score']*100:.1f}%"
            fuente = r["metadatos"].get("fuente", "—")
            print(f"  {i}. [{score_pct}] {fuente}")
            print(f"     {r['contenido'][:200]}...")
            print()


if __name__ == "__main__":
    main()
