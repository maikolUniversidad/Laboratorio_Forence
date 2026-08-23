"""
Cadena de custodia: todo artefacto lleva hash, la bóveda no se sobrescribe, el
registro solo crece.

Prioridad 2 de la suite bloqueante. Estas tres propiedades son lo que convierte
"inmutable" y "trazable" de promesas en propiedades verificables — que es exactamente
la diferencia que importa cuando a un perito le preguntan si alguien pudo alterar la
evidencia después de recibirla.
"""
from __future__ import annotations

from uuid import uuid4

import pytest

from modules.transversal.boveda import (
    Boveda,
    HashNoCoincide,
    SobrescrituraRechazada,
)
from shared.crypto.encryption import chain_hash, hash_bytes
from shared.datos import ExpedienteId


class AlmacenMemoria:
    """Doble del almacén de objetos. La propiedad que se prueba es de la bóveda."""

    def __init__(self):
        self.objetos: dict[str, bytes] = {}

    async def existe(self, clave):
        return clave in self.objetos

    async def escribir(self, clave, contenido):
        self.objetos[clave] = contenido

    async def leer(self, clave):
        return self.objetos[clave]


@pytest.fixture
def boveda():
    return Boveda(AlmacenMemoria())


@pytest.fixture
def expediente():
    return ExpedienteId(uuid4())


# ── Todo artefacto lleva hash ────────────────────────────────────────────────

async def test_depositar_devuelve_los_dos_hashes(boveda, expediente):
    """
    SHA-256 y SHA3-256. Dos familias distintas: una colisión práctica contra una no
    basta para sustituir el blob, haría falta colisionar ambas a la vez.
    """
    d = await boveda.depositar(expediente, "volcado.ufdr", b"contenido de evidencia")
    esperado_256, esperado_3 = hash_bytes(b"contenido de evidencia")
    assert d.sha256 == esperado_256
    assert d.sha3_256 == esperado_3
    assert d.sha256 != d.sha3_256


async def test_se_rechaza_un_hash_que_no_cuadra(boveda, expediente):
    """
    Admitir un blob cuyo hash no coincide con el declarado en el acta es meter en el
    laboratorio algo que después no se puede sostener.
    """
    with pytest.raises(HashNoCoincide, match="no se puede sostener"):
        await boveda.depositar(
            expediente, "volcado.ufdr", b"contenido real",
            sha256_declarado="0" * 64,
        )


async def test_un_hash_que_cuadra_se_acepta(boveda, expediente):
    contenido = b"contenido real"
    sha256, _ = hash_bytes(contenido)
    d = await boveda.depositar(expediente, "v.ufdr", contenido, sha256_declarado=sha256)
    assert d.sha256 == sha256


async def test_nada_se_escribe_si_el_hash_no_cuadra(boveda, expediente):
    """El rechazo tiene que ser antes de escribir, no después."""
    with pytest.raises(HashNoCoincide):
        await boveda.depositar(expediente, "x", b"datos", sha256_declarado="0" * 64)
    assert boveda._almacen.objetos == {}


# ── La bóveda rechaza sobrescritura ──────────────────────────────────────────

async def test_no_se_puede_sobrescribir(boveda, expediente):
    """La propiedad central del WORM."""
    await boveda.depositar(expediente, "volcado.ufdr", b"original")
    with pytest.raises(SobrescrituraRechazada, match="escritura unica"):
        await boveda.depositar(expediente, "volcado.ufdr", b"sustituido")


async def test_no_se_puede_reescribir_ni_con_contenido_identico(boveda, expediente):
    """
    Aunque los bytes sean los mismos. Una reescritura borra el instante en que se
    depositó, y ese instante es parte de la custodia — no un detalle de implementación.
    """
    await boveda.depositar(expediente, "acta.pdf", b"identico")
    with pytest.raises(SobrescrituraRechazada):
        await boveda.depositar(expediente, "acta.pdf", b"identico")


