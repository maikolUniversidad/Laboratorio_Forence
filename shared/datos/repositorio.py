"""
Repositorios: la capa donde el aislamiento por expediente deja de ser disciplina.

Dos clases base, y la diferencia entre ellas es la del modelo de datos:

- `RepositorioEvidencia` — espacio de evidencia. **Toda** operación exige
  `ExpedienteId` y el filtro se inyecta aquí, no en quien llama.
- `RepositorioCorpus` — corpus público de Zona 0. **No** acepta expediente,
  porque el corpus es *case-agnostic*: SECOP se raspa una vez y sirve a N
  expedientes.

Que sean dos clases y no un parámetro opcional es el punto. Un `expediente=None`
convierte el aislamiento en algo que hay que acordarse de pasar; dos tipos
distintos lo convierten en algo que el código dice.

Ninguna de las dos expone la colección: los módulos no pueden emitir un `find`
crudo saltándose la inyección.
"""
from __future__ import annotations

import logging
from typing import Any

from .expediente import ExpedienteId

logger = logging.getLogger("shared.datos.repositorio")

CAMPO_EXPEDIENTE = "expediente_id"


class FiltroInvalido(ValueError):
    """El filtro intenta manipular el aislamiento. Siempre es un error de programación."""


def _revisar_filtro(filtro: dict[str, Any] | None) -> dict[str, Any]:
    """
    Rechaza filtros que mencionen `expediente_id`.

    Podría dejarse pasar —el `$and` de abajo hace imposible ampliar el alcance— pero
    entonces un `{"expediente_id": otro}` produciría cero resultados en silencio y quien
    lo escribió creería que ese expediente está vacío. Prefiero que reviente: si alguien
    escribe el campo a mano, o está intentando saltarse la capa o ha entendido mal cómo
    funciona, y las dos cosas hay que verlas.
    """
    if not filtro:
        return {}
    if CAMPO_EXPEDIENTE in filtro:
        raise FiltroInvalido(
            f"El filtro no puede contener '{CAMPO_EXPEDIENTE}': lo inyecta el "
            f"repositorio. Si necesitas consultar varios expedientes, esa es una "
            f"operacion distinta y esta en shared.datos.multicaso."
        )
    for operador in ("$or", "$nor", "$expr", "$where"):
        if operador in filtro:
            # $or a primer nivel se combina con $and correctamente, pero $where y $expr
            # ejecutan expresiones y son una via conocida para eludir filtros. No hay
            # ningun caso legitimo en este sistema que los necesite.
            if operador in ("$expr", "$where"):
                raise FiltroInvalido(
                    f"'{operador}' no se admite: ejecuta expresiones arbitrarias en el "
                    f"motor y es una via para eludir el filtro de expediente."
                )
    return dict(filtro)


