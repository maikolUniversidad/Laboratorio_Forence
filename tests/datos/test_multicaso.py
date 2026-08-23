"""
El cruce entre expedientes: la excepción autorizada, y sus condiciones.

`shared/datos/multicaso.py` es **la única ruta del sistema que lee a través de
expedientes**. El resto de la capa de datos existe para impedirlo; esta lo permite, y
por eso es la que más pruebas necesita — no la que menos.

Lo que la hace defendible es una sola regla: **devuelve el puntero, nunca el
contenido**. Revela que un NIT aparece en otro expediente, no los datos de ese
expediente. Si esa propiedad se rompe, el cruce deja de ser una correlación admisible y
pasa a ser un volcado de prueba de un caso dentro de otro.
"""
from __future__ import annotations

from dataclasses import fields
from uuid import uuid4

import pytest

from shared.datos import ExpedienteId
from shared.datos.multicaso import (
    ROLES_AUTORIZADOS,
    Coincidencia,
    ConsultaMultiCaso,
    NoAutorizado,
)


class RegistroEspia:
    def __init__(self):
        self.eventos: list[tuple[str, dict]] = []

    async def registrar(self, evento, **datos):
        self.eventos.append((evento, datos))

    def tipos(self):
        return [e for e, _ in self.eventos]


class ColeccionEntidades:
    """Devuelve una entidad que aparece en tres expedientes distintos."""

    def __init__(self, apariciones=None, proyeccion_recibida=None):
        self.apariciones = apariciones
        self.filtros: list[dict] = []
        self.proyecciones: list[dict] = []

    async def find_one(self, filtro, proyeccion=None):
        self.filtros.append(filtro)
        self.proyecciones.append(proyeccion)
        if self.apariciones is None:
            return None
        return {
            "_id": "ent-1",
            "documento": {"numero": "900123456"},
            "expedientes": self.apariciones,
            # Campos que NO deben salir: si la proyección fuera ancha, estos
            # llegarían a memoria del proceso y de ahí al resultado.
            "nombre_canonico": "CONSTRUCTORA XYZ S.A.S.",
            "notas_internas": "investigada en el caso B por sobrecostos",
        }


class BaseEspia(dict):
    def __init__(self, coleccion):
        super().__init__()
        self["entidades"] = coleccion


@pytest.fixture
def expedientes():
    return [ExpedienteId(uuid4()) for _ in range(3)]


@pytest.fixture
def apariciones(expedientes):
    return [
        {"expediente_id": str(e), "primera_aparicion": f"2026-0{i + 1}-01", "origen": "ufdr"}
        for i, e in enumerate(expedientes)
    ]


def _consulta(apariciones=None):
    coleccion = ColeccionEntidades(apariciones)
    registro = RegistroEspia()
    return ConsultaMultiCaso(BaseEspia(coleccion), registro), coleccion, registro


# ── La regla que lo hace defendible ──────────────────────────────────────────

async def test_devuelve_el_puntero_y_nunca_el_contenido(expedientes, apariciones):
    """
    El resultado dice *dónde más aparece*, no *qué dice ese expediente*. Es la
    propiedad que separa una correlación admisible de un volcado de prueba de un caso
    dentro de otro.
    """
    consulta, _, _ = _consulta(apariciones)
    resultado = await consulta.coincidencias_de_entidad(
        documento="900123456", expedientes=expedientes,
        actor_id="p1", actor_rol="perito_senior", dispositivo_id="d1",
    )

    assert len(resultado) == 3
    campos = {f.name for f in fields(Coincidencia)}
    # Si alguien añade un campo aquí, que sea una decisión consciente y no un
    # descuido: cada campo nuevo es una vía para que se filtre contenido ajeno.
    assert campos == {"entidad_id", "documento", "expediente_id", "primera_aparicion"}

    for c in resultado:
        texto = " ".join(str(getattr(c, n)) for n in campos)
        assert "CONSTRUCTORA" not in texto
        assert "sobrecostos" not in texto


async def test_la_proyeccion_es_estrecha(expedientes, apariciones):
    """
    Se piden exactamente los campos del puntero. Traer el documento entero y filtrar
    en Python dejaría contenido ajeno pasando por memoria del proceso, que es media
    fuga.
    """
    consulta, coleccion, _ = _consulta(apariciones)
    await consulta.coincidencias_de_entidad(
        documento="900123456", expedientes=expedientes,
        actor_id="p1", actor_rol="perito_senior", dispositivo_id="d1",
    )
    proyeccion = coleccion.proyecciones[-1]
    assert set(proyeccion) == {"_id", "documento.numero", "expedientes"}


async def test_solo_devuelve_expedientes_del_ambito_pedido(expedientes, apariciones):
    """
    La entidad aparece en tres, pero se piden dos: el tercero no puede colarse. Si se
    colara, el perito vería la existencia de un caso que no pidió consultar.
    """
    consulta, _, _ = _consulta(apariciones)
    resultado = await consulta.coincidencias_de_entidad(
        documento="900123456", expedientes=expedientes[:2],
        actor_id="p1", actor_rol="supervisor", dispositivo_id="d1",
    )
    devueltos = {c.expediente_id for c in resultado}
    assert devueltos == {str(expedientes[0]), str(expedientes[1])}
    assert str(expedientes[2]) not in devueltos


