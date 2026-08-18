"""
Aislamiento por expediente: ninguna ruta de acceso puede cruzar expedientes.

**Esta suite es bloqueante.** Si no pasa, no se despliega nada. No es una prueba de
funcionalidad: es la diferencia entre prueba admisible e inadmisible, y un fallo aquí
significa que el laboratorio puede filtrar evidencia de un caso a otro.

Cada prueba intenta cruzar por una vía distinta y verifica que falla. Se comprueba el
**filtro construido**, no el resultado de una consulta: si el filtro sale correcto, Mongo
no tiene forma de devolver documentos ajenos, y así la suite corre en milisegundos y sin
depender de un contenedor. La verificación contra un Mongo real —que el validador de
esquema rechaza documentos sin expediente— va aparte, en las pruebas de integración del
Bloque 8.
"""
from __future__ import annotations

from uuid import uuid4

import pytest

from shared.datos import ExpedienteId, FiltroInvalido, RepositorioEvidencia
from shared.datos.repositorio import RepositorioCorpus


# ── Doble de prueba: apunta los filtros que recibiría Mongo ──────────────────

class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *_a, **_k):
        return self

    async def to_list(self, length=None):
        return self._docs[:length]


class ColeccionEspia:
    """Registra cada filtro que le llega. No consulta nada."""

    def __init__(self):
        self.filtros: list[dict] = []
        self.insertados: list[dict] = []

    def find(self, filtro, proyeccion=None):
        self.filtros.append(filtro)
        return _Cursor([])

    async def find_one(self, filtro, proyeccion=None):
        self.filtros.append(filtro)
        return None

    async def count_documents(self, filtro):
        self.filtros.append(filtro)
        return 0

    async def insert_one(self, doc):
        self.insertados.append(doc)
        return type("R", (), {"inserted_id": "id"})()

    async def insert_many(self, docs):
        self.insertados.extend(docs)
        return type("R", (), {"inserted_ids": ["id"] * len(docs)})()

    async def update_one(self, filtro, cambios):
        self.filtros.append(filtro)
        return type("R", (), {"modified_count": 0})()

    async def estimated_document_count(self):
        return 0


class BaseEspia(dict):
    def __getitem__(self, nombre):
        if nombre not in self:
            super().__setitem__(nombre, ColeccionEspia())
        return super().__getitem__(nombre)


class RepoAlertas(RepositorioEvidencia):
    coleccion = "alertas"


class RepoRegistros(RepositorioCorpus):
    coleccion = "registros"


@pytest.fixture
def base():
    return BaseEspia()


@pytest.fixture
def repo(base):
    return RepoAlertas(base)


@pytest.fixture
def espia(base):
    return base["alertas"]


def _expediente() -> ExpedienteId:
    return ExpedienteId(uuid4())


def _filtro_contiene_expediente(filtro: dict, expediente: ExpedienteId) -> bool:
    """El expediente aparece a primer nivel, directo o dentro del `$and`."""
    if filtro.get("expediente_id") == str(expediente):
        return True
    return any(
        c.get("expediente_id") == str(expediente)
        for c in filtro.get("$and", [])
        if isinstance(c, dict)
    )


# ── Toda lectura lleva el expediente ─────────────────────────────────────────

@pytest.mark.parametrize("operacion", ["buscar", "buscar_uno", "contar"])
async def test_toda_lectura_filtra_por_expediente(repo, espia, operacion):
    exp = _expediente()
    await getattr(repo, operacion)(exp)
    assert espia.filtros, f"{operacion} no emitio ningun filtro"
    assert _filtro_contiene_expediente(espia.filtros[-1], exp)


async def test_el_filtro_del_modulo_no_reemplaza_al_del_expediente(repo, espia):
    """El filtro propio se combina con `$and`; solo puede restringir, nunca ampliar."""
    exp = _expediente()
    await repo.buscar(exp, {"severidad": "CRITICAL"})
    filtro = espia.filtros[-1]
    assert _filtro_contiene_expediente(filtro, exp)
    assert {"severidad": "CRITICAL"} in filtro["$and"]


# ── Los intentos de cruzar ───────────────────────────────────────────────────

async def test_no_se_puede_pasar_otro_expediente_en_el_filtro(repo):
    """
    El intento más directo. Se rechaza en vez de devolver cero resultados en
    silencio: quien lo escribió está eludiendo la capa o no la ha entendido, y las dos
    cosas hay que verlas.
    """
    with pytest.raises(FiltroInvalido, match="lo inyecta el repositorio"):
        await repo.buscar(_expediente(), {"expediente_id": str(uuid4())})


