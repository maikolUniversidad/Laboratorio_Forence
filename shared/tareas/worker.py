"""
Configuracion del worker ARQ. Es el `gpu-worker` como desplegable (ADR 0004).

Escala por GPU disponible, no por peticiones concurrentes: por eso es un desplegable
propio y no un contenedor mas dentro de lab-core. Juntarlos obligaria a replicar GPU
para servir HTTP.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger("shared.tareas.worker")

REDIS_URL = os.getenv("REDIS_URL", "")

# Un worker por GPU. Mas concurrencia dentro del mismo proceso no acelera trabajo que
# ya satura el acelerador: solo aumenta la memoria de video y provoca fallos de
# asignacion a mitad de un caso.
MAX_TAREAS = int(os.getenv("ARQ_MAX_JOBS", "1"))

# Un caso puede tardar horas. El valor por defecto de ARQ son 300 segundos, que
# abortaria toda tarea real del laboratorio.
TIMEOUT_TAREA = int(os.getenv("ARQ_JOB_TIMEOUT_SECONDS", "86400"))   # 24 h

# ARQ reintenta al reencolar. Se acota: una tarea que falla cinco veces tiene un
# problema que no arregla el sexto intento, y seguir reintentando esconde el fallo.
MAX_INTENTOS = int(os.getenv("ARQ_MAX_TRIES", "3"))


def _exigir_redis() -> str:
    if not REDIS_URL:
        # Misma regla inderogable que TLS y las claves JWT: configuracion ausente no
        # degrada. Un worker que no sabe de que cola tirar no debe arrancar.
        raise RuntimeError(
            "REDIS_URL no esta definida. El worker no arranca sin ella: sin cola no hay "
            "trabajo que hacer, y arrancar en silencio daria un worker vivo que nunca "
            "procesa nada."
        )
    return REDIS_URL


class ConfiguracionWorker:
    """
    Ajustes del worker ARQ.

    Redis pasa a ser componente CRITICO con esta decision: si se pierde, se pierde la
    cola. Necesita persistencia en disco (AOF) y entrar en el plan de respaldo. Hoy
    esta desplegado como cache, asi que su configuracion hay que revisarla con este
    papel nuevo.
    """

    max_jobs = MAX_TAREAS
    job_timeout = TIMEOUT_TAREA
    max_tries = MAX_INTENTOS
    # Las tareas completadas se conservan un tiempo para poder consultar su resultado
    # por identificador desde la API.
    keep_result = int(os.getenv("ARQ_KEEP_RESULT_SECONDS", "86400"))

    @staticmethod
    def redis_settings():
        from arq.connections import RedisSettings

        return RedisSettings.from_dsn(_exigir_redis())