# ── Las condiciones ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("rol", ["perito_junior", "auditor", "abogado", "desconocido", ""])
async def test_un_rol_sin_potestad_no_puede_cruzar(expedientes, apariciones, rol):
    """
    Ver una coincidencia entre casos es una capacidad distinta de leer un caso, y más
    estrecha. El abogado interno consulta su expediente; no cruza.
    """
    consulta, _, _ = _consulta(apariciones)
    with pytest.raises(NoAutorizado, match="no puede cruzar expedientes"):
        await consulta.coincidencias_de_entidad(
            documento="900123456", expedientes=expedientes,
            actor_id="x", actor_rol=rol, dispositivo_id="d1",
        )


@pytest.mark.parametrize("rol", sorted(ROLES_AUTORIZADOS))
async def test_los_roles_autorizados_si_cruzan(expedientes, apariciones, rol):
    consulta, _, _ = _consulta(apariciones)
    resultado = await consulta.coincidencias_de_entidad(
        documento="900123456", expedientes=expedientes,
        actor_id="x", actor_rol=rol, dispositivo_id="d1",
    )
    assert len(resultado) == 3


async def test_no_existe_cruzar_contra_todos(expedientes, apariciones):
    """
    No hay ámbito implícito. Si el perito quiere cruzar contra el acervo entero, tiene
    que declararlo expediente a expediente — para que el log diga contra qué se cruzó.
    """
    consulta, _, _ = _consulta(apariciones)
    with pytest.raises(ValueError, match="lista explicita"):
        await consulta.coincidencias_de_entidad(
            documento="900123456", expedientes=[],
            actor_id="p1", actor_rol="perito_senior", dispositivo_id="d1",
        )


async def test_entidad_inexistente_devuelve_vacio(expedientes):
    consulta, _, registro = _consulta(apariciones=None)
    assert await consulta.coincidencias_de_entidad(
        documento="000", expedientes=expedientes,
        actor_id="p1", actor_rol="perito_senior", dispositivo_id="d1",
    ) == []


# ── Auditoría ────────────────────────────────────────────────────────────────

async def test_el_cruce_se_audita_como_cruce(expedientes, apariciones):
    """
    Con su propio tipo de evento, no confundido con una consulta normal: quien revise el
    log tiene que poder aislar los cruces sin leerlos uno a uno.
    """
    consulta, _, registro = _consulta(apariciones)
    await consulta.coincidencias_de_entidad(
        documento="900123456", expedientes=expedientes,
        actor_id="p1", actor_rol="perito_senior", dispositivo_id="portatil-03",
    )
    assert registro.tipos() == ["MULTICASO_CONSULTA"]
    _, datos = registro.eventos[0]
    assert datos["actor_id"] == "p1"
    assert datos["dispositivo_id"] == "portatil-03"
    assert datos["expedientes_consultados"] == [str(e) for e in expedientes]
    assert datos["coincidencias"] == 3
    assert datos["resultado"] == "concedido"


async def test_el_intento_denegado_tambien_se_audita(expedientes, apariciones):
    """
    Diez rechazos seguidos contra expedientes ajenos son la señal, y solo existe si se
    registra. Un control que solo apunta los éxitos no detecta a quien lo está probando.
    """
    consulta, _, registro = _consulta(apariciones)
    with pytest.raises(NoAutorizado):
        await consulta.coincidencias_de_entidad(
            documento="900123456", expedientes=expedientes,
            actor_id="curioso", actor_rol="perito_junior", dispositivo_id="d9",
        )
    assert registro.tipos() == ["MULTICASO_DENEGADO"]
    _, datos = registro.eventos[0]
    assert datos["resultado"] == "denegado"
    assert datos["actor_id"] == "curioso"
    assert datos["dispositivo_id"] == "d9"


async def test_se_audita_antes_de_lanzar(expedientes, apariciones):
    """
    El registro no puede depender de que quien llama capture la excepción y lo apunte
    después: si el proceso muere, el intento tiene que constar igual.
    """
    consulta, coleccion, registro = _consulta(apariciones)
    with pytest.raises(NoAutorizado):
        await consulta.coincidencias_de_entidad(
            documento="900123456", expedientes=expedientes,
            actor_id="x", actor_rol="auditor", dispositivo_id="d1",
        )
    assert registro.eventos, "no se audito el intento denegado"
    assert coleccion.filtros == [], "consulto la base pese a no estar autorizado"


# ── Normalización ────────────────────────────────────────────────────────────

async def test_el_documento_se_busca_normalizado(expedientes, apariciones):
    """
    El mismo NIT llega con espacios de un formulario. Si no se normaliza, la consulta
    no encuentra nada y el perito concluye que no hay coincidencias — que es peor que
    un error.
    """
    consulta, coleccion, _ = _consulta(apariciones)
    await consulta.coincidencias_de_entidad(
        documento="  900123456  ", expedientes=expedientes,
        actor_id="p1", actor_rol="perito_senior", dispositivo_id="d1",
    )
    assert coleccion.filtros[-1] == {"documento.numero": "900123456"}


# ── El módulo no se reexporta por descuido ───────────────────────────────────

def test_el_cruce_no_se_reexporta_desde_shared_datos():
    """
    Hay que importarlo por su nombre, `shared.datos.multicaso`, para que quien lo use se
    vea en el diff. Si estuviera en el `__init__`, se colaría en un import automático.
    """
    import shared.datos as paquete

    assert "ConsultaMultiCaso" not in paquete.__all__
    assert not hasattr(paquete, "ConsultaMultiCaso")
