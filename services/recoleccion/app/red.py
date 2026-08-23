"""
Salida a red de Zona 0 — un solo sitio, con verificación TLS obligatoria.

Este módulo existe por un defecto que traía el recolector: los siete scrapers
hacían `self.session.verify = False`, y el vectorizador y tres scripts iban más
lejos parcheando `ssl` y `httpx` **globalmente** antes de cualquier import. El
comentario original lo explicaba —"Hyper-V sin CA chains"—: fue un apaño para una
máquina de desarrollo sin certificados raíz, y se quedó.

Por qué importa aquí más que en otro sitio. El corpus de Zona 0 no es evidencia
—la evidencia entra por Cellebrite con su propia custodia— pero **es la línea
base contra la que se compara**. Sin verificar el certificado, quien tenga
posición en la red puede sustituir lo que se recolecta: un registro de SECOP
alterado en tránsito produce una alerta que cita un contrato que no existe, o
silencia una que sí. Y como el corpus alimenta el RAG, un corpus envenenado da
recuperación envenenada.

Lo que el hash no arregla: el SHA-256 se calcula sobre lo que llegó. Demuestra
que el fichero no cambió DESPUÉS de recolectarlo; no demuestra que viniera de
donde dice. La verificación TLS es lo único que ancla la procedencia en el
origen.

Regla: **no hay forma de desactivar la verificación desde aquí.** Si un portal
del Estado tiene la cadena rota —pasa—, se añade su CA al almacén de confianza
mediante `RECOLECCION_CA_EXTRA`, queda registrado como excepción, y esa
excepción viaja en el manifiesto de exportación. Una excepción explícita y
anotada es auditable; `verify=False` no.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import certifi
import requests

logger = logging.getLogger("recoleccion.red")

USER_AGENT = os.getenv(
    "RECOLECCION_USER_AGENT",
    "Mozilla/5.0 (compatible; LabForenseDigital/1.0; recoleccion-fuentes-publicas)",
)

# Bundle PEM adicional para portales cuya cadena no valida contra las CA
# públicas. Es un almacén de confianza AMPLIADO, no desactivado: un certificado
# que no encadene contra este bundle sigue siendo rechazado.
CA_EXTRA = os.getenv("RECOLECCION_CA_EXTRA", "").strip()

# Qué fuentes necesitaron el bundle ampliado. Lo lee el manifiesto de
# exportación 0→2: si un corpus se recolectó bajo una excepción de confianza,
# eso tiene que constar junto a los hashes, no perderse en un log.
excepciones_tls: dict[str, str] = {}


def _almacen_de_confianza() -> str:
    """
    Ruta del bundle de CA a usar. `certifi` por defecto.

    Se combina en un fichero temporal si hay CA extra, porque `requests` acepta
    una sola ruta en `verify`.
    """
    if not CA_EXTRA:
        return certifi.where()

    extra = Path(CA_EXTRA)
    if not extra.exists():
        raise RuntimeError(
            f"RECOLECCION_CA_EXTRA apunta a {extra}, que no existe. "
            f"O se corrige la ruta o se quita la variable: arrancar ignorandola "
            f"dejaria fuentes fallando sin explicacion."
        )

    combinado = Path(os.getenv("RECOLECCION_CA_BUNDLE", "/tmp/recoleccion-ca.pem"))
    combinado.parent.mkdir(parents=True, exist_ok=True)
    combinado.write_text(
        Path(certifi.where()).read_text(encoding="utf-8")
        + "\n"
        + extra.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return str(combinado)


def crear_sesion(fuente: str) -> requests.Session:
    """
    Sesión HTTP para una fuente pública, con verificación TLS activa.

    `fuente` es el nombre del scraper que la pide ("secop", "contraloria"...).
    Se usa para registrar excepciones de confianza y para que el manifiesto de
    exportación pueda declarar bajo qué condiciones se recolectó cada cosa.
    """
    sesion = requests.Session()
    sesion.verify = _almacen_de_confianza()
    sesion.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, */*",
    })

    if CA_EXTRA:
        excepciones_tls[fuente] = CA_EXTRA
        logger.warning(
            "Fuente '%s' usa almacen de confianza ampliado (%s). "
            "Quedara declarado en el manifiesto de exportacion.",
            fuente, CA_EXTRA,
        )

    return sesion
