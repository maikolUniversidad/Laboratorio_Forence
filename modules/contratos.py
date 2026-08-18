"""
El contrato que cumple todo módulo del laboratorio.

Un módulo es una unidad con **frontera dura**: expone esta interfaz y nada más. Los
demás módulos no importan sus tripas —CI lo verifica— y por eso cada uno puede
extraerse a su propio proceso el día que demuestre necesitar escalado propio, sin
reescribir a sus consumidores ([ADR 0004](../docs/adr/0004-granularidad-despliegue.md)).

## Por qué el resultado no lanza excepciones

`ResultadoModulo` lleva `ok`, y un módulo que falla devuelve `ok=False` con el motivo en
lugar de propagar la excepción. Es la misma disciplina que ya seguían los agentes:

    Si el servicio de respaldo no responde, ok=False con el motivo. Jamás se rellena
    con una respuesta plausible: un peritaje no admite relleno.

Un fallo que se propaga como excepción acaba en un 500 genérico, y el perito ve
"error interno" sin saber qué parte del análisis no se hizo. Un `ok=False` con motivo
llega al informe y queda declarado.

## Por qué el expediente va en la firma

Misma razón que en `shared/datos`: que sea imposible ejecutar trabajo de caso sin decir
sobre qué caso. `ExpedienteId` es un tipo propio, así que una cadena suelta no pasa.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from shared.datos import ExpedienteId


class ResultadoModulo(BaseModel):
    """
    Lo que devuelve todo módulo. Deliberadamente parecido a `AgentResult`: el runtime
    de agentes lo traduce sin perder información.
    """

    ok: bool
    resumen: str
    datos: dict[str, Any] = Field(default_factory=dict)
    #: Referencias a la evidencia o doctrina que sustenta el resultado. Toda afirmación
    #: sale con cita o se marca como no sustentada.
    citas: list[dict[str, Any]] = Field(default_factory=list)
    degradado: bool = False
    motivo_degradacion: str | None = None
    #: Milisegundos. Entra en el registro auditable de la ejecución.
    duracion_ms: int = 0


@runtime_checkable
class ModuloDeCaso(Protocol):
    """
    Módulo que ejecuta trabajo sobre un expediente concreto.

    Es un `Protocol` y no una clase base abstracta a propósito: un módulo no tiene que
    heredar de nada para cumplir el contrato. Eso evita que la jerarquía se convierta en
    acoplamiento — que es lo que después impide extraer el módulo a su propio repositorio.
    """

    #: Nombre del módulo en el registro. Coincide con el campo `service` del descriptor
    #: de agente, para que la ficha del roster siga siendo la interfaz publicada.
    nombre: str

    async def ejecutar(
        self, expediente: ExpedienteId, entrada: dict[str, Any]
    ) -> ResultadoModulo:
        """Trabajo del módulo. Devuelve `ok=False` antes que inventar."""
        ...


class ModuloNoImplementado:
    """
    Base de los módulos que todavía no tienen implementación.

    Diez de los dieciséis módulos eran **servicios fantasma**: declarados en `k8s/` y en
    los compose, sin código detrás, y el `agent-runtime` les despachaba por HTTP a
    puertos vacíos. El resultado era un fallo de conexión —`ConnectError` contra
    `normalization-service:8201`— que no dice nada sobre qué falta.

    Esto es lo que sustituye a aquello: el módulo existe, cumple el contrato, y declara
    con precisión que su trabajo no está construido. La diferencia práctica es que el
    perito lee *"la normalización aún no está implementada"* en vez de un error de red, y
    que eso queda en el registro de la ejecución en lugar de parecer una avería.
    """

    nombre: str = ""
    #: Qué haría este módulo cuando exista. Va en el mensaje, no solo en el docstring:
    #: quien lo lea en un log tiene que saber qué falta sin abrir el código.
    proposito: str = ""

    async def ejecutar(
        self, expediente: ExpedienteId, entrada: dict[str, Any]
    ) -> ResultadoModulo:
        return ResultadoModulo(
            ok=False,
            resumen=(
                f"El modulo '{self.nombre}' aun no esta implementado. "
                f"Cuando lo este: {self.proposito}"
            ),
            degradado=True,
            motivo_degradacion="modulo_no_implementado",
            datos={"modulo": self.nombre, "expediente": str(expediente)},
        )
