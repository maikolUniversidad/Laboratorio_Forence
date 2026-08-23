"""
Normalizacion — modulo `normalization-service`.

Convierte UFDR, Excel, correo y PDF a un modelo comun y hashea cada registro, sin interpretar.

Estado: **sin implementar (era un servicio fantasma)**.

Era el destino de http://normalization-service:8201, que nunca existio.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "normalization-service"
    proposito = (
        "convierte UFDR, Excel, correo y PDF a un modelo comun y hashea cada registro, sin "
        "interpretar"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
