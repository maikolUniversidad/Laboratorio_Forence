"""
Alertas — modulo `alert-service`.

Convierte hallazgos en alertas con su cita obligatoria y su severidad.

Estado: **sin implementar (era un servicio fantasma)**.

Era el destino de http://alert-service:8204, que nunca existio.
Ninguna alerta que produzca tiene efecto juridico hasta que el perito la valide.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "alert-service"
    proposito = "convierte hallazgos en alertas con su cita obligatoria y su severidad"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
