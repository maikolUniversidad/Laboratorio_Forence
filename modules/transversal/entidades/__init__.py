"""
Entidad canonica — modulo `entidades`.

Mantiene la coleccion canonica con NIT o cedula como llave natural, normalizada.

Estado: **sin implementar (era un servicio fantasma)**.

Sin declarar siquiera en k8s, y es la pieza que hace posible correlacionar: a ella
apuntan tanto los registros de SECOP como las entidades extraidas de volcados
forenses. La normalizacion de la llave es donde se gana o se pierde el cruce
(ver docs/modelo-datos.md). La fusion de entidades sin documento NO se automatiza:
el modulo propone, el perito decide.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "entidades"
    proposito = "mantiene la coleccion canonica con NIT o cedula como llave natural, normalizada"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