async def test_no_se_admite_where_ni_expr(repo):
    """`$where` y `$expr` ejecutan expresiones en el motor: vía conocida para eludir filtros."""
    for operador in ("$where", "$expr"):
        with pytest.raises(FiltroInvalido, match="eludir"):
            await repo.buscar(_expediente(), {operador: "function() { return true; }"})


async def test_un_or_no_amplia_el_alcance(repo, espia):
    """
    `$or` sí se admite —hay usos legítimos— porque el `$and` de primer nivel lo contiene:
    el expediente sigue siendo obligatorio para toda rama del `$or`.
    """
    exp = _expediente()
    ajeno = str(uuid4())
    await repo.buscar(exp, {"$or": [{"severidad": "HIGH"}, {"caso_ref": ajeno}]})
    filtro = espia.filtros[-1]
    assert "$and" in filtro
    assert filtro["$and"][0] == {"expediente_id": str(exp)}


async def test_una_cadena_no_sirve_como_expediente(repo):
    """
    Sin tipo propio, `buscar(request.case_id)` compila y parece correcto. Con él, la
    conversión es explícita y visible — y es donde se comprueba el acceso del perito.
    """
    with pytest.raises(TypeError, match="ExpedienteId"):
        await repo.buscar("550e8400-e29b-41d4-a716-446655440000")


async def test_una_cadena_vacia_no_sirve_como_expediente(repo):
    """Un expediente vacío sería un filtro que no filtra."""
    with pytest.raises(TypeError):
        await repo.buscar("")
    with pytest.raises(ValueError, match="vacio"):
        ExpedienteId.desde_texto("   ")


async def test_none_no_sirve_como_expediente(repo):
    with pytest.raises(TypeError):
        await repo.buscar(None)


# ── Escritura ────────────────────────────────────────────────────────────────

async def test_la_insercion_fuerza_el_expediente(repo, espia):
    """
    Se sobrescribe el campo en lugar de confiar en que venga: un documento con el
    expediente equivocado es peor que uno sin él, porque pasa desapercibido.
    """
    exp = _expediente()
    await repo.insertar(exp, {"titulo": "x", "expediente_id": str(uuid4())})
    assert espia.insertados[-1]["expediente_id"] == str(exp)


async def test_la_insercion_masiva_marca_todos(repo, espia):
    exp = _expediente()
    await repo.insertar_muchos(exp, [{"n": i} for i in range(5)])
    assert len(espia.insertados) == 5
    assert all(d["expediente_id"] == str(exp) for d in espia.insertados)


async def test_no_se_puede_mover_un_documento_de_expediente(repo):
    """Cambiar el expediente por actualización rompería la custodia sin dejar rastro."""
    with pytest.raises(FiltroInvalido, match="rompe la custodia"):
        await repo.actualizar_uno(
            _expediente(), {"_id": "x"}, {"$set": {"expediente_id": str(uuid4())}}
        )


async def test_la_actualizacion_filtra_por_expediente(repo, espia):
    exp = _expediente()
    await repo.actualizar_uno(exp, {"_id": "x"}, {"$set": {"estado": "VALIDATED"}})
    assert _filtro_contiene_expediente(espia.filtros[-1], exp)


# ── El corpus público es el otro espacio, y no lleva expediente ──────────────

async def test_el_corpus_no_acepta_expediente(base):
    """
    Que sean dos clases y no un parámetro opcional es el punto: el corpus es
    case-agnostic, y marcarlo con expediente obligaría a duplicar 14M de registros por
    caso. Pasarle uno es un error de concepto y tiene que fallar.
    """
    repo = RepoRegistros(base)
    with pytest.raises(TypeError):
        await repo.buscar(_expediente(), {"fuente": "secop"})


async def test_el_corpus_no_hereda_de_evidencia():
    """Ninguna confusión posible entre los dos espacios por herencia."""
    assert not issubclass(RepositorioCorpus, RepositorioEvidencia)
    assert not issubclass(RepositorioEvidencia, RepositorioCorpus)


# ── La colección no se expone ────────────────────────────────────────────────

async def test_el_repositorio_no_expone_la_coleccion(repo):
    """
    Si un módulo pudiera alcanzar la colección, podría emitir un `find` crudo saltándose
    la inyección — y toda esta suite dejaría de significar nada.
    """
    publicos = [a for a in dir(repo) if not a.startswith("_")]
    for atributo in publicos:
        valor = getattr(repo, atributo)
        assert not isinstance(valor, ColeccionEspia), (
            f"'{atributo}' expone la coleccion: un modulo podria consultar sin filtro"
        )
