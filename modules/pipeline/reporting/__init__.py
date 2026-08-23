"""
Informes — modulo `report-service`.

Redacta el borrador del informe pericial citando cada afirmacion.

Estado: **sin implementar (era un servicio fantasma)**.

Era el destino de http://report-service:8205, que nunca existio.
Redacta BORRADORES. La firma es del perito y no la produce ningun modulo.
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "report-service"
    proposito = "redacta el borrador del informe pericial citando cada afirmacion"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
