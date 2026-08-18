#!/usr/bin/env python3
"""
Migración SQLite → MongoDB del corpus de Zona 0.

**Idempotente y reanudable.** Sobre ~14M de registros, un proceso que haya que reiniciar
desde cero ante cualquier corte no es utilizable, así que:

- Cada colección se escribe con `upsert` sobre su llave natural (`hash_registro`, que ya
  era única en SQLite). Volver a ejecutar sobre datos ya migrados no duplica nada.
- Se avanza por lotes ordenados por `rowid` y se guarda el último confirmado en un
  fichero de progreso. Tras un corte se reanuda desde ahí.
- Al final **verifica**: conteos origen contra destino, y una muestra de hashes
  recalculados sobre el documento migrado.

Usa el cliente **síncrono** a propósito (ADR 0006): esto es trabajo CPU-bound por lotes,
donde `async` no compra nada porque no hay espera de red que solapar.

Uso:
    python scripts/migrar-sqlite-a-mongo.py --sqlite data/extraccion_lab.db
    python scripts/migrar-sqlite-a-mongo.py --sqlite ... --solo registros --lote 5000
    python scripts/migrar-sqlite-a-mongo.py --sqlite ... --solo-verificar
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("migracion")

PROGRESO = Path(os.getenv("MIGRACION_PROGRESO", "data/migracion-progreso.json"))


def _json(valor, defecto):
    """Campos que en SQLite eran TEXT con JSON dentro y pasan a tipo nativo."""
    if not valor:
        return defecto
    try:
        return json.loads(valor)
    except (json.JSONDecodeError, TypeError):
        # No se descarta en silencio: un JSON corrupto en origen es un dato que hay que
        # poder rastrear después, así que se conserva la cadena cruda.
        return {"_crudo": valor} if isinstance(defecto, dict) else [valor]


# ── Transformaciones: una por tabla ──────────────────────────────────────────
# Cada entrada declara la tabla origen, la colección destino, la llave natural para el
# upsert, y cómo se transforma la fila. El mapeo está justificado en docs/modelo-datos.md.

def _fuentes(fila: sqlite3.Row) -> dict:
    # _id pasa a ser el slug en vez de un autoincremental: es estable, legible en un log
    # y no obliga a resolver un join para saber de qué fuente vino un registro.
    slug = (fila["nombre"] or "").strip().lower().replace(" ", "_").replace("/", "_")
    return {
        "_id": slug,
        "nombre": fila["nombre"],
        "url_base": fila["url_base"],
        "activa": bool(fila["activa"]),
        "descripcion": fila["descripcion"],
        "tipo_acceso": fila["tipo_acceso"],
        "creado_en": fila["creado_en"],
    }


def _datasets(fila: sqlite3.Row) -> dict:
    return {
        "id_sqlite": fila["id"],           # puente durante la migración, ver más abajo
        "fuente": fila["fuente"],
        "id_externo": fila["id_externo"],
        "titulo": fila["titulo"],
        "descripcion": fila["descripcion"],
        "tipo": fila["tipo"],
        "entidad": fila["entidad"],
        "url_entidad": fila["url_entidad"],
        "url_dataset": fila["url_dataset"],
        "columnas": _json(fila["columnas"], []),
        "clasificacion": _json(fila["clasificacion"], []),
        "termino_busqueda": fila["termino_busqueda"],
        "vistas_total": fila["vistas_total"],
        "hash_registro": fila["hash_registro"],
        "fecha_actualizacion": fila["fecha_actualizacion"],
        "fecha_extraccion": fila["fecha_extraccion"],
        "vectorizado": bool(fila["procesado_vector"]),
    }


def _registros(fila: sqlite3.Row) -> dict:
    return {
        "id_sqlite": fila["id"],
        "fuente": fila["fuente"],
        "dataset_id_sqlite": fila["dataset_id"],
        # `datos` deja de ser cadena JSON y pasa a subdocumento: hoy hay que
        # deserializar en Python para consultar cualquier campo.
        "datos": _json(fila["datos"], {}),
        "hash_registro": fila["hash_registro"],
        "fecha_extraccion": fila["fecha_extraccion"],
        "vectorizado": bool(fila["procesado_vector"]),
        # `chunk_ids` NO se migra: era un array que crecía con cada vectorización, es
        # decir una escritura sobre 14M documentos para añadir un puntero. La relación se
        # invierte y el chunk apunta al registro.
        "entidades_ref": [],   # lo resuelve la ingesta de Zona 1, no esta migración
    }


def _adjuntos(fila: sqlite3.Row) -> dict:
    return {
        "id_sqlite": fila["id"],
        "registro_id_sqlite": fila["registro_id"],
        "dataset_id_sqlite": fila["dataset_id"],
        "nombre_archivo": fila["nombre_archivo"],
        "url_origen": fila["url_origen"],
        "tipo_mime": fila["tipo_mime"],
        "tamano_bytes": fila["tamano_bytes"],
        "sha256": fila["hash_contenido"],
        # `ruta_local` no se migra tal cual: una ruta de disco concreto no sobrevive al
        # traslado 0→2. Se conserva como referencia de origen mientras no se suba a MinIO.
        "almacen": {"tipo": "pendiente", "ruta_origen": fila["ruta_local"]},
        "vectorizado": bool(fila["vectorizado"]),
        "fecha_descarga": fila["fecha_descarga"],
    }


def _ejecuciones(fila: sqlite3.Row) -> dict:
    return {
        "id_sqlite": fila["id"],
        "inicio": fila["inicio"],
        "fin": fila["fin"],
        "fuente": fila["fuente"],
        "terminos_procesados": fila["terminos_procesados"],
        "datasets_encontrados": fila["datasets_encontrados"],
        "registros_nuevos": fila["registros_nuevos"],
        "registros_duplicados": fila["registros_duplicados"],
        "errores": fila["errores"],
        "detalle": _json(fila["detalle"], {}),
        "creado_en": fila["creado_en"],
    }


def _chunks(fila: sqlite3.Row) -> dict:
    # El vector NO viaja a Mongo: va a Qdrant (ADR 0010). Aquí queda el texto con su
    # procedencia, que es lo que se cita en un informe.
    return {
        "id_sqlite": fila["id"],
        "origen": {"tipo": fila["origen_tipo"], "id_sqlite": fila["origen_id"]},
        "texto": fila["contenido"],
        "modelo_embedding": fila["modelo_embedding"],
        # Se deriva del propio vector almacenado: 4 bytes por float. Guardar la dimensión
        # por chunk permite detectar una mezcla de modelos en vez de sufrirla.
        "dimension": (len(fila["embedding"]) // 4) if fila["embedding"] else None,
        "metadatos": _json(fila["metadatos"], {}),
        "creado_en": fila["fecha_creacion"],
    }


TABLAS = {
    "fuentes":     ("fuentes",     "fuentes",     "_id",             _fuentes),
    "datasets":    ("datasets",    "datasets",    "hash_registro",   _datasets),
    "registros":   ("registros_detalle", "registros", "hash_registro", _registros),
    "adjuntos":    ("archivos_adjuntos", "adjuntos", "id_sqlite",    _adjuntos),
    "ejecuciones": ("logs_extraccion", "ejecuciones", "id_sqlite",   _ejecuciones),
    "chunks":      ("chunks_vectores", "chunks",   "id_sqlite",      _chunks),
}

# `programaciones` no se migra: APScheduler lo sustituye ARQ (ADR 0007), y la
# programación pasa a ser configuración del worker en vez de filas en la base. Se avisa
# al final si la tabla trae datos, para que la decisión de descartarlos sea consciente.


def _leer_progreso() -> dict:
    if PROGRESO.exists():
        return json.loads(PROGRESO.read_text(encoding="utf-8"))
    return {}


def _guardar_progreso(datos: dict) -> None:
    PROGRESO.parent.mkdir(parents=True, exist_ok=True)
    PROGRESO.write_text(json.dumps(datos, indent=2), encoding="utf-8")


def migrar_tabla(conn, base, clave: str, lote: int, progreso: dict) -> int:
    origen, destino, llave, transformar = TABLAS[clave]
    from pymongo import UpdateOne

    coleccion = base[destino]
    ultimo = progreso.get(clave, 0)
    total = conn.execute(f"SELECT COUNT(*) FROM {origen}").fetchone()[0]
    if ultimo:
        log.info("[%s] reanudando desde rowid %d de %d filas", clave, ultimo, total)

    migrados = 0
    while True:
        filas = conn.execute(
            f"SELECT rowid AS _rowid, * FROM {origen} WHERE rowid > ? ORDER BY rowid LIMIT ?",
            (ultimo, lote),
        ).fetchall()
        if not filas:
            break

        operaciones = []
        for fila in filas:
            doc = transformar(fila)
            valor_llave = doc.get(llave)
            if valor_llave is None:
                log.warning("[%s] fila rowid=%s sin llave '%s', se omite",
                            clave, fila["_rowid"], llave)
                continue
            # upsert sobre la llave natural: reejecutar no duplica. Es lo que hace la
            # migración idempotente y, por tanto, reanudable sin miedo.
            operaciones.append(UpdateOne({llave: valor_llave}, {"$set": doc}, upsert=True))

        if operaciones:
            coleccion.bulk_write(operaciones, ordered=False)
            migrados += len(operaciones)

        ultimo = filas[-1]["_rowid"]
        progreso[clave] = ultimo
        _guardar_progreso(progreso)
        log.info("[%s] %d/%d", clave, migrados, total)

    return migrados


def verificar(conn, base) -> int:
    """
    Conteos e integridad. Se ejecuta al final y también sola con `--solo-verificar`.

    Devuelve 0 si todo cuadra. Un conteo que no cuadra invalida la migración: no se
    empieza a trabajar sobre datos que no sabemos si están completos.
    """
    log.info("── Verificacion ──")
    problemas = 0

    for clave, (origen, destino, _llave, _t) in TABLAS.items():
        n_origen = conn.execute(f"SELECT COUNT(*) FROM {origen}").fetchone()[0]
        n_destino = base[destino].count_documents({})
        estado = "OK" if n_origen == n_destino else "DESCUADRE"
        if n_origen != n_destino:
            problemas += 1
        log.info("  %-12s origen=%-10d destino=%-10d %s", clave, n_origen, n_destino, estado)

    # Integridad de contenido sobre una muestra: que los conteos cuadren no dice que el
    # contenido sea el mismo. Se comparan los hashes, que son la llave de deduplicación
    # y lo que ancla la procedencia de cada registro.
    muestra = conn.execute(
        "SELECT hash_registro, datos FROM registros_detalle "
        "ORDER BY rowid LIMIT 500"
    ).fetchall()
    discrepancias = 0
    for fila in muestra:
        doc = base["registros"].find_one({"hash_registro": fila["hash_registro"]})
        if not doc:
            discrepancias += 1
            continue
        if doc.get("datos") != _json(fila["datos"], {}):
            discrepancias += 1
    if discrepancias:
        problemas += 1
        log.error("  contenido    %d de %d registros de muestra no coinciden",
                  discrepancias, len(muestra))
    else:
        log.info("  contenido    %d registros de muestra verificados OK", len(muestra))

    try:
        n_prog = conn.execute("SELECT COUNT(*) FROM programaciones").fetchone()[0]
        if n_prog:
            log.warning(
                "  programaciones: %d filas NO migradas. APScheduler lo sustituye ARQ "
                "(ADR 0007) y la programacion pasa a ser configuracion del worker. "
                "Si ese historico hace falta, exportalo antes de retirar el SQLite.", n_prog
            )
    except sqlite3.Error:
        pass

    if problemas:
        log.error("VERIFICACION FALLIDA: %d problema(s). La migracion NO esta completa.", problemas)
    else:
        log.info("VERIFICACION OK.")
    return 1 if problemas else 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sqlite", default=os.getenv("DB_PATH", "data/extraccion_lab.db"))
    p.add_argument("--lote", type=int, default=2000)
    p.add_argument("--solo", choices=sorted(TABLAS), help="migra una sola tabla")
    p.add_argument("--solo-verificar", action="store_true")
    p.add_argument("--reiniciar", action="store_true",
                   help="ignora el progreso guardado y empieza desde el principio")
    args = p.parse_args()

    ruta = Path(args.sqlite)
    if not ruta.exists():
        log.error("No existe %s", ruta)
        return 1

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from shared.datos.cliente import MONGO_BASE, cliente_sync

    conn = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=60)
    conn.row_factory = sqlite3.Row
    cliente = cliente_sync()
    base = cliente[MONGO_BASE]

    try:
        if args.solo_verificar:
            return verificar(conn, base)

        progreso = {} if args.reiniciar else _leer_progreso()
        claves = [args.solo] if args.solo else list(TABLAS)
        for clave in claves:
            n = migrar_tabla(conn, base, clave, args.lote, progreso)
            log.info("[%s] terminado: %d documentos", clave, n)

        return verificar(conn, base)
    finally:
        conn.close()
        cliente.close()


if __name__ == "__main__":
    raise SystemExit(main())
