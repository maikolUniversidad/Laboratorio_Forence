"""
Configuración común de la suite.

## `sys.path` para `shared/` y `modules/`

La raíz del repositorio va en `sys.path` para que `shared/` y `modules/` sean
importables igual que dentro del contenedor, donde `shared/Dockerfile.python` los copia
a `/app/` y el WORKDIR es `/app`.

## Aislamiento entre servicios

Cada servicio tiene su propio paquete llamado `app`: `auth-service/app/`,
`agent-runtime/app/`, `knowledge-service/app/`… Si dos pruebas insertan sus rutas en
`sys.path` y ambas hacen `from app import main`, **gana el que se importe primero** y la
otra recibe el módulo equivocado.

Eso apareció al añadir las pruebas de agentes: las de `auth-service` empezaron a fallar
sin que su código hubiera cambiado, según el orden de recolección. Una suite bloqueante
que depende del orden no vale para bloquear nada, así que el aislamiento se resuelve
aquí y no a base de suerte.

`servicio` es un gestor de contexto que inserta la ruta, limpia cualquier `app` en
caché, y lo deshace todo al salir.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

SERVICIOS = RAIZ / "services"


def _modulos_app() -> dict:
    """Todo lo que cuelga de `app` en `sys.modules`."""
    return {
        nombre: modulo
        for nombre, modulo in sys.modules.items()
        if nombre == "app" or nombre.startswith("app.")
    }


def _retirar_app() -> None:
    for nombre in list(_modulos_app()):
        del sys.modules[nombre]


#: Árbol `app` ya cargado de cada servicio, por ruta relativa.
#:
#: Se cachea en vez de reimportar porque varios servicios registran métricas de
#: Prometheus **a nivel de módulo** —`auth-service` declara `auth_attempts` en el
#: registro global al importarse— y una segunda importación revienta con
#: "Duplicated timeseries". En producción el módulo se importa una sola vez y no
#: se nota; aquí sí, y la alternativa sería reescribir los servicios para que
#: registren sus métricas de forma perezosa.
_cargados: dict[str, dict] = {}


@contextmanager
def servicio(ruta_relativa: str):
    """
    Importa el paquete `app` de un servicio concreto, sin contaminar a los demás.

        with servicio("core/auth-service"):
            from app import main

    Al salir restaura `sys.path` y `sys.modules` tal como estaban. Entre pruebas del
    mismo servicio se reutiliza el módulo ya cargado, así que el estado de módulo
    persiste igual que en producción — usa `monkeypatch` para lo que necesites cambiar.
    """
    ruta = SERVICIOS / ruta_relativa
    if not ruta.is_dir():
        raise FileNotFoundError(f"No existe el servicio {ruta}")

    previos = _modulos_app()
    _retirar_app()

    if ruta_relativa in _cargados:
        sys.modules.update(_cargados[ruta_relativa])

    sys.path.insert(0, str(ruta))
    try:
        yield ruta
        _cargados[ruta_relativa] = _modulos_app()
    finally:
        try:
            sys.path.remove(str(ruta))
        except ValueError:
            pass
        _cargados.setdefault(ruta_relativa, _modulos_app())
        _retirar_app()
        sys.modules.update(previos)


@pytest.fixture
def cargar_servicio():
    """Versión fixture de `servicio`, para usar dentro de una prueba."""
    return servicio
