"""
Registro de módulos — la sustitución del despacho por HTTP.

Antes, `agent-runtime` resolvía a dónde ir con una variable de entorno y una URL por
defecto:

    service_url_env = "NORMALIZATION_SERVICE_URL"
    service_default_url = "http://normalization-service:8201"

Ninguno de esos servicios existía. Y la clase de fallo que eso produce es la peor: un
puerto equivocado o un servicio ausente **fallan en producción, en el momento de la
llamada**, no al arrancar. Es exactamente lo que pasó con `auth-service`, que escucha en
8000 mientras dos servicios lo llamaban en `:8001` y `:9000` — nadie lo notó porque el
sistema aún no corría completo.

Con módulos en proceso, un nombre mal resuelto **falla al construir el registro**, es
decir al arrancar el proceso, con la lista de nombres válidos delante.

## Importación perezosa

Los módulos se importan la primera vez que se piden, no al construir el registro. Dos
razones, y la segunda es la que importa:

1. Un módulo con dependencias pesadas —`reporting` arrastra generación de PDF— no las
   carga en un proceso que nunca lo usará.
2. Un módulo roto no impide arrancar al resto. En air-gap, un despliegue que no levanta
   por un `ImportError` en una función que nadie iba a llamar es tiempo perdido a ciegas.
"""
from __future__ import annotations

import importlib
import logging
from typing import Any

from .contratos import ModuloDeCaso

logger = logging.getLogger("modules.registro")

#: nombre → ruta de importación del objeto que cumple el contrato.
#:
#: Los nombres coinciden con el campo `service` de los descriptores del roster de
#: agentes, que se conservan como interfaz publicada: la ficha del agente sigue
#: diciendo a qué módulo delega, solo que ahora resuelve a un import y no a una URL.
CATALOGO: dict[str, str] = {
    # ── Core ────────────────────────────────────────────────────────────────
    "auth":              "modules.core.auth:modulo",
    "audit":             "modules.core.audit:modulo",
    "policy":            "modules.core.policy:modulo",
    # ── Atlas ───────────────────────────────────────────────────────────────
    "orchestrator":      "modules.atlas.orchestrator:modulo",
    "agent_runtime":     "modules.atlas.agent_runtime:modulo",
    "knowledge-service": "modules.atlas.knowledge:modulo",
    "memory":            "modules.atlas.memory:modulo",
    # ── Pipeline ────────────────────────────────────────────────────────────
    "ingestion":            "modules.pipeline.ingestion:modulo",
    "normalization-service": "modules.pipeline.normalization:modulo",
    "enrichment-service":    "modules.pipeline.enrichment:modulo",
    "correlation-service":   "modules.pipeline.correlation:modulo",
    "alert-service":         "modules.pipeline.alerting:modulo",
    "report-service":        "modules.pipeline.reporting:modulo",
    # ── Especializados ──────────────────────────────────────────────────────
    "secop-analysis":    "modules.especializados.secop:modulo",
    "forensic-digital":  "modules.especializados.forensic_digital:modulo",
    "multi-case":        "modules.especializados.multi_case:modulo",
    # ── Transversal ─────────────────────────────────────────────────────────
    "boveda":            "modules.transversal.boveda:modulo",
    "entidades":         "modules.transversal.entidades:modulo",
}


class ModuloDesconocido(KeyError):
    """Se pidió un módulo que no está en el catálogo."""


_cache: dict[str, Any] = {}


def obtener(nombre: str) -> ModuloDeCaso:
    """
    Resuelve un módulo por nombre.

    Lanza `ModuloDesconocido` con la lista de nombres válidos. Un nombre mal escrito
    tiene que ser evidente al leer el error, no una búsqueda por el código.
    """
    if nombre in _cache:
        return _cache[nombre]

    if nombre not in CATALOGO:
        raise ModuloDesconocido(
            f"'{nombre}' no esta en el catalogo de modulos. Validos: "
            f"{sorted(CATALOGO)}"
        )

    ruta = CATALOGO[nombre]
    paquete, _, atributo = ruta.partition(":")
    modulo = getattr(importlib.import_module(paquete), atributo)

    # El contrato se comprueba al resolver, no al llamar: si un módulo deja de
    # cumplirlo, se descubre al arrancar y no a mitad del análisis de un caso.
    if not isinstance(modulo, ModuloDeCaso):
        raise TypeError(
            f"'{nombre}' ({ruta}) no cumple el contrato ModuloDeCaso: "
            f"le falta `nombre` o `ejecutar`."
        )

    _cache[nombre] = modulo
    logger.debug("Modulo resuelto en proceso: %s -> %s", nombre, ruta)
    return modulo


def verificar_catalogo() -> list[str]:
    """
    Importa todos los módulos y devuelve los que fallan.

    Se llama al arrancar `lab-core` para que un módulo roto se descubra entonces y no
    a mitad del análisis de un expediente. Devuelve la lista en vez de lanzar: que uno
    falle no debe impedir arrancar con los otros quince, pero tiene que constar.
    """
    fallos: list[str] = []
    for nombre in CATALOGO:
        try:
            obtener(nombre)
        except Exception as err:  # noqa: BLE001
            fallos.append(f"{nombre}: {type(err).__name__}: {err}")
            logger.error("Modulo '%s' no carga: %s", nombre, err)
    return fallos
