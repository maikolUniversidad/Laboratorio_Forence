"""
Correlacion — modulo `correlation-service`.

Cruza texto y entidades contra el acervo mediante busqueda vectorial y recorrido de grafo.

Estado: **implementacion parcial**.

Hay codigo en services/pipeline/correlation-service.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "correlation-service"
    proposito = (
        "cruza texto y entidades contra el acervo mediante busqueda vectorial y recorrido de "
        "grafo"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
