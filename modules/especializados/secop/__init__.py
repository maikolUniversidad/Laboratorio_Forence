"""
Contratacion publica — modulo `secop-analysis`.

Analiza contratacion estatal: oferente unico, pliegos gemelos, redes de contratistas.

Estado: **implementacion parcial**.

Hay codigo en services/specialized/secop-analysis.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "secop-analysis"
    proposito = (
        "analiza contratacion estatal: oferente unico, pliegos gemelos, redes de contratistas"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
