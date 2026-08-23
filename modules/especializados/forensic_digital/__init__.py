"""
Forense digital — modulo `forensic-digital`.

EXIF, coubicacion temporal y analisis de artefactos de dispositivo.

Estado: **sin implementar (era un servicio fantasma)**.

Era el destino de http://forensic-digital:8301, que nunca existio.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "forensic-digital"
    proposito = "EXIF, coubicacion temporal y analisis de artefactos de dispositivo"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
