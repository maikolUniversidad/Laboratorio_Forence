"""
Boveda WORM — modulo `boveda`.

Deposita y recupera blobs de evidencia en MinIO con escritura unica, y rechaza toda sobrescritura.

Estado: **sin implementar (era un servicio fantasma)**.

Sin declarar siquiera en k8s. Es la pieza que materializa la cadena de custodia:
sin ella, 'inmutable' es una convencion y no una propiedad.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "boveda"
    proposito = "deposita y recupera blobs de evidencia en MinIO con escritura unica, y rechaza toda sobrescritura"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
