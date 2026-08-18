"""
Vectorización continua con Docling — corre indefinidamente hasta procesar
todos los registros pendientes (procesado_vector=0).

Uso:
    venv\\Scripts\\python vectorizar_continuo.py
    venv\\Scripts\\python vectorizar_continuo.py --batch 2000 --pausa 30
"""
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
import time
import sqlite3

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vectorizar_continuo")

# Misma convencion que app/api/database.py. Antes era una ruta absoluta a la
# maquina de otro desarrollador -ni siquiera la del usuario actual-, asi que
# el script solo podia funcionar en ese equipo.
DB_PATH = os.getenv("DB_PATH", "data/extraccion_lab.db")


def contar_pendientes() -> tuple[int, int]:
    """Retorna (pendiente_registros, pendiente_datasets) usando NOT EXISTS como el pipeline."""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        r = conn.execute(
            "SELECT COUNT(*) FROM registros_detalle r "
            "WHERE NOT EXISTS (SELECT 1 FROM chunks_vectores c "
            "WHERE c.origen_id = r.id AND c.origen_tipo = 'registro')"
        ).fetchone()[0]
        d = conn.execute(
            "SELECT COUNT(*) FROM datasets d "
            "WHERE NOT EXISTS (SELECT 1 FROM chunks_vectores c "
            "WHERE c.origen_id = d.id AND c.origen_tipo = 'dataset')"
        ).fetchone()[0]
        conn.close()
        return r, d
    except Exception:
        return -1, -1


def main():
    parser = argparse.ArgumentParser(description="Vectorización continua Docling")
    parser.add_argument("--batch",  type=int, default=1000, help="Registros por iteración (default 1000)")
    parser.add_argument("--pausa",  type=int, default=60,   help="Segundos de espera si no hay pendientes (default 60)")
    parser.add_argument("--fuente", default=None,            help="Filtrar por fuente")
    args = parser.parse_args()

    try:
        from app.api.database import DatabaseManager
        from app.vectorizer.docling_pipeline import DoclingVectorizador
    except ImportError as e:
        logger.error(f"Importación fallida: {e}")
        logger.error("Ejecutar desde la raíz del proyecto con el venv activo.")
        sys.exit(1)

    db = DatabaseManager()
    logger.info("Cargando modelos Docling / sentence-transformers (~30s primera vez)...")
    try:
        vec = DoclingVectorizador(db)
    except Exception as e:
        logger.error(f"Error iniciando vectorizador: {e}")
        sys.exit(1)
    logger.info("Vectorizador listo. Iniciando loop continuo.")

    ciclo = 0
    total_chunks_sesion = 0

    while True:
        ciclo += 1
        pend_r, pend_d = contar_pendientes()
        total_pend = pend_r + pend_d
        logger.info(f"[ciclo {ciclo}] Pendientes: {pend_r:,} registros + {pend_d:,} datasets = {total_pend:,}")

        if total_pend == 0:
            logger.info(f"Sin pendientes. Durmiendo {args.pausa}s y reintentando...")
            time.sleep(args.pausa)
            continue

        chunks_ciclo = 0
        errores_ciclo = 0

        # 1. Datasets (catálogo datos.gov.co — pocos, rápido)
        if pend_d > 0:
            try:
                s = vec.procesar_datasets_pendientes(min(args.batch, pend_d), fuente=args.fuente)
                chunks_ciclo  += s.get("chunks_generados", 0)
                errores_ciclo += s.get("errores", 0)
                logger.info(f"  datasets: {s.get('procesados',0)} proc, {s.get('chunks_generados',0)} chunks, {s.get('errores',0)} err")
            except Exception as e:
                logger.error(f"  Error en procesar_datasets_pendientes: {e}")

        # 2. Registros scrapeados (el grueso)
        if pend_r > 0:
            try:
                s = vec.procesar_registros_pendientes(args.batch, fuente=args.fuente)
                chunks_ciclo  += s.get("chunks_generados", 0)
                errores_ciclo += s.get("errores", 0)
                logger.info(f"  registros: {s.get('procesados',0)} proc, {s.get('chunks_generados',0)} chunks, {s.get('errores',0)} err")
            except Exception as e:
                logger.error(f"  Error en procesar_registros_pendientes: {e}")

        # 3. Archivos adjuntos (si hay)
        try:
            s = vec.procesar_archivos_pendientes(50)
            if s.get("procesados", 0):
                chunks_ciclo  += s.get("chunks_generados", 0)
                logger.info(f"  archivos: {s.get('procesados',0)} proc, {s.get('chunks_generados',0)} chunks")
        except Exception as e:
            logger.error(f"  Error en procesar_archivos_pendientes: {e}")

        total_chunks_sesion += chunks_ciclo
        logger.info(
            f"[ciclo {ciclo}] +{chunks_ciclo} chunks este ciclo  |  "
            f"total sesión: {total_chunks_sesion:,} chunks  |  errores: {errores_ciclo}"
        )

        # Si no se procesó nada (todos errores o vacío inesperado), pausa corta
        if chunks_ciclo == 0 and errores_ciclo == 0:
            logger.warning("Ciclo sin progreso — posible problema. Pausa de 30s.")
            time.sleep(30)


if __name__ == "__main__":
    main()
