"""
Cruce entre expedientes — modulo `multi-case`.

Busca coincidencias de entidad entre expedientes, devolviendo punteros y nunca contenido.

Estado: **sin implementar (era un servicio fantasma)**.

Era el destino de http://multi-case:8303, que nunca existio.
La logica de cruce ya existe en shared/datos/multicaso.py: este modulo la expone
como capacidad de agente. Devuelve el PUNTERO, no el contenido del otro
expediente (ver docs/modelo-datos.md).
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "multi-case"
    proposito = (
        "busca coincidencias de entidad entre expedientes, devolviendo punteros y nunca contenido"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