class RepositorioEvidencia:
    """
    Base de todo repositorio del espacio de evidencia.

    El filtro de expediente se combina con `$and` a primer nivel. Así, aunque el filtro
    del módulo trajera algo inesperado, no puede *ampliar* el alcance: `$and` solo
    restringe.
    """

    #: Nombre de la colección. Lo define cada repositorio concreto.
    coleccion: str

    def __init__(self, base) -> None:
        # `base` es una AsyncDatabase de PyMongo 4.9+. Se guarda privada y no se expone:
        # si un modulo pudiera alcanzar la coleccion, podria emitir un find crudo.
        self.__coleccion = base[self.coleccion]

    def _consulta(self, expediente: ExpedienteId, filtro: dict | None = None) -> dict:
        """Filtro final: expediente + lo que pida el módulo, con `$and`."""
        if not isinstance(expediente, ExpedienteId):
            raise TypeError(
                f"Se esperaba ExpedienteId y llego {type(expediente).__name__}. "
                f"Convierte con ExpedienteId.desde_texto() en el punto donde compruebas "
                f"que el perito tiene acceso a ese expediente."
            )
        base = {CAMPO_EXPEDIENTE: str(expediente)}
        revisado = _revisar_filtro(filtro)
        return {"$and": [base, revisado]} if revisado else base

    # ── Lectura ──────────────────────────────────────────────────────────────

    async def buscar(
        self,
        expediente: ExpedienteId,
        filtro: dict | None = None,
        *,
        limite: int = 100,
        orden: list[tuple[str, int]] | None = None,
        proyeccion: dict | None = None,
    ) -> list[dict]:
        cursor = self.__coleccion.find(self._consulta(expediente, filtro), proyeccion)
        if orden:
            cursor = cursor.sort(orden)
        return await cursor.to_list(length=limite)

    async def buscar_uno(
        self,
        expediente: ExpedienteId,
        filtro: dict | None = None,
        *,
        proyeccion: dict | None = None,
    ) -> dict | None:
        return await self.__coleccion.find_one(self._consulta(expediente, filtro), proyeccion)

    async def contar(self, expediente: ExpedienteId, filtro: dict | None = None) -> int:
        return await self.__coleccion.count_documents(self._consulta(expediente, filtro))

    # ── Escritura ────────────────────────────────────────────────────────────

    async def insertar(self, expediente: ExpedienteId, documento: dict) -> Any:
        """
        Inserta forzando el expediente.

        Se sobrescribe el campo en lugar de confiar en que venga: un documento con el
        expediente equivocado es peor que uno sin él, porque pasa desapercibido.
        """
        if not isinstance(expediente, ExpedienteId):
            raise TypeError(f"Se esperaba ExpedienteId, llego {type(expediente).__name__}")
        doc = {**documento, CAMPO_EXPEDIENTE: str(expediente)}
        resultado = await self.__coleccion.insert_one(doc)
        return resultado.inserted_id

    async def insertar_muchos(self, expediente: ExpedienteId, documentos: list[dict]) -> list:
        if not isinstance(expediente, ExpedienteId):
            raise TypeError(f"Se esperaba ExpedienteId, llego {type(expediente).__name__}")
        if not documentos:
            return []
        marcados = [{**d, CAMPO_EXPEDIENTE: str(expediente)} for d in documentos]
        resultado = await self.__coleccion.insert_many(marcados)
        return list(resultado.inserted_ids)

    async def actualizar_uno(
        self, expediente: ExpedienteId, filtro: dict, cambios: dict
    ) -> int:
        """
        Actualiza dentro del expediente.

        `$set` sobre `expediente_id` se rechaza: mover un documento de expediente por
        una actualización rompería la custodia sin dejar rastro.
        """
        for operador, valores in cambios.items():
            if isinstance(valores, dict) and CAMPO_EXPEDIENTE in valores:
                raise FiltroInvalido(
                    f"No se puede modificar '{CAMPO_EXPEDIENTE}' en una actualizacion: "
                    f"mover un documento de expediente rompe la custodia."
                )
        resultado = await self.__coleccion.update_one(
            self._consulta(expediente, filtro), cambios
        )
        return resultado.modified_count


class RepositorioCorpus:
    """
    Base de los repositorios del corpus público de Zona 0.

    **No acepta `ExpedienteId`, y es deliberado.** El corpus es *case-agnostic*: SECOP se
    raspa una vez y sirve a N expedientes. Marcarlo con expediente obligaría a duplicar
    14M de registros por caso, y además haría imposible el cruce, que es justamente lo
    que el corpus existe para permitir.

    El vínculo entre un registro del corpus y un expediente vive en `vinculos_corpus`,
    que sí es espacio de evidencia y por tanto usa `RepositorioEvidencia`.
    """

    coleccion: str

    def __init__(self, base) -> None:
        self.__coleccion = base[self.coleccion]

    async def buscar(
        self,
        filtro: dict | None = None,
        *,
        limite: int = 100,
        orden: list[tuple[str, int]] | None = None,
    ) -> list[dict]:
        cursor = self.__coleccion.find(filtro or {})
        if orden:
            cursor = cursor.sort(orden)
        return await cursor.to_list(length=limite)

    async def buscar_uno(self, filtro: dict) -> dict | None:
        return await self.__coleccion.find_one(filtro)

    async def existe_hash(self, hash_registro: str) -> bool:
        """Deduplicación en ingesta. Índice único sobre `hash_registro`."""
        return await self.__coleccion.find_one(
            {"hash_registro": hash_registro}, {"_id": 1}
        ) is not None

    async def estimar_total(self) -> int:
        """
        Conteo aproximado desde los metadatos de la colección.

        `count_documents` recorre la colección: sobre los ~14M de `registros` eso son
        segundos por llamada, y el panel de recolección lo invoca en cada carga. Para un
        contador de pantalla, la estimación es la respuesta correcta.
        """
        return await self.__coleccion.estimated_document_count()
