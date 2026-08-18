"""
Cruce entre expedientes — la excepción autorizada al aislamiento.

El sistema **necesita** cruzar expedientes: es la capacidad del módulo `multi_case`, y el
código ya la ejerce hoy en `correlation-service`:

    MATCH (e:Entity)-[r]-(other:Entity)
    WHERE e.id IN $entity_ids AND other.case_id <> $case_id

Un aislamiento que lo impidiera del todo romperia esa capacidad. Así que el cruce existe,
pero **por una puerta distinta y con nombre distinto**: este módulo. Nadie llega aquí sin
querer, y quien lo importe se ve en el diff.

Lo que hace defendible el cruce es una sola regla:

    Devuelve el PUNTERO, nunca el CONTENIDO.

El resultado es *"el NIT 900123456 también aparece en el expediente X"*. No los datos del
expediente X, ni un extracto, ni el nombre del caso. Para ver ese contenido hay que abrir
el expediente X por la vía normal, con su propia autorización y su propia auditoría.

Esa distinción es lo que separa una correlación admisible de un volcado de prueba de un
caso dentro de otro.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

from .expediente import ExpedienteId

logger = logging.getLogger("shared.datos.multicaso")

#: Roles con potestad para cruzar expedientes. Es más estrecho que quien puede consultar:
#: ver una coincidencia entre casos es una capacidad distinta de leer un caso.
ROLES_AUTORIZADOS = frozenset({"perito_senior", "supervisor"})


class NoAutorizado(PermissionError):
    """El actor no puede cruzar expedientes."""


@dataclass(frozen=True, slots=True)
class Coincidencia:
    """
    Un puntero. **Deliberadamente pobre.**

    No lleva nombre del caso, ni extracto, ni ningún dato del expediente ajeno. Si en
    algún momento hace falta añadir un campo aquí, eso es señal de que la petición
    quiere contenido y hay que abrir el otro expediente como corresponde.
    """

    entidad_id: str
    documento: str              # NIT o cédula normalizado: la llave que coincide
    expediente_id: str          # dónde más aparece
    primera_aparicion: str      # ISO-8601


class RegistroAuditoria(Protocol):
    """Lo mínimo que este módulo necesita del audit log."""

    async def registrar(self, evento: str, **datos) -> None: ...


class ConsultaMultiCaso:
    """
    Busca coincidencias de entidad entre expedientes.

    Cuatro condiciones, y ninguna es opcional:

    1. Lista **explícita** de expedientes. No hay "todos": si el perito quiere cruzar
       contra el acervo entero, tiene que decir contra cuáles.
    2. Actor con rol autorizado.
    3. El cruce queda **auditado como cruce**, con su propio tipo de evento — no se
       confunde con una consulta normal en la revisión del log.
    4. Sólo se devuelven punteros.
    """

    def __init__(self, base, auditoria: RegistroAuditoria) -> None:
        self.__entidades = base["entidades"]
        self.__auditoria = auditoria

    async def coincidencias_de_entidad(
        self,
        *,
        documento: str,
        expedientes: list[ExpedienteId],
        actor_id: str,
        actor_rol: str,
        dispositivo_id: str,
    ) -> list[Coincidencia]:
        if actor_rol not in ROLES_AUTORIZADOS:
            # Se audita también el intento denegado: diez rechazos seguidos contra
            # expedientes ajenos es la señal, y sólo existe si se registra.
            await self.__auditoria.registrar(
                "MULTICASO_DENEGADO",
                actor_id=actor_id, actor_rol=actor_rol,
                dispositivo_id=dispositivo_id, documento=documento,
                resultado="denegado",
            )
            raise NoAutorizado(
                f"El rol '{actor_rol}' no puede cruzar expedientes. "
                f"Autorizados: {sorted(ROLES_AUTORIZADOS)}"
            )

        if not expedientes:
            raise ValueError(
                "Indica la lista explicita de expedientes a cruzar. No existe 'todos': "
                "un cruce contra el acervo completo tiene que declararse expediente a "
                "expediente para que el log diga contra que se cruzo."
            )

        ambito = [str(e) for e in expedientes]

        # Proyección estrecha a propósito: se piden exactamente los campos del puntero.
        # Traer el documento entero y filtrar en Python dejaría contenido ajeno pasando
        # por memoria del proceso, que es media fuga.
        documento_normalizado = documento.strip()
        entidad = await self.__entidades.find_one(
            {"documento.numero": documento_normalizado},
            {"_id": 1, "documento.numero": 1, "expedientes": 1},
        )
        if not entidad:
            return []

        coincidencias = [
            Coincidencia(
                entidad_id=str(entidad["_id"]),
                documento=entidad["documento"]["numero"],
                expediente_id=aparicion["expediente_id"],
                primera_aparicion=str(aparicion.get("primera_aparicion", "")),
            )
            for aparicion in entidad.get("expedientes", [])
            if aparicion.get("expediente_id") in ambito
        ]

        await self.__auditoria.registrar(
            "MULTICASO_CONSULTA",
            actor_id=actor_id, actor_rol=actor_rol,
            dispositivo_id=dispositivo_id, documento=documento_normalizado,
            expedientes_consultados=ambito,
            coincidencias=len(coincidencias),
            resultado="concedido",
        )
        logger.info(
            "Cruce multicaso: actor=%s documento=%s ambito=%d coincidencias=%d",
            actor_id, documento_normalizado, len(ambito), len(coincidencias),
        )
        return coincidencias
