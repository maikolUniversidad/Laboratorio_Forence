"""
Reanudación tras corte: no se reprocesa lo ya hecho, y queda registro de todo.

En un laboratorio air-gapped y on-premise un corte de energía es escenario esperado, y
un caso tarda horas. Si tras un corte a las cinco horas hay que empezar de cero, el
sistema no sirve.

Y hay una segunda propiedad, que es de custodia y no de eficiencia: **tiene que quedar
registro de qué se ejecutó, cuándo, y con qué versión de modelo y de KB**. Un trabajo
perdido sin rastro es un agujero en la cadena de custodia.
"""
from __future__ import annotations

from uuid import uuid4

import pytest

from shared.datos import ExpedienteId
from shared.tareas import AlmacenDeProgreso, EstadoTarea, Etapa, TareaConCheckpoints


class AlmacenMemoria(AlmacenDeProgreso):
    def __init__(self):
        self.datos: dict[str, EstadoTarea] = {}

    async def cargar(self, tarea_id):
        return self.datos.get(tarea_id)

    async def guardar(self, estado):
        self.datos[estado.tarea_id] = estado


class RegistroMemoria:
    def __init__(self):
        self.eventos: list[tuple[str, dict]] = []

    async def anotar(self, evento, **datos):
        self.eventos.append((evento, datos))

    def tipos(self):
        return [e for e, _ in self.eventos]


class CorteDeEnergia(Exception):
    """Simula el corte a mitad de una etapa."""


@pytest.fixture
def expediente():
    return ExpedienteId(uuid4())


def _etapa(nombre: str, contador: list[str], falla_en: str | None):
    async def _ejecutar(expediente, estado):
        if nombre == falla_en:
            raise CorteDeEnergia("se fue la luz")
        contador.append(nombre)
        return {"etapa": nombre}
    return Etapa(nombre=nombre, ejecutar=_ejecutar, descripcion=f"etapa {nombre}")


def _etapas(contador: list[str], falla_en: str | None = None) -> list[Etapa]:
    """Las cuatro etapas tipicas de un caso, en orden."""
    return [
        _etapa(n, contador, falla_en)
        for n in ("ingesta", "normalizacion", "embeddings", "correlacion")
    ]


async def test_ejecucion_completa(expediente):
    hechas: list[str] = []
    almacen, registro = AlmacenMemoria(), RegistroMemoria()
    tarea = TareaConCheckpoints("t1", expediente, _etapas(hechas), almacen, registro,
                                version_modelo="llama3.1", version_kb="kb-v7")
    estado = await tarea.ejecutar()

    assert hechas == ["ingesta", "normalizacion", "embeddings", "correlacion"]
    assert estado.etapas_completadas == hechas
    assert "TAREA_COMPLETADA" in registro.tipos()


async def test_tras_un_corte_no_se_reprocesa_lo_hecho(expediente):
    """
    El caso que justifica el mecanismo entero: cinco horas de trabajo no se tiran
    porque se fue la luz en la cuarta etapa.
    """
    almacen, registro = AlmacenMemoria(), RegistroMemoria()

    # Primer intento: revienta en 'embeddings'
    hechas1: list[str] = []
    tarea = TareaConCheckpoints("t2", expediente, _etapas(hechas1, falla_en="embeddings"),
                                almacen, registro)
    with pytest.raises(CorteDeEnergia):
        await tarea.ejecutar()
    assert hechas1 == ["ingesta", "normalizacion"]

    # Segundo intento: se retoma. Las dos primeras NO se repiten.
    hechas2: list[str] = []
    tarea = TareaConCheckpoints("t2", expediente, _etapas(hechas2), almacen, registro)
    estado = await tarea.ejecutar()

    assert hechas2 == ["embeddings", "correlacion"], "reproceso trabajo ya hecho"
    assert estado.etapas_completadas == ["ingesta", "normalizacion", "embeddings", "correlacion"]
    assert "TAREA_REANUDADA" in registro.tipos()


async def test_una_etapa_fallida_detiene_la_tarea(expediente):
    """
    No se continúa con la siguiente. En un pipeline forense las etapas dependen unas de
    otras: seguir adelante produciría un análisis que parece completo y no lo está, que
    es peor que uno que falla.
    """
    hechas: list[str] = []
    almacen, registro = AlmacenMemoria(), RegistroMemoria()
    tarea = TareaConCheckpoints("t3", expediente, _etapas(hechas, falla_en="normalizacion"),
                                almacen, registro)
    with pytest.raises(CorteDeEnergia):
        await tarea.ejecutar()

    assert "correlacion" not in hechas
    assert "ETAPA_FALLIDA" in registro.tipos()


async def test_el_registro_anota_cada_etapa(expediente):
    """Qué se ejecutó y cuándo. Sin esto, un trabajo perdido no deja rastro."""
    almacen, registro = AlmacenMemoria(), RegistroMemoria()
    await TareaConCheckpoints("t4", expediente, _etapas([]), almacen, registro).ejecutar()

    tipos = registro.tipos()
    assert tipos[0] == "TAREA_INICIADA"
    assert tipos.count("ETAPA_INICIADA") == 4
    assert tipos.count("ETAPA_COMPLETADA") == 4
    assert tipos[-1] == "TAREA_COMPLETADA"


async def test_el_registro_lleva_expediente_y_versiones(expediente):
    """
    El informe declara con qué versión de modelo y de KB se produjo el análisis. Si no
    está en el registro, esa declaración no se puede sostener.
    """
    almacen, registro = AlmacenMemoria(), RegistroMemoria()
    await TareaConCheckpoints("t5", expediente, _etapas([]), almacen, registro,
                              version_modelo="llama3.1:8b", version_kb="kb-2026-08").ejecutar()

    _, inicio = registro.eventos[0]
    assert inicio["expediente_id"] == str(expediente)
    assert inicio["version_modelo"] == "llama3.1:8b"
    assert inicio["version_kb"] == "kb-2026-08"

    assert all("expediente_id" in d for _, d in registro.eventos)


async def test_al_reanudar_no_se_refrescan_las_versiones(expediente):
    """
    Se conservan las del arranque original. Si la KB cambia a mitad de una ejecución de
    seis horas, el informe tiene que declarar con cuál empezó el análisis, no con la que
    hubiera al terminar.
    """
    almacen, registro = AlmacenMemoria(), RegistroMemoria()
    tarea = TareaConCheckpoints("t6", expediente, _etapas([], falla_en="embeddings"),
                                almacen, registro, version_modelo="m1", version_kb="kb-v1")
    with pytest.raises(CorteDeEnergia):
        await tarea.ejecutar()

    # Se reanuda declarando versiones NUEVAS: deben ignorarse.
    tarea = TareaConCheckpoints("t6", expediente, _etapas([]), almacen, registro,
                                version_modelo="m2", version_kb="kb-v2")
    estado = await tarea.ejecutar()

    assert estado.version_modelo == "m1"
    assert estado.version_kb == "kb-v1"


async def test_nombres_de_etapa_duplicados_se_rechazan(expediente):
    """
    Dos etapas con el mismo nombre harían que completar una marcara la otra como hecha,
    y tras un corte el salto se comería trabajo sin avisar.
    """
    async def _f(expediente, estado):
        return None

    with pytest.raises(ValueError, match="duplicados"):
        TareaConCheckpoints(
            "t7", expediente,
            [Etapa("igual", _f), Etapa("igual", _f)],
            AlmacenMemoria(), RegistroMemoria(),
        )