async def test_el_original_sobrevive_al_intento(boveda, expediente):
    await boveda.depositar(expediente, "v.ufdr", b"original")
    with pytest.raises(SobrescrituraRechazada):
        await boveda.depositar(expediente, "v.ufdr", b"sustituido")
    assert await boveda.recuperar(expediente, "v.ufdr") == b"original"


async def test_la_clave_lleva_el_expediente_delante(boveda, expediente):
    """
    Aislamiento estructural también en el almacén de objetos: el prefijo permite acotar
    permisos por caso en MinIO y hace visible en la ruta a qué expediente pertenece
    cada blob.
    """
    d = await boveda.depositar(expediente, "v.ufdr", b"x")
    assert d.clave.startswith(f"{expediente}/")


async def test_dos_expedientes_no_colisionan(boveda):
    """
    El mismo nombre de fichero en dos casos es lo normal —`volcado.ufdr`— y no puede
    hacer que uno pise al otro.
    """
    a, b = ExpedienteId(uuid4()), ExpedienteId(uuid4())
    await boveda.depositar(a, "volcado.ufdr", b"caso A")
    await boveda.depositar(b, "volcado.ufdr", b"caso B")
    assert await boveda.recuperar(a, "volcado.ufdr") == b"caso A"
    assert await boveda.recuperar(b, "volcado.ufdr") == b"caso B"


async def test_verificar_detecta_alteracion_en_el_almacen(boveda, expediente):
    """
    Un blob alterado por corrupción de disco o manipulación se detecta al leerlo, no
    cuando alguien lo cite en un informe.
    """
    d = await boveda.depositar(expediente, "v.ufdr", b"original")
    assert await boveda.verificar(expediente, "v.ufdr", d.sha256)

    boveda._almacen.objetos[d.clave] = b"alterado por detras"
    assert not await boveda.verificar(expediente, "v.ufdr", d.sha256)


# ── El registro es append-only y encadenado ──────────────────────────────────

def test_la_cadena_encadena():
    """Cada eslabón depende del anterior: no se puede reescribir uno sin romper el resto."""
    g = "GENESIS"
    e1 = chain_hash(g, b'{"accion":"RECEIVED"}')
    e2 = chain_hash(e1, b'{"accion":"HASHED"}')
    e3 = chain_hash(e2, b'{"accion":"ANALYZED"}')
    assert len({g, e1, e2, e3}) == 4


def test_alterar_un_evento_intermedio_rompe_la_cadena():
    """
    El caso que justifica el encadenado: alguien edita el evento del medio para borrar
    que tocó la evidencia. Los eslabones posteriores dejan de cuadrar.
    """
    e1 = chain_hash("GENESIS", b'{"accion":"RECEIVED"}')
    e2_real = chain_hash(e1, b'{"actor":"perito-01","accion":"ANALYZED"}')
    e3_real = chain_hash(e2_real, b'{"accion":"REPORTED"}')

    # El atacante reescribe el evento 2 para que no diga que perito-01 lo tocó.
    e2_falso = chain_hash(e1, b'{"actor":"otro","accion":"ANALYZED"}')
    e3_desde_falso = chain_hash(e2_falso, b'{"accion":"REPORTED"}')

    assert e2_falso != e2_real
    assert e3_desde_falso != e3_real, "la alteracion no propago: la cadena no protege"


def test_el_orden_importa():
    """Reordenar eventos produce una cadena distinta: la secuencia también está sellada."""
    a = chain_hash(chain_hash("GENESIS", b"uno"), b"dos")
    b = chain_hash(chain_hash("GENESIS", b"dos"), b"uno")
    assert a != b


def test_la_cadena_usa_sha3():
    """
    Familia distinta del SHA-256 con que se hashean los blobs. Si una de las dos cae,
    la otra sigue sosteniendo su mitad de la custodia.
    """
    assert len(chain_hash("GENESIS", b"x")) == 64
    import hashlib
    esperado = hashlib.sha3_256(b"GENESIS" + b"x").hexdigest()
    assert chain_hash("GENESIS", b"x") == esperado


# ── El módulo de cripto tiene que poder importarse ───────────────────────────

