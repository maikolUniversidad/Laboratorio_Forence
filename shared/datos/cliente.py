"""
Cliente de MongoDB — API asincrona de PyMongo 4.9+ (ADR 0006).

Motor esta deprecado desde mayo de 2025 y su fin de vida fue mayo de 2026: su
funcionalidad se absorbio en PyMongo, que expone `AsyncMongoClient` nativo.

La regla de async del ADR 0006 se aplica aqui: **async en la API, sincrono en los
workers salvo medicion en contra**. El pipeline de ingesta es CPU-bound -parseo,
embeddings-, y ahi async no compra nada: no hay espera de red que solapar y la
sobrecarga del bucle de eventos puede hacerlo mas lento. Por eso este modulo expone
las dos, y la sincrona no es un descuido.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger("shared.datos.cliente")

MONGO_URL = os.getenv("MONGO_URL", "")
MONGO_BASE = os.getenv("MONGO_DATABASE", "lab_forense")

# Cota de espera explicita. Sin ella, PyMongo espera 30 s por defecto en cada
# operacion cuando el servidor no responde, y un Mongo caido arrastra la API entera
# en vez de degradar rapido.
TIMEOUT_MS = int(os.getenv("MONGO_TIMEOUT_MS", "5000"))


def _exigir_url() -> str:
    if not MONGO_URL:
        # Misma regla inderogable que TLS y las claves JWT: configuracion ausente no
        # degrada a un valor por defecto silencioso. Sin URL no hay base de datos, y
        # un servicio de datos que no sabe a que base habla no debe arrancar.
        raise RuntimeError(
            "MONGO_URL no esta definida. La capa de datos no arranca sin ella: "
            "un valor por defecto apuntando a localhost seria peor que fallar, "
            "porque escribiria en una base equivocada sin avisar."
        )
    return MONGO_URL


def cliente_async():
    """Cliente asincrono para la API. Una instancia por proceso, no por peticion."""
    from pymongo import AsyncMongoClient

    return AsyncMongoClient(
        _exigir_url(),
        serverSelectionTimeoutMS=TIMEOUT_MS,
        tz_aware=True,          # sin esto, los datetime vuelven sin zona y se comparan mal
        uuidRepresentation="standard",
    )


def cliente_sync():
    """
    Cliente sincrono para los workers ARQ.

    No es un resto de codigo antiguo: es la eleccion del ADR 0006 para trabajo
    CPU-bound. Si una medicion demuestra lo contrario, se unifica.
    """
    from pymongo import MongoClient

    return MongoClient(
        _exigir_url(),
        serverSelectionTimeoutMS=TIMEOUT_MS,
        tz_aware=True,
        uuidRepresentation="standard",
    )
