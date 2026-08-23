"""
Bitacora inmutable — modulo `audit`.

Registra append-only quien toco que, cuando y desde que dispositivo, encadenado por hash.

Estado: **implementacion parcial**.

Hay codigo en services/core/audit-service. Pendiente: registrar tambien las
LECTURAS y el dispositivo_id, que es lo que exige el ADR 0009.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "audit"
    proposito = (
        "registra append-only quien toco que, cuando y desde que dispositivo, encadenado por hash"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
