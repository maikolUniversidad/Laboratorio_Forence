"""
Enriquecimiento — modulo `enrichment-service`.

Extrae entidades (personas, empresas, NIT, cuentas, lugares), resuelve alias y marca el lexico
colombiano.

Estado: **sin implementar (era un servicio fantasma)**.

Era el destino de http://enrichment-service:8202, que nunca existio.
Es quien alimenta la coleccion canonica `entidades`, de la que depende todo el
cruce: sin este modulo el sistema no correlaciona nada.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "enrichment-service"
    proposito = (
        "extrae entidades (personas, empresas, NIT, cuentas, lugares), resuelve alias y marca el "
        "lexico colombiano"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()

