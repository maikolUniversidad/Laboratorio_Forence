"""
Estado compartido — modulo `memory`.

Memoria de trabajo entre agentes, con aislamiento por expediente.

Estado: **sin implementar (era un servicio fantasma)**.

Declarado en k8s/zona1/atlas/memory-knowledge.yml, sin codigo.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "memory"
    proposito = "memoria de trabajo entre agentes, con aislamiento por expediente"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
