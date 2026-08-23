"""
Reanudación tras corte de energía.

En un laboratorio air-gapped y on-premise, **un corte de energía es un escenario
esperado, no excepcional**. Y un caso tarda horas. Si un corte a las cinco horas obliga a
reprocesar desde cero, el sistema no es usable.

Esto es lo que permite retomar: cada tarea larga se divide en **etapas idempotentes**, y
al completar una se anota. Tras el corte, la tarea salta las etapas ya hechas.

## Por qué las etapas tienen que ser idempotentes

Porque el checkpoint se escribe *después* de completar la etapa. Si el corte ocurre entre
terminar el trabajo y anotarlo, la etapa se repetirá. Eso es correcto y deliberado —
perder trabajo es peor que repetirlo— pero exige que repetirla dé el mismo resultado.

Es la misma disciplina que ya impone la reproducibilidad: si una etapa no es idempotente,
tampoco es reproducible, y entonces no puede alimentar un informe.

## Por qué el registro va aparte de los logs

Hay que poder decir **qué se ejecutó, cuándo, con qué versión de modelo y de base de
conocimiento**. Un trabajo que se pierde sin dejar rastro es un agujero en la cadena de
custodia, no solo cómputo desperdiciado. Por eso el registro va al log append-only y no a
los logs de aplicación, que rotan.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from shared.datos import ExpedienteId

logger = logging.getLogger("shared.tareas.checkpoint")


@dataclass(slots=True)
class Etapa:
    """Una etapa idempotente de una tarea larga."""

    nombre: str
    ejecutar: Callable[..., Awaitable[Any]]
    #: Descripción que va al registro auditable. Si está vacía, el registro dirá el
    #: nombre y poco más, y dentro de dos años eso no explica nada.
    descripcion: str = ""


@dataclass(slots=True)
class EstadoTarea:
    """Progreso de una ejecución. Se persiste tras cada etapa."""

    tarea_id: str
    expediente_id: str
    etapas_completadas: list[str] = field(default_factory=list)
    resultados: dict[str, Any] = field(default_factory=dict)
    #: Versiones vigentes al arrancar. Se congelan aquí: si la KB cambia a mitad de una
    #: ejecución de seis horas, el informe tiene que declarar con cuál se produjo, no
    #: con la que hubiera al terminar.
    version_modelo: str = ""
    version_kb: str = ""


class AlmacenDeProgreso:
    """
    Persistencia del progreso. La implementación real va sobre MongoDB.

    Se define como interfaz para que la tarea no dependa del almacén: en pruebas se usa
    una en memoria, y eso permite probar la reanudación sin levantar nada.
    """

    async def cargar(self, tarea_id: str) -> EstadoTarea | None:  # pragma: no cover
        raise NotImplementedError

    async def guardar(self, estado: EstadoTarea) -> None:  # pragma: no cover
        raise NotImplementedError


class RegistroAuditable:
    """Bitácora append-only de ejecuciones."""

    async def anotar(self, evento: str, **datos: Any) -> None:  # pragma: no cover
        raise NotImplementedError


class TareaConCheckpoints:
    """
    Ejecuta etapas en orden, saltando las ya completadas.

    Si una etapa falla, **se detiene ahí y conserva el progreso**. No se continúa con la
    siguiente: en un pipeline forense las etapas dependen unas de otras, y seguir
    adelante produciría un análisis que parece completo y no lo está — que es peor que
    uno que falla.
    """

    def __init__(
        self,
        tarea_id: str,
        expediente: ExpedienteId,
        etapas: list[Etapa],
        almacen: AlmacenDeProgreso,
        registro: RegistroAuditable,
        *,
        version_modelo: str = "",
        version_kb: str = "",
    ) -> None:
        self.tarea_id = tarea_id
        self.expediente = expediente
        self.etapas = etapas
        self._almacen = almacen
        self._registro = registro
        self._version_modelo = version_modelo
        self._version_kb = version_kb

        nombres = [e.nombre for e in etapas]
        if len(nombres) != len(set(nombres)):
            # Dos etapas con el mismo nombre harían que completar una marcara la otra
            # como hecha, y el salto tras un corte se comería trabajo sin avisar.
            raise ValueError(f"Nombres de etapa duplicados en la tarea {tarea_id}: {nombres}")

    async def ejecutar(self) -> EstadoTarea:
        estado = await self._almacen.cargar(self.tarea_id)
        if estado is None:
            estado = EstadoTarea(
                tarea_id=self.tarea_id,
                expediente_id=str(self.expediente),
                version_modelo=self._version_modelo,
                version_kb=self._version_kb,
            )
            await self._registro.anotar(
                "TAREA_INICIADA",
                tarea_id=self.tarea_id, expediente_id=str(self.expediente),
                etapas=[e.nombre for e in self.etapas],
                version_modelo=estado.version_modelo, version_kb=estado.version_kb,
            )
        else:
            await self._registro.anotar(
                "TAREA_REANUDADA",
                tarea_id=self.tarea_id, expediente_id=str(self.expediente),
                completadas=list(estado.etapas_completadas),
                # Las versiones NO se refrescan al reanudar: se conservan las del
                # arranque original. El informe declara con qué se produjo el analisis,
                # y ese analisis empezo con estas.
                version_modelo=estado.version_modelo, version_kb=estado.version_kb,
            )

        for etapa in self.etapas:
            if etapa.nombre in estado.etapas_completadas:
                logger.info("[%s] etapa '%s' ya completada, se salta",
                            self.tarea_id, etapa.nombre)
                continue

            await self._registro.anotar(
                "ETAPA_INICIADA",
                tarea_id=self.tarea_id, expediente_id=str(self.expediente),
                etapa=etapa.nombre, descripcion=etapa.descripcion,
            )
            try:
                resultado = await etapa.ejecutar(self.expediente, estado)
            except Exception as err:  # noqa: BLE001
                await self._registro.anotar(
                    "ETAPA_FALLIDA",
                    tarea_id=self.tarea_id, expediente_id=str(self.expediente),
                    etapa=etapa.nombre, error=f"{type(err).__name__}: {err}",
                )
                # El progreso ya guardado se conserva: al reintentar, se retoma desde
                # esta etapa y no desde el principio.
                logger.error("[%s] etapa '%s' fallo: %s", self.tarea_id, etapa.nombre, err)
                raise

            estado.resultados[etapa.nombre] = resultado
            estado.etapas_completadas.append(etapa.nombre)
            # El checkpoint se escribe DESPUES del trabajo. Si el corte cae entre ambos,
            # la etapa se repite — que es correcto, porque es idempotente, y perder
            # trabajo seria peor que repetirlo.
            await self._almacen.guardar(estado)
            await self._registro.anotar(
                "ETAPA_COMPLETADA",
                tarea_id=self.tarea_id, expediente_id=str(self.expediente),
                etapa=etapa.nombre,
            )

        await self._registro.anotar(
            "TAREA_COMPLETADA",
            tarea_id=self.tarea_id, expediente_id=str(self.expediente),
            etapas=list(estado.etapas_completadas),
            version_modelo=estado.version_modelo, version_kb=estado.version_kb,
        )
        return estado
