"""
Descarga y vectoriza documentos de procesos SECOP/SUIFP desde sus URLs.

Lee registros con campo urlproceso/url_proceso que aún no tienen chunks
de tipo 'url_proceso', descarga cada URL con Docling y guarda chunks.

Uso:
    venv\\Scripts\\python descargar_documentos.py
    venv\\Scripts\\python descargar_documentos.py --batch 50 --fuente secop2_contratos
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
import json
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("descargar_documentos")

# Misma convencion que app/api/database.py. Antes era una ruta absoluta a la
# maquina de otro desarrollador -ni siquiera la del usuario actual-, asi que
# el script solo podia funcionar en ese equipo.
DB_PATH = os.getenv("DB_PATH", "data/extraccion_lab.db")
DOCS_DIR = Path(os.getenv("DOCS_DIR", "data/documentos"))

# Campos URL por fuente (clave = __fuente en datos JSON)
CAMPOS_URL = {
    "secop2_procesos":   "urlproceso",
    "secop2_contratos":  "urlproceso",
    "secop1_historico":  "url_proceso",
    "proyectos_contratos": "urlproceso",  # SUIFP
}


def obtener_pendientes(conn: sqlite3.Connection, limite: int, fuente_filtro: str = None) -> list:
    """Registros con URL que aún no tienen chunks tipo url_proceso."""
    rows = []
    fuentes = [fuente_filtro] if fuente_filtro else list(CAMPOS_URL.keys())

    for fuente_clave in fuentes:
        campo_url = CAMPOS_URL[fuente_clave]
        sql = f"""
            SELECT r.id, r.datos, r.fuente
            FROM registros_detalle r
            WHERE r.datos LIKE '%"{campo_url}"%'
              AND NOT EXISTS (
                  SELECT 1 FROM chunks_vectores c
                  WHERE c.origen_id = r.id AND c.origen_tipo = 'url_proceso'
              )
            LIMIT ?
        """
        lote = conn.execute(sql, (limite,)).fetchall()
        rows.extend(lote)
        if len(rows) >= limite:
            break

    return rows[:limite]


def main():
    parser = argparse.ArgumentParser(description="Descarga y vectoriza documentos de URLs SECOP/SUIFP")
    parser.add_argument("--batch",  type=int, default=100,  help="URLs por iteración (default 100)")
    parser.add_argument("--pausa",  type=int, default=30,   help="Segundos entre iteraciones vacías (default 30)")
    parser.add_argument("--fuente", default=None,            help="Filtrar por fuente_clave (ej: secop2_contratos)")
    parser.add_argument("--timeout", type=int, default=30,  help="Timeout por URL en segundos (default 30)")
    args = parser.parse_args()

    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    try:
        from app.api.database import DatabaseManager
        from app.vectorizer.docling_pipeline import DoclingVectorizador
    except ImportError as e:
        logger.error(f"Importación fallida: {e}")
        sys.exit(1)

    db = DatabaseManager()
    logger.info("Cargando DoclingVectorizador para descarga de documentos...")
    try:
        vec = DoclingVectorizador(db)
    except Exception as e:
        logger.error(f"Error iniciando vectorizador: {e}")
        sys.exit(1)
    logger.info("Listo. Iniciando loop de descarga continua.")

    ciclo = 0
    total_chunks_sesion = 0
    total_urls_sesion = 0

    while True:
        ciclo += 1

        try:
            conn = sqlite3.connect(DB_PATH, timeout=15)
            conn.row_factory = sqlite3.Row
            pendientes = obtener_pendientes(conn, args.batch, args.fuente)
            conn.close()
        except Exception as e:
            logger.error(f"Error leyendo BD: {e}")
            time.sleep(args.pausa)
            continue

        if not pendientes:
            logger.info(f"[ciclo {ciclo}] Sin URLs pendientes. Durmiendo {args.pausa}s...")
            time.sleep(args.pausa)
            continue

        logger.info(f"[ciclo {ciclo}] Procesando {len(pendientes)} URLs...")
        chunks_ciclo = 0
        errores_ciclo = 0
        ok_ciclo = 0

        for row in pendientes:
            try:
                datos = json.loads(row["datos"]) if isinstance(row["datos"], str) else {}
                fuente_clave = datos.get("__fuente", "")
                campo_url = CAMPOS_URL.get(fuente_clave)
                if not campo_url:
                    continue
                url = datos.get(campo_url, "") or ""
                if isinstance(url, dict):
                    url = url.get("url", "") or url.get("href", "") or ""
                url = str(url).strip()
                if not url or not url.startswith("http"):
                    continue

                n = vec.indexar_url_proceso(
                    url,
                    origen_id=row["id"],
                    metadatos={
                        "fuente": row["fuente"],
                        "fuente_clave": fuente_clave,
                        "registro_id": row["id"],
                    },
                )
                if n > 0:
                    chunks_ciclo += n
                    ok_ciclo += 1
                else:
                    errores_ciclo += 1

            except Exception as e:
                logger.error(f"  Error en registro {row['id']}: {e}")
                errores_ciclo += 1

            time.sleep(0.5)  # cortesía entre URLs

        total_chunks_sesion += chunks_ciclo
        total_urls_sesion += ok_ciclo
        logger.info(
            f"[ciclo {ciclo}] +{chunks_ciclo} chunks de {ok_ciclo} URLs  |  "
            f"sesión: {total_chunks_sesion:,} chunks, {total_urls_sesion:,} URLs  |  err: {errores_ciclo}"
        )


if __name__ == "__main__":
    main()
