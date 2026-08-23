"""
El servidor cumple el contrato que publica (Schemathesis).

`contracts/case-portal.openapi.json` es el **único** acuerdo con el repositorio del
frontend ([ADR 0005](../../docs/adr/0005-separacion-front-back.md)). De él se genera el
cliente TypeScript, así que una diferencia entre el contrato y el servidor real no se
descubre en el backend: se descubre cuando al perito le falla la pantalla.

Schemathesis genera peticiones **desde el contrato guardado** —no desde el esquema vivo
de la aplicación— y comprueba que el servidor responde lo que ese contrato promete. Es
deliberado: cargarlo desde la app haría que el test se moviera con el código y siempre
diera verde, que es justo lo contrario de lo que un contrato sirve.

`make openapi-check` cubre la otra mitad: que el fichero guardado siga coincidiendo con
el código. Las dos cosas juntas cierran la frontera.
"""
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.contrato

schemathesis = pytest.importorskip(
    "schemathesis", reason="schemathesis no instalado: uv sync --group dev"
)

# FastAPI 0.115 emite OpenAPI **3.1**, y Schemathesis 3.x lo deja tras una bandera
# experimental. Se activa aquí, explícitamente, en lugar de degradar el contrato a 3.0:
# bajar la versión del esquema para que una herramienta lo trague sería empeorar el
# contrato con el frontend por comodidad del test.
schemathesis.experimental.OPEN_API_3_1.enable()

from tests.conftest import RAIZ, servicio  # noqa: E402

CONTRATO = RAIZ / "contracts" / "case-portal.openapi.json"


@pytest.fixture(scope="module")
def app():
    with servicio("perito/case-portal"):
        from app.main import app as aplicacion

        yield aplicacion


@pytest.fixture(scope="module")
def esquema(app):
    if not CONTRATO.exists():
        pytest.skip(f"No existe {CONTRATO}: ejecuta `make openapi`")
    datos = json.loads(CONTRATO.read_text(encoding="utf-8"))
    return schemathesis.from_dict(datos, app=app)


# ── Propiedades del contrato como documento ──────────────────────────────────

def test_toda_operacion_declara_su_respuesta():
    """
    Sin `response_model`, FastAPI publica un esquema vacío y el cliente generado queda
    en `any` — y desaparece la barrera que impide que un campo interno se escape a
    Zona 3.
    """
    spec = json.loads(CONTRATO.read_text(encoding="utf-8"))
    sin_esquema = []
    for ruta, metodos in spec["paths"].items():
        for metodo, op in metodos.items():
            for codigo, resp in op.get("responses", {}).items():
                if not codigo.startswith("2"):
                    continue
                if not resp.get("content", {}).get("application/json", {}).get("schema"):
                    sin_esquema.append(f"{metodo.upper()} {ruta} -> {codigo}")
    assert not sin_esquema, f"operaciones sin response_model: {sin_esquema}"


def test_los_operation_id_son_unicos_y_declarados():
    """
    De ellos salen los nombres de las funciones del cliente TypeScript. Uno duplicado
    haría que el generador pisara una función con otra.
    """
    spec = json.loads(CONTRATO.read_text(encoding="utf-8"))
    ids = [
        op["operationId"]
        for metodos in spec["paths"].values()
        for op in metodos.values()
        if "operationId" in op
    ]
    assert len(ids) == len(set(ids)), "operation_id duplicado"
    assert all(not i.endswith(("_get", "_post")) for i in ids), (
        "operation_id autogenerado por FastAPI: renombrar el handler romperia el frontend"
    )


def test_el_contrato_no_expone_endpoints_de_evidencia():
    """
    Zona 3 solo recibe **resultados**. Si aparece una ruta que sirva evidencia original,
    o el endpoint está mal ubicado o la frontera de zona se rompió.
    """
    spec = json.loads(CONTRATO.read_text(encoding="utf-8"))
    prohibidas = [r for r in spec["paths"] if "evidence" in r or "evidencia" in r]
    assert not prohibidas, f"rutas de evidencia en Zona 3: {prohibidas}"


# ── El servidor honra el contrato ────────────────────────────────────────────

def test_el_esquema_carga_y_tiene_operaciones(esquema):
    assert len(list(esquema.get_all_operations())) > 0


@pytest.mark.parametrize("ruta", ["/health"])
def test_las_rutas_publicas_responden_segun_el_contrato(esquema, ruta):
    """
    Solo `/health` es pública. El resto exige `Authorization`, y probarlas con
    Schemathesis a ciegas solo confirmaría que devuelven 401 — cierto pero inútil. La
    verificación con sesión real va en las pruebas de integración.
    """
    operacion = next(
        op for op in esquema.get_all_operations()
        if getattr(op.ok(), "path", None) == ruta
    ).ok()
    caso = operacion.make_case()
    respuesta = caso.call_asgi()
    caso.validate_response(respuesta)


def test_los_endpoints_de_caso_exigen_autenticacion(esquema, app):
    """
    Sin cabecera de autorización, todo lo que toque un expediente responde 401 o 403.
    Un 200 aquí significaría que se puede leer un caso sin sesión.
    """
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="http://localhost") as cliente:
        for ruta in ("/cases", "/cases/abc/alerts", "/cases/abc/graph"):
            r = cliente.get(ruta)
            assert r.status_code in (401, 403), f"{ruta} respondio {r.status_code} sin sesion"
