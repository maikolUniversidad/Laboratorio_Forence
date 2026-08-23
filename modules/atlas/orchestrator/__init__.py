"""
Plan del caso — modulo `orchestrator`.

Descompone un caso en tareas y decide que agente ejecuta cada una.

Estado: **implementacion parcial**.

Hay codigo en services/atlas/orchestrator.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "orchestrator"
    proposito = "descompone un caso en tareas y decide que agente ejecuta cada una"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
