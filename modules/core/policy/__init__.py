"""
Reglas de acceso — modulo `policy`.

Decide si un actor puede hacer una operacion sobre un expediente, segun rol y dispositivo.

Estado: **sin implementar (era un servicio fantasma)**.

Declarado en k8s/zona1/core/policy-engine.yml, sin codigo. Es el destinatario
natural de las reglas de rol y dispositivo del ADR 0009, que hoy estan repartidas
por los handlers.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "policy"
    proposito = (
        "decide si un actor puede hacer una operacion sobre un expediente, segun rol y "
        "dispositivo"
    )


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
