"""
Ejecucion de agentes — modulo `agent_runtime`.

Ejecuta el roster de agentes y persiste cada corrida.

Estado: **implementacion parcial**.

Hay codigo en services/atlas/agent-runtime. Este modulo es el que despacha a
los demas, de ahi que dependa del registro.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "agent_runtime"
    proposito = "ejecuta el roster de agentes y persiste cada corrida"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
