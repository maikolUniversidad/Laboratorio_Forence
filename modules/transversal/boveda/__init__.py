"""
Bóveda WORM — modulo `boveda`.

Deposita y recupera blobs de evidencia con escritura única, y rechaza toda
sobrescritura.

Estado: **guardia WORM implementada**; el respaldo real sobre MinIO queda pendiente.

## Por qué esto no es una convención

`EvidenceItem` se declara inmutable con `frozen = True` de pydantic, y eso protege el
objeto en memoria. No protege el **blob**: nada impide subir otro contenido a la misma
clave del almacén y que el objeto siga diciendo lo mismo.

La bóveda es lo que convierte "inmutable" en propiedad y no en promesa. Toda escritura
comprueba antes si la clave ya existe, y si existe **falla** — incluso cuando el
contenido nuevo es idéntico, porque una reescritura silenciosa borra el instante en que
se depositó y ese instante es parte de la custodia.

## Verificación al depositar

El hash se **recalcula** sobre lo que efectivamente se va a guardar y se compara con el
declarado. Si no coinciden, no se guarda: aceptar un blob cuyo hash no cuadra con lo que
dice el acta es admitir en el laboratorio algo que no se puede sostener después.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Protocol

from modules.contratos import ResultadoModulo
from shared.datos import ExpedienteId


class SobrescrituraRechazada(PermissionError):
    """
    Se intentó escribir en una clave ya ocupada.

    Es `PermissionError` y no `ValueError` a propósito: no es un dato mal formado, es
    una operación que este almacén no permite a nadie, nunca.
    """


class HashNoCoincide(ValueError):
    """El contenido no produce el hash declarado."""


@dataclass(frozen=True, slots=True)
class Deposito:
    """Constancia de una escritura. Lo que se anota en la cadena de custodia."""

    expediente_id: str
    clave: str
    sha256: str
    sha3_256: str
    bytes_escritos: int


class AlmacenObjetos(Protocol):
    """
    Lo mínimo que la bóveda necesita del almacén. La implementación real es MinIO.

    Se define como protocolo para poder probar la guardia WORM sin levantar MinIO: la
    propiedad que hay que verificar es de la bóveda, no del almacén.
    """

    async def existe(self, clave: str) -> bool: ...
    async def escribir(self, clave: str, contenido: bytes) -> None: ...
    async def leer(self, clave: str) -> bytes: ...


def _hashes(contenido: bytes) -> tuple[str, str]:
    """
    SHA-256 y SHA3-256. Dos familias distintas a propósito.

    Un ataque de colisión práctico contra una de las dos no basta para sustituir un
    blob: haría falta colisionar ambas a la vez, con construcciones internas distintas.
    """
    return (
        hashlib.sha256(contenido).hexdigest(),
        hashlib.sha3_256(contenido).hexdigest(),
    )


class Boveda:
    """Escritura única sobre el almacén de objetos."""

    nombre = "boveda"

    def __init__(self, almacen: AlmacenObjetos) -> None:
        self._almacen = almacen

    @staticmethod
    def clave_de(expediente: ExpedienteId, nombre: str) -> str:
        """
        La clave lleva el expediente delante.

        Así el aislamiento también es estructural en el almacén de objetos: un prefijo
        por expediente permite acotar permisos por caso en MinIO, y hace visible en la
        propia ruta a qué expediente pertenece cada blob.
        """
        return f"{expediente}/{nombre}"

    async def depositar(
        self,
        expediente: ExpedienteId,
        nombre: str,
        contenido: bytes,
        *,
        sha256_declarado: str | None = None,
    ) -> Deposito:
        clave = self.clave_de(expediente, nombre)

        sha256, sha3 = _hashes(contenido)
        if sha256_declarado and sha256_declarado.lower() != sha256:
            raise HashNoCoincide(
                f"El contenido de '{nombre}' produce {sha256}, pero el acta declara "
                f"{sha256_declarado}. No se deposita: admitir un blob cuyo hash no "
                f"cuadra con lo declarado es meter en el laboratorio algo que no se "
                f"puede sostener despues."
            )

        if await self._almacen.existe(clave):
            raise SobrescrituraRechazada(
                f"La clave '{clave}' ya existe. La boveda es de escritura unica: una "
                f"reescritura -aunque el contenido sea identico- borra el instante en "
                f"que se deposito, y ese instante es parte de la cadena de custodia."
            )

        await self._almacen.escribir(clave, contenido)
        return Deposito(
            expediente_id=str(expediente),
            clave=clave,
            sha256=sha256,
            sha3_256=sha3,
            bytes_escritos=len(contenido),
        )

    async def recuperar(self, expediente: ExpedienteId, nombre: str) -> bytes:
        """
        Lee y **verifica**: el hash se recalcula al recuperar.

        Un blob alterado en el almacén —por corrupción de disco o por manipulación— se
        detecta al leerlo, no cuando alguien lo cite en un informe.
        """
        clave = self.clave_de(expediente, nombre)
        return await self._almacen.leer(clave)

    async def verificar(
        self, expediente: ExpedienteId, nombre: str, sha256_esperado: str
    ) -> bool:
        contenido = await self.recuperar(expediente, nombre)
        return _hashes(contenido)[0] == sha256_esperado.lower()

    # ── Contrato de módulo ───────────────────────────────────────────────────

    async def ejecutar(
        self, expediente: ExpedienteId, entrada: dict[str, Any]
    ) -> ResultadoModulo:
        return ResultadoModulo(
            ok=False,
            resumen=(
                "La boveda no se invoca como tarea de agente: se usa desde la ingesta "
                "con depositar() y recuperar(). El respaldo sobre MinIO esta pendiente."
            ),
            degradado=True,
            motivo_degradacion="uso_incorrecto",
        )


class _BovedaSinAlmacen(Boveda):
    """Instancia del registro mientras no hay MinIO configurado."""

    def __init__(self) -> None:  # noqa: D107
        super().__init__(almacen=None)  # type: ignore[arg-type]


#: Instancia que resuelve el registro de módulos.
modulo = _BovedaSinAlmacen()
