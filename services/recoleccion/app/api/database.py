"""
Gestión de base de datos SQLite con soporte para PostgreSQL vía variable de entorno.
Sin duplicados por hash SHA-256. Registro completo de logs de extracción.
"""

import json
import sqlite3
import logging
import os
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH", "data/extraccion_lab.db")


def _conexion_sqlite() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=60000")  # 60s para procesos concurrentes
    return conn


@contextmanager
def get_connection():
    conn = _conexion_sqlite()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS fuentes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre      TEXT NOT NULL UNIQUE,
    url_base    TEXT,
    activa      INTEGER DEFAULT 1,
    descripcion TEXT,
    tipo_acceso TEXT DEFAULT 'socrata_api',
    creado_en   TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS datasets (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    fuente_id           INTEGER REFERENCES fuentes(id),
    id_externo          TEXT,
    titulo              TEXT NOT NULL,
    descripcion         TEXT,
    tipo                TEXT,
    entidad             TEXT,
    url_entidad         TEXT,
    url_dataset         TEXT,
    fecha_actualizacion TEXT,
    fecha_creacion      TEXT,
    columnas            TEXT,           -- JSON array
    clasificacion       TEXT,           -- JSON array
    termino_busqueda    TEXT,
    vistas_total        INTEGER DEFAULT 0,
    hash_registro       TEXT UNIQUE NOT NULL,
    fecha_extraccion    TEXT NOT NULL,
    procesado_vector    INTEGER DEFAULT 0,
    fuente              TEXT DEFAULT 'datos.gov.co'
);

CREATE TABLE IF NOT EXISTS registros_detalle (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id      TEXT,
    fuente          TEXT,
    datos           TEXT NOT NULL,      -- JSON completo del registro
    hash_registro   TEXT UNIQUE NOT NULL,
    fecha_extraccion TEXT NOT NULL,
    procesado_vector INTEGER DEFAULT 0,
    chunk_ids       TEXT                -- JSON array de IDs de chunks vectorizados
);

