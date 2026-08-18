"""
La tercera barrera del aislamiento: el motor rechaza documentos sin expediente.

Las pruebas de `tests/datos/` comprueban el filtro que construye la aplicación. Esta
comprueba lo otro: que **aunque la aplicación se equivoque**, MongoDB no acepte un
documento sin `expediente_id`.

Es deliberado que sean independientes. Un mismo error de programación no puede saltarse
las dos, y por eso el aislamiento no depende de que nadie cometa ese error — que es la
diferencia entre una promesa y una propiedad.

Necesita Docker. Se salta donde no lo haya: la suite unitaria tiene que correr en
cualquier sitio, incluido el laboratorio air-gapped.
"""
from __future__ import annotations

from uuid import uuid4

import pytest

pytestmark = pytest.mark.integracion

# El esquema que declara la colección. Es lo que se aplicará con `collMod` en el
# despliegue real; aquí se prueba que hace lo que promete antes de confiar en él.
ESQUEMA_EVIDENCIA = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["expediente_id", "sha256"],
        "properties": {
            "expediente_id": {
                "bsonType": "string",
                "description": "obligatorio: sin el, el documento no pertenece a ningun caso",
            },
            "sha256": {"bsonType": "string", "minLength": 64, "maxLength": 64},
        },
    }
}


@pytest.fixture(scope="module")
def mongo():
    docker = pytest.importorskip(
        "testcontainers.mongodb",
        reason="testcontainers no instalado: uv sync --group integracion",
    )
    try:
        contenedor = docker.MongoDbContainer("mongo:7.0")
        contenedor.start()
    except Exception as err:  # noqa: BLE001
        pytest.skip(f"Docker no disponible: {err}")
    yield contenedor
    contenedor.stop()


@pytest.fixture
def coleccion(mongo):
    from pymongo import MongoClient

    cliente = MongoClient(mongo.get_connection_url())
    base = cliente["prueba_aislamiento"]
    base.drop_collection("evidencia")
    base.create_collection("evidencia", validator=ESQUEMA_EVIDENCIA,
                           validationLevel="strict", validationAction="error")
    yield base["evidencia"]
    cliente.close()


def test_un_documento_con_expediente_entra(coleccion):
    """Control: sin esto, que los demás fallen no demuestra nada."""
    r = coleccion.insert_one({"expediente_id": str(uuid4()), "sha256": "a" * 64})
    assert r.inserted_id


def test_el_motor_rechaza_un_documento_sin_expediente(coleccion):
    """
    La barrera independiente. Aunque un bug en la aplicación construyera el documento
    sin expediente, aquí se para.
    """
    from pymongo.errors import WriteError

    with pytest.raises(WriteError):
        coleccion.insert_one({"sha256": "a" * 64})


def test_el_motor_rechaza_expediente_nulo(coleccion):
    """`None` no es una cadena: un campo presente pero vacío tampoco vale."""
    from pymongo.errors import WriteError

    with pytest.raises(WriteError):
        coleccion.insert_one({"expediente_id": None, "sha256": "a" * 64})


def test_el_motor_rechaza_un_hash_truncado(coleccion):
    """
    Un SHA-256 tiene 64 caracteres hexadecimales. Uno truncado en la base es un artefacto
    cuya integridad no se puede comprobar después, y eso hay que pararlo al escribir.
    """
    from pymongo.errors import WriteError

    with pytest.raises(WriteError):
        coleccion.insert_one({"expediente_id": str(uuid4()), "sha256": "abc"})


def test_una_actualizacion_no_puede_quitar_el_expediente(coleccion):
    """
    `validationLevel: strict` aplica también a las actualizaciones. Sin eso, se podría
    insertar bien y después dejar el documento huérfano con un `$unset`.
    """
    from pymongo.errors import WriteError

    r = coleccion.insert_one({"expediente_id": str(uuid4()), "sha256": "a" * 64})
    with pytest.raises(WriteError):
        coleccion.update_one({"_id": r.inserted_id}, {"$unset": {"expediente_id": ""}})