def test_el_modulo_de_cripto_importa():
    """
    Parece trivial y no lo es: `shared/crypto/encryption.py` llevaba
    `from typing import tuple as Tuple` —que no existe— y por tanto **nunca se pudo
    importar**. Nadie lo notó porque nadie lo importaba, y nadie lo importaba porque no
    se podía: ingestion-service y audit-service reimplementaron el hashing por su
    cuenta. La duplicación catalogada en el Bloque 4 existe por eso.
    """
    from shared.crypto import encryption

    assert callable(encryption.hash_bytes)
    assert callable(encryption.hash_file)
    assert callable(encryption.chain_hash)


def test_cifrado_y_descifrado_van_y_vuelven():
    from shared.crypto.encryption import decrypt, encrypt

    clave = b"0" * 32
    cifrado = encrypt(b"evidencia", clave)
    assert cifrado != b"evidencia"
    assert decrypt(cifrado, clave) == b"evidencia"


def test_el_cifrado_rechaza_clave_de_tamano_incorrecto():
    from shared.crypto.encryption import encrypt

    with pytest.raises(ValueError, match="32 bytes"):
        encrypt(b"x", b"clave corta")


# ── Hashing de ficheros y comparación en tiempo constante ────────────────────

def test_hash_file_coincide_con_hash_bytes(tmp_path):
    """
    La ruta que usa la ingesta para un volcado de Cellebrite. Lee por bloques de 64 KB
    porque un UFDR no cabe en memoria, y ese troceo no puede cambiar el resultado.
    """
    from shared.crypto.encryption import hash_bytes, hash_file

    contenido = b"volcado de evidencia " * 10_000     # > 64 KB, varios bloques
    fichero = tmp_path / "volcado.ufdr"
    fichero.write_bytes(contenido)

    assert hash_file(str(fichero)) == hash_bytes(contenido)


def test_hash_file_de_fichero_vacio(tmp_path):
    """Un adjunto de 0 bytes es un dato válido y tiene que poder hashearse."""
    from shared.crypto.encryption import hash_file

    vacio = tmp_path / "vacio.bin"
    vacio.write_bytes(b"")
    sha256, sha3 = hash_file(str(vacio))
    assert len(sha256) == 64 and len(sha3) == 64


def test_comparacion_en_tiempo_constante():
    """
    Se usa para comparar hashes y tokens. Una comparación normal sale antes en el
    primer byte distinto, y ese tiempo filtra información sobre el valor esperado.
    """
    from shared.crypto.encryption import constant_time_compare

    assert constant_time_compare("a" * 64, "a" * 64)
    assert not constant_time_compare("a" * 64, "b" * 64)
    assert not constant_time_compare("corto", "mucho mas largo")


def test_el_descifrado_rechaza_clave_de_tamano_incorrecto():
    from shared.crypto.encryption import decrypt

    with pytest.raises(ValueError, match="32 bytes"):
        decrypt(b"loquesea", b"clave corta")


def test_el_descifrado_falla_si_el_cifrado_fue_alterado():
    """
    AES-GCM autentica además de cifrar: un byte cambiado en el criptograma se detecta,
    no se descifra a basura. Es lo que hace que el cifrado en reposo también sea
    integridad.
    """
    from cryptography.exceptions import InvalidTag

    from shared.crypto.encryption import decrypt, encrypt

    clave = b"0" * 32
    cifrado = bytearray(encrypt(b"evidencia", clave))
    cifrado[-1] ^= 0x01
    with pytest.raises(InvalidTag):
        decrypt(bytes(cifrado), clave)


async def test_la_boveda_rechaza_ser_invocada_como_tarea_de_agente(boveda, expediente):
    """
    Cumple el contrato de módulo, pero su uso real es `depositar()`/`recuperar()` desde
    la ingesta. Devolver `ok=False` con el motivo es más útil que no implementar el
    método: dice cómo se usa en vez de reventar.
    """
    r = await boveda.ejecutar(expediente, {})
    assert r.ok is False
    assert r.motivo_degradacion == "uso_incorrecto"
    assert "depositar()" in r.resumen