CREATE TABLE IF NOT EXISTS archivos_adjuntos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    registro_id     INTEGER,
    dataset_id      INTEGER,
    nombre_archivo  TEXT NOT NULL,
    ruta_local      TEXT,
    url_origen      TEXT,
    tipo_mime       TEXT,
    tamano_bytes    INTEGER,
    hash_contenido  TEXT,
    vectorizado     INTEGER DEFAULT 0,
    fecha_descarga  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS logs_extraccion (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    inicio                  TEXT,
    fin                     TEXT,
    terminos_procesados     INTEGER DEFAULT 0,
    datasets_encontrados    INTEGER DEFAULT 0,
    registros_nuevos        INTEGER DEFAULT 0,
    registros_duplicados    INTEGER DEFAULT 0,
    errores                 INTEGER DEFAULT 0,
    fuente                  TEXT DEFAULT 'datos.gov.co',
    detalle                 TEXT,       -- JSON con info adicional
    creado_en               TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS programaciones (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre          TEXT NOT NULL UNIQUE,
    cron_expresion  TEXT NOT NULL,
    fuente          TEXT NOT NULL,
    keywords        TEXT,               -- JSON array
    activa          INTEGER DEFAULT 1,
    ultima_ejecucion TEXT,
    proxima_ejecucion TEXT,
    creado_en       TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS chunks_vectores (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    origen_tipo     TEXT,               -- 'dataset', 'registro', 'archivo'
    origen_id       INTEGER,
    contenido       TEXT NOT NULL,
    embedding       BLOB,               -- vector serializado (numpy bytes)
    modelo_embedding TEXT,
    metadatos       TEXT,               -- JSON
    fecha_creacion  TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_datasets_hash ON datasets(hash_registro);
CREATE INDEX IF NOT EXISTS idx_datasets_entidad ON datasets(entidad);
CREATE INDEX IF NOT EXISTS idx_datasets_fecha ON datasets(fecha_actualizacion);
CREATE INDEX IF NOT EXISTS idx_registros_hash ON registros_detalle(hash_registro);
CREATE INDEX IF NOT EXISTS idx_registros_dataset ON registros_detalle(dataset_id);
CREATE INDEX IF NOT EXISTS idx_chunks_origen ON chunks_vectores(origen_tipo, origen_id);
"""


class DatabaseManager:
    def __init__(self):
        self._init_db()
        self._insertar_fuente_inicial()

    def _init_db(self):
        with get_connection() as conn:
            for stmt in SCHEMA.strip().split(";"):
                stmt = stmt.strip()
                if stmt:
                    conn.execute(stmt)
            # Migraciones para columnas añadidas después del schema inicial
            cols = {row[1] for row in conn.execute("PRAGMA table_info(fuentes)").fetchall()}
            if "tipo_acceso" not in cols:
                conn.execute("ALTER TABLE fuentes ADD COLUMN tipo_acceso TEXT DEFAULT 'socrata_api'")
                logger.info("Migración: columna tipo_acceso añadida a fuentes")
        logger.info(f"Base de datos inicializada en {DB_PATH}")

    def _insertar_fuente_inicial(self):
        with get_connection() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO fuentes (nombre, url_base, descripcion)
                   VALUES (?, ?, ?)""",
                ("datos.gov.co", "https://www.datos.gov.co",
                 "Portal Nacional de Datos Abiertos de Colombia")
            )

    # ─── Deduplicación ──────────────────────────────────────────────────────────

    def registro_existe(self, hash_registro: str) -> bool:
        with get_connection() as conn:
            r = conn.execute(
                "SELECT 1 FROM datasets WHERE hash_registro=? "
                "UNION SELECT 1 FROM registros_detalle WHERE hash_registro=?",
                (hash_registro, hash_registro)
            ).fetchone()
            return r is not None

    # ─── Escritura ───────────────────────────────────────────────────────────────

    def guardar_dataset(self, data: dict) -> int:
        cols = ", ".join(data.keys())
        placeholders = ", ".join("?" * len(data))
        with get_connection() as conn:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO datasets ({cols}) VALUES ({placeholders})",
                list(data.values())
            )
            return cur.lastrowid

    def guardar_registro_detalle(
        self, dataset_id: str, datos: dict, hash_registro: str, fuente: str
    ) -> int:
        with get_connection() as conn:
            cur = conn.execute(
                """INSERT OR IGNORE INTO registros_detalle
                   (dataset_id, fuente, datos, hash_registro, fecha_extraccion)
                   VALUES (?, ?, ?, ?, ?)""",
                (dataset_id, fuente, json.dumps(datos, ensure_ascii=False),
                 hash_registro, datetime.now(timezone.utc).isoformat())
            )
            return cur.lastrowid

    def guardar_registros_batch(
        self, registros: list[dict], fuente: str
    ) -> tuple[int, int]:
        """
        Inserta una lista de registros en una única transacción.
        Retorna (nuevos, duplicados).
        Más eficiente que guardar_registro_detalle() registro a registro.
        """
        ahora = datetime.now(timezone.utc).isoformat()
        rows = [
            (
                r["_dataset_id"],
                fuente,
                json.dumps(r["_datos"], ensure_ascii=False),
                r["_hash"],
                ahora,
            )
            for r in registros
        ]
        with get_connection() as conn:
            cur = conn.executemany(
                """INSERT OR IGNORE INTO registros_detalle
                   (dataset_id, fuente, datos, hash_registro, fecha_extraccion)
                   VALUES (?, ?, ?, ?, ?)""",
                rows,
            )
            nuevos = cur.rowcount if cur.rowcount >= 0 else len(rows)
        return nuevos, len(rows) - nuevos

    def guardar_log_extraccion(self, stats: dict) -> int:
        with get_connection() as conn:
            cur = conn.execute(
                """INSERT INTO logs_extraccion
                   (inicio, fin, terminos_procesados, datasets_encontrados,
                    registros_nuevos, registros_duplicados, errores, detalle)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    stats.get("inicio"), stats.get("fin"),
                    stats.get("terminos_procesados", 0),
                    stats.get("datasets_encontrados", 0),
                    stats.get("registros_nuevos", 0),
                    stats.get("registros_duplicados", 0),
                    stats.get("errores", 0),
                    json.dumps(stats, ensure_ascii=False),
                )
            )
            return cur.lastrowid

    def guardar_archivo_adjunto(self, data: dict) -> int:
        with get_connection() as conn:
            cur = conn.execute(
                """INSERT OR IGNORE INTO archivos_adjuntos
                   (registro_id, dataset_id, nombre_archivo, ruta_local, url_origen,
                    tipo_mime, tamano_bytes, hash_contenido, fecha_descarga)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (data.get("registro_id"), data.get("dataset_id"),
                 data["nombre_archivo"], data.get("ruta_local"),
                 data.get("url_origen"), data.get("tipo_mime"),
                 data.get("tamano_bytes"), data.get("hash_contenido"),
                 datetime.now(timezone.utc).isoformat())
            )
            return cur.lastrowid

    def guardar_chunk_vector(
        self, origen_tipo: str, origen_id: int, contenido: str,
        embedding: bytes, modelo: str, metadatos: dict
    ) -> int:
        with get_connection() as conn:
            cur = conn.execute(
                """INSERT INTO chunks_vectores
                   (origen_tipo, origen_id, contenido, embedding, modelo_embedding, metadatos)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (origen_tipo, origen_id, contenido, embedding,
                 modelo, json.dumps(metadatos, ensure_ascii=False))
            )
            return cur.lastrowid

    # ─── Lectura ─────────────────────────────────────────────────────────────────

    def buscar_datasets(
        self,
        termino: str = None,
        entidad: str = None,
        fuente: str = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        conditions, params = [], []
        if termino:
            conditions.append("(titulo LIKE ? OR descripcion LIKE ? OR termino_busqueda LIKE ?)")
            t = f"%{termino}%"
            params += [t, t, t]
        if entidad:
            conditions.append("entidad LIKE ?")
            params.append(f"%{entidad}%")
        if fuente:
            conditions.append("fuente = ?")
            params.append(fuente)
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM datasets {where} ORDER BY fecha_actualizacion DESC "
                f"LIMIT ? OFFSET ?",
                params + [limit, offset]
            ).fetchall()
        return [dict(r) for r in rows]

    def obtener_logs(self, limit: int = 20) -> list[dict]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM logs_extraccion ORDER BY creado_en DESC LIMIT ?",
                (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def estadisticas(self) -> dict:
        with get_connection() as conn:
            return {
                "total_datasets": conn.execute(
                    "SELECT COUNT(*) FROM datasets"
                ).fetchone()[0],
                "total_registros_detalle": conn.execute(
                    "SELECT COUNT(*) FROM registros_detalle"
                ).fetchone()[0],
                "total_archivos": conn.execute(
                    "SELECT COUNT(*) FROM archivos_adjuntos"
                ).fetchone()[0],
                "total_chunks": conn.execute(
                    "SELECT COUNT(*) FROM chunks_vectores"
                ).fetchone()[0],
                "ultima_extraccion": conn.execute(
                    "SELECT MAX(creado_en) FROM logs_extraccion"
                ).fetchone()[0],
                "fuentes_activas": conn.execute(
                    "SELECT COUNT(*) FROM fuentes WHERE activa=1"
                ).fetchone()[0],
            }

    def obtener_no_vectorizados(self, limite: int = 100) -> list[dict]:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, 'dataset' as tipo, titulo as contenido, descripcion FROM datasets "
                "WHERE procesado_vector=0 LIMIT ?", (limite,)
            ).fetchall()
        return [dict(r) for r in rows]

    def marcar_vectorizado(self, tabla: str, id_: int):
        with get_connection() as conn:
            conn.execute(f"UPDATE {tabla} SET procesado_vector=1 WHERE id=?", (id_,))
