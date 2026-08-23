"""
Caminos de error y de fallo cerrado de la capa de datos.

Las pruebas de `test_aislamiento_expediente.py` cubren el camino feliz y los intentos de
cruzar. Estas cubren lo que queda y que también importa: los mensajes de error, el
espacio del corpus público, y que el cliente de Mongo **no arranque sin configuración**.

No son pruebas de relleno. Cada una cubre una rama que, si se rompe, falla en silencio:
un error mudo que no dice qué convertir, un repositorio de corpus que acepta expediente
por accidente, o un cliente que apunta a `localhost` porque nadie declaró la URL.
"""
from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from shared.datos import ExpedienteId
from shared.datos.repositorio import RepositorioCorpus, RepositorioEvidencia

# ── ExpedienteId ─────────────────────────────────────────────────────────────

def test_desde_texto_acepta_uuid_valido():
    e = ExpedienteId.desde_texto("550e8400-e29b-41d4-a716-446655440000")
    assert isinstance(e.valor, UUID)
    assert str(e) == "550e8400-e29b-41d4-a716-446655440000"


def test_desde_texto_tolera_espacios():
    """Un identificador copiado de un formulario trae espacios; no es motivo de error."""
    assert ExpedienteId.desde_texto("  550e8400-e29b-41d4-a716-446655440000  ")


@pytest.mark.parametrize("basura", ["no-soy-uuid", "12345", "550e8400-e29b"])
def test_desde_texto_rechaza_lo_que_no_es_uuid(basura):
    with pytest.raises(ValueError, match="no es un identificador de expediente valido"):
        ExpedienteId.desde_texto(basura)


@pytest.mark.parametrize("vacio", ["", "   ", None, 123])
def test_desde_texto_rechaza_vacio_y_no_cadenas(vacio):
    with pytest.raises(ValueError, match="vacio"):
        ExpedienteId.desde_texto(vacio)


def test_el_error_de_tipo_dice_que_hacer():
    """
    Un mensaje que solo diga "tipo incorrecto" obliga a leer el código. Este nombra la
    conversión explícita, que es justo el punto donde hay que comprobar el acceso del
    perito.
    """
    with pytest.raises(TypeError, match="desde_texto"):
        ExpedienteId("550e8400-e29b-41d4-a716-446655440000")


def test_es_inmutable_y_comparable():
    """
    Se usa como llave de aislamiento: si se pudiera mutar tras construirlo, una
    referencia compartida podría cambiar de expediente a mitad de una operación.
    """
    v = uuid4()
    a, b = ExpedienteId(v), ExpedienteId(v)
    assert a == b and hash(a) == hash(b)
    # `frozen=True` de dataclass lanza FrozenInstanceError, que hereda de
    # AttributeError. Se nombra la concreta: pytest.raises(Exception) pasaria
    # tambien si el fallo fuera cualquier otro y la prueba dejaria de significar nada.
    from dataclasses import FrozenInstanceError

    with pytest.raises(FrozenInstanceError):
        a.valor = uuid4()  # type: ignore[misc]


def test_repr_incluye_el_identificador():
    """El log de un fallo tiene que decir de qué expediente hablaba."""
    v = uuid4()
    assert str(v) in repr(ExpedienteId(v))


# ── RepositorioCorpus: el otro espacio de datos ──────────────────────────────

class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *_a, **_k):
        return self

    async def to_list(self, length=None):
        return self._docs[:length]


class ColeccionCorpus:
    def __init__(self, docs=None):
        self.docs = docs or []
        self.filtros: list[dict] = []
        self.ordenes: list = []

    def find(self, filtro, proyeccion=None):
        self.filtros.append(filtro)
        return _Cursor(self.docs)

    async def find_one(self, filtro, proyeccion=None):
        self.filtros.append(filtro)
        return self.docs[0] if self.docs else None

    async def estimated_document_count(self):
        return 14_000_000

    # Los repositorios de evidencia tambien se prueban aqui (ramas de error de
    # escritura), asi que el doble cubre las dos superficies.
    async def insert_one(self, doc):
        self.docs.append(doc)
        return type("R", (), {"inserted_id": "id"})()

    async def insert_many(self, docs):
        self.docs.extend(docs)
        return type("R", (), {"inserted_ids": ["id"] * len(docs)})()

    async def update_one(self, filtro, cambios):
        self.filtros.append(filtro)
        return type("R", (), {"modified_count": 0})()


class BaseEspia(dict):
    def __getitem__(self, n):
        if n not in self:
            super().__setitem__(n, ColeccionCorpus())
        return super().__getitem__(n)


