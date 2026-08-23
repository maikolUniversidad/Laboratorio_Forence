"""
G-Brain — modulo `knowledge-service`.

Recuperacion hibrida sobre la doctrina en Markdown y el grafo del caso.

Estado: **implementacion parcial**.

Hay codigo en services/atlas/knowledge-service, incluida la cascada de
degradacion hibrido -> lexico -> grep.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "knowledge-service"
    proposito = "recuperacion hibrida sobre la doctrina en Markdown y el grafo del caso"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
