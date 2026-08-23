"""
Ingesta — modulo `ingestion`.

Recibe la evidencia de Cellebrite, calcula hashes, abre cadena de custodia y la deposita en la
boveda.

Estado: **implementacion parcial**.

Hay codigo en services/pipeline/ingestion-service.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "ingestion"
    proposito = (
        "recibe la evidencia de Cellebrite, calcula hashes, abre cadena de custodia y la deposita "
        "en la boveda"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
