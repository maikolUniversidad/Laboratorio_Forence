"""
El servicio de identidad no acepta tokens sin verificar la firma.

Este fichero existe por un defecto concreto que hubo en
services/core/auth-service/app/main.py: /auth/verify tenía un camino de respaldo
que decodificaba el token con `verify_signature: False` cuando no encontraba la
clave pública. El disparador no era una bandera de configuración sino que un
fichero no existiera —el sidecar de Vault que aún no inyectó, un volumen que no
montó—, así que la autenticación de TODO el sistema podía desactivarse en
silencio, y responder `{"valid": true}` a cualquier token forjado.

Cada prueba de aquí reproduce un ataque que ese defecto permitía. Si alguna
vuelve a pasar en verde por las razones equivocadas —o si alguien reintroduce un
modo degradado "para desarrollo"— esta suite lo caza.

La regla que codifican: **un verificador que no puede verificar no responde,
falla al arrancar**.
"""
from __future__ import annotations

import sys
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from tests.conftest import servicio

# `app` es un nombre que TODOS los servicios usan. Se importa dentro de
# `servicio(...)` para no pisar ni ser pisado por otro (ver tests/conftest.py).
SERVICIO = "core/auth-service"


@pytest.fixture
def auth(monkeypatch):
    """
    Módulo del servicio con claves efímeras y sin PKI en disco.

    Efímeras, no ausentes: la diferencia es justo la del arreglo. Se firma y se
    verifica de verdad con RS256; lo que se eliminó fue el camino que saltaba la
    verificación, no el modo desarrollo.
    """
    monkeypatch.setenv("JWT_PRIVATE_KEY_PATH", "/no/existe/priv.pem")
    monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", "/no/existe/pub.pem")
    with servicio(SERVICIO):
        from app import main

        monkeypatch.setattr(main, "DEV_EPHEMERAL_KEYS", True)
        monkeypatch.setattr(main, "JWT_ALGORITHM", "RS256")
        yield main


@pytest.fixture
def cliente(auth):
    # base_url explícito: TrustedHostMiddleware rechaza el "testserver" que
    # TestClient usa por defecto, y no es lo que estamos probando aquí.
    with TestClient(auth.app, base_url="http://localhost") as c:
        yield c


def _forjar(clave: str, algoritmo: str) -> str:
    """Token de máximo privilegio para Zona 3, firmado por quien no debe."""
    return jwt.encode(
        {
            "sub": "atacante",
            "username": "atacante",
            "role": "perito_senior",   # el rol que puede firmar alertas
            "zone": "zona3",
            "iat": 1700000000,
            "exp": 4102444800,          # año 2100
        },
        key=clave,
        algorithm=algoritmo,
    )


# ── Fallar cerrado ───────────────────────────────────────────────────────────

def test_sin_claves_el_servicio_no_arranca(monkeypatch):
    """
    Sin clave no hay servicio. Este es el corazón del arreglo: antes, la
    ausencia de clave degradaba a "acepto cualquier cosa".
    """
    monkeypatch.setenv("JWT_PRIVATE_KEY_PATH", "/no/existe/priv.pem")
    monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", "/no/existe/pub.pem")
    with servicio(SERVICIO):
        from app import main

        monkeypatch.setattr(main, "DEV_EPHEMERAL_KEYS", False)
        with pytest.raises(RuntimeError, match="no arranca sin ellas"):
            with TestClient(main.app, base_url="http://localhost"):
                pass


def test_algoritmo_simetrico_rechazado(auth, monkeypatch):
    """
    Con HS* la clave que verifica es la misma que firma: cualquier servicio
    capaz de validar podría además emitir, y se pierde la separación entre quien
    acredita identidad y quien la consume.
    """
    monkeypatch.setattr(auth, "JWT_ALGORITHM", "HS256")
    with pytest.raises(RuntimeError, match="no permitido"):
        auth._load_keys()


# ── Los ataques que el defecto permitía ──────────────────────────────────────

def test_acepta_token_legitimo(auth, cliente):
    """Control: si esto falla, las demás pruebas no demuestran nada."""
    token = auth._create_token(
        {"id": "u1", "username": "perito", "role": "perito_senior"}, "zona3"
    )
    r = cliente.post("/auth/verify", json={"token": token})
    assert r.status_code == 200
    assert r.json()["valid"] is True


def test_rechaza_token_sin_firma(cliente):
    """`alg: none` — un token sin firma con el rol que valida alertas."""
    r = cliente.post("/auth/verify", json={"token": _forjar("", "none")})
    assert r.status_code == 401


def test_rechaza_token_con_el_secreto_del_repositorio(cliente):
    """
    El respaldo eliminado firmaba en HS256 con el literal
    "dev-secret-change-in-production", escrito en el fuente. Cualquiera que
    leyera el repositorio podía acuñar tokens válidos.
    """
    token = _forjar("dev-secret-change-in-production", "HS256")
    r = cliente.post("/auth/verify", json={"token": token})
    assert r.status_code == 401


def test_rechaza_token_firmado_con_clave_ajena(cliente):
    """Firma RSA válida, pero de una clave que no es la nuestra."""
    otra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = otra.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    r = cliente.post("/auth/verify", json={"token": _forjar(pem, "RS256")})
    assert r.status_code == 401


def test_salud_declara_el_origen_de_las_claves(cliente):
    """
    Estado honesto, la misma disciplina que el resto del sistema: si alguien
    desplegó con claves efímeras, tiene que verse sin entrar al contenedor.
    """
    assert cliente.get("/health").json()["key_source"] == "ephemeral"