class RepoRegistros(RepositorioCorpus):
    coleccion = "registros"


@pytest.fixture
def base():
    return BaseEspia()


@pytest.fixture
def corpus(base):
    return RepoRegistros(base)


async def test_el_corpus_consulta_sin_expediente(corpus, base):
    """
    Es la diferencia de fondo con el espacio de evidencia: SECOP se raspa una vez y
    sirve a N expedientes. Marcarlo con expediente obligaría a duplicar 14M de
    registros por caso.
    """
    await corpus.buscar({"fuente": "secop"})
    assert base["registros"].filtros[-1] == {"fuente": "secop"}
    assert "expediente_id" not in base["registros"].filtros[-1]


async def test_el_corpus_admite_filtro_vacio(corpus, base):
    await corpus.buscar()
    assert base["registros"].filtros[-1] == {}


async def test_el_corpus_admite_orden(corpus, base):
    resultado = await corpus.buscar({"fuente": "secop"}, orden=[("fecha", -1)], limite=5)
    assert resultado == []


async def test_buscar_uno_en_el_corpus(corpus, base):
    base["registros"].docs = [{"hash_registro": "abc"}]
    assert await corpus.buscar_uno({"hash_registro": "abc"}) == {"hash_registro": "abc"}


async def test_existe_hash_es_la_deduplicacion_de_ingesta(corpus, base):
    """
    Se apoya en el índice único sobre `hash_registro`, que ya era único en SQLite. Es la
    consulta más caliente del pipeline: se hace una vez por registro sobre 14M.
    """
    assert await corpus.existe_hash("nuevo") is False
    base["registros"].docs = [{"_id": 1}]
    assert await corpus.existe_hash("repetido") is True


async def test_estimar_total_no_recorre_la_coleccion(corpus):
    """
    `count_documents` recorre la colección: sobre 14M son segundos por llamada, y el
    panel de recolección lo invoca en cada carga. Para un contador de pantalla, la
    estimación desde metadatos es la respuesta correcta.
    """
    assert await corpus.estimar_total() == 14_000_000


# ── El cliente falla cerrado ─────────────────────────────────────────────────

def test_sin_mongo_url_el_cliente_no_arranca(monkeypatch):
    """
    Misma regla inderogable que TLS y las claves JWT: configuración ausente no degrada.
    Un valor por defecto apuntando a `localhost` sería peor que fallar, porque
    escribiría en una base equivocada sin avisar.
    """
    from shared.datos import cliente

    monkeypatch.setattr(cliente, "MONGO_URL", "")
    with pytest.raises(RuntimeError, match="no esta definida"):
        cliente._exigir_url()


def test_con_mongo_url_devuelve_la_url(monkeypatch):
    from shared.datos import cliente

    monkeypatch.setattr(cliente, "MONGO_URL", "mongodb://mongodb:27017/lab")
    assert cliente._exigir_url() == "mongodb://mongodb:27017/lab"


def test_hay_cliente_sincrono_y_asincrono():
    """
    Dos, y el síncrono no es un resto de código antiguo: es la elección del ADR 0006
    para los workers, donde el trabajo es CPU-bound y `async` no compra nada.
    """
    from shared.datos import cliente

    assert callable(cliente.cliente_async)
    assert callable(cliente.cliente_sync)


# ── Ramas de error del repositorio de evidencia ──────────────────────────────

class RepoAlertas(RepositorioEvidencia):
    coleccion = "alertas"


async def test_insertar_rechaza_una_cadena_como_expediente(base):
    """Igual que la lectura: el tipo propio también protege la escritura."""
    repo = RepoAlertas(base)
    with pytest.raises(TypeError, match="ExpedienteId"):
        await repo.insertar("no-soy-un-expediente", {"x": 1})


async def test_insertar_muchos_rechaza_una_cadena(base):
    repo = RepoAlertas(base)
    with pytest.raises(TypeError, match="ExpedienteId"):
        await repo.insertar_muchos("no-soy-un-expediente", [{"x": 1}])


async def test_insertar_muchos_con_lista_vacia_no_escribe(base):
    repo = RepoAlertas(base)
    assert await repo.insertar_muchos(ExpedienteId(uuid4()), []) == []


async def test_una_actualizacion_normal_pasa(base):
    """Control: el rechazo de `$set` sobre expediente no puede bloquear todo lo demás."""
    repo = RepoAlertas(base)
    n = await repo.actualizar_uno(
        ExpedienteId(uuid4()), {"_id": "a"}, {"$set": {"estado": "VALIDATED"}}
    )
    assert n == 0
