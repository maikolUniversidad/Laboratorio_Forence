"""
Golden tests: lo que alimenta un informe se repite y da lo mismo.

Prioridad 4 de la suite bloqueante, y la que sostiene la regla inderogable de
reproducibilidad. Un peritaje que no se puede replicar no es peritaje.

Se apoyan en el proveedor `stub` de `llm.py`, que es determinista y sin red — el propio
módulo lo declara como "el modo de los tests y del arranque en frío". Eso permite fijar
el comportamiento del runtime sin depender de un modelo cargado, que es justo lo que no
se puede tener en CI.

Lo que estas pruebas **no** cubren: que el modelo local produzca la misma salida entre
versiones. Eso no lo garantiza ningún test, lo garantiza declarar la versión en el
informe — y de eso se ocupan las pruebas de `tests/tareas/`.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.conftest import RAIZ, servicio

# `app` es un nombre que TODOS los servicios usan (ver tests/conftest.py).
SERVICIO = "atlas/agent-runtime"
RUNTIME = RAIZ / "services" / "atlas" / "agent-runtime"


@pytest.fixture
def llm(monkeypatch):
    with servicio(SERVICIO):
        from app import llm as modulo

        monkeypatch.setattr(modulo, "LLM_PROVIDER", "stub")
        monkeypatch.setattr(modulo, "LLM_URL", "")
        yield modulo


# ── Determinismo ─────────────────────────────────────────────────────────────

async def test_la_misma_entrada_da_la_misma_salida(llm):
    """La propiedad que define un golden test."""
    mensajes = [{"role": "user", "content": "resume los hallazgos del expediente"}]
    a = await llm.chat("eres un agente forense", mensajes)
    b = await llm.chat("eres un agente forense", mensajes)
    assert a == b


async def test_diez_ejecuciones_identicas(llm):
    """
    Una coincidencia entre dos ejecuciones puede ser suerte. Diez, no. Es la misma
    comprobación que el ADR 0003 exige para los algoritmos de GDS, que sí son
    no-deterministas bajo paralelismo si no se fija semilla.
    """
    mensajes = [{"role": "user", "content": "coubicacion temporal"}]
    salidas = {(await llm.chat("sistema", mensajes))["text"] for _ in range(10)}
    assert len(salidas) == 1


async def test_entradas_distintas_dan_salidas_distintas(llm):
    """Control: si todo devolviera lo mismo, el test anterior no probaría nada."""
    a = await llm.chat("s", [{"role": "user", "content": "pregunta A"}])
    b = await llm.chat("s", [{"role": "user", "content": "pregunta B"}])
    assert a["text"] != b["text"]


# ── Los parámetros de reproducibilidad no se mueven ──────────────────────────

def test_temperatura_cero_y_semilla_fija_por_defecto(llm):
    """
    `temperature=0` y `seed=42` son la regla inderogable número 2 del README. Si alguien
    los cambia "para que responda más natural", esto lo caza.
    """
    assert llm.LLM_TEMPERATURE == 0
    assert llm.LLM_SEED == 42


def test_la_semilla_viaja_en_la_peticion_a_ollama():
    """
    No basta con que la constante exista: tiene que llegar al modelo. Se verifica sobre
    el código porque la alternativa es levantar Ollama en CI, que en air-gap no ocurre.
    """
    fuente = (RUNTIME / "app" / "llm.py").read_text(encoding="utf-8")
    assert '"seed": LLM_SEED' in fuente, "la semilla no viaja en el cuerpo de la peticion"
    assert '"temperature": temp' in fuente


# ── El stub no se disfraza de análisis ───────────────────────────────────────

async def test_el_stub_se_declara_como_stub(llm):
    """
    Un dato inventado en pantalla es un riesgo jurídico. El stub tiene que ser
    inconfundible: si alguien copia su salida a un informe, debe verse de inmediato que
    no hubo inferencia.
    """
    r = await llm.chat("s", [{"role": "user", "content": "hay red de contratistas?"}])
    assert r["provider"] == "stub"
    assert "stub" in r["text"].lower()
    assert "sin inferencia real" in r["text"].lower()


def test_la_version_de_modelo_declara_el_stub(llm):
    """
    `model_version()` es lo que se escribe en el informe. En modo stub tiene que decirlo,
    no devolver el nombre del modelo que se usaría.
    """
    assert llm.model_version() == "stub-deterministic"


async def test_el_stub_no_afirma_hallazgos(llm):
    """
    No simula análisis: dice qué haría. Un stub que devolviera "se detectaron 3 redes de
    contratistas" sería exactamente el relleno que un peritaje no admite.
    """
    r = await llm.chat("s", [{"role": "user", "content": "cuantas alertas criticas hay?"}])
    texto = r["text"].lower()
    for afirmacion in ("se detect", "se encontr", "hay ", "existen "):
        assert not texto.startswith(afirmacion)
    assert r["tool_calls"] == []


# ── El runtime nunca revienta por culpa del modelo ───────────────────────────

async def test_chat_no_lanza_nunca(llm, monkeypatch):
    """
    `chat()` documenta que nunca lanza: si el modelo no responde, el agente degrada y lo
    reporta. Un 500 genérico le diría al perito "error interno" sin decirle qué parte
    del análisis no se hizo.
    """
    monkeypatch.setattr(llm, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(llm, "LLM_URL", "http://no-existe.invalid:11434")
    r = await llm.chat("s", [{"role": "user", "content": "x"}])
    assert isinstance(r, dict)
    assert r.get("error") or r.get("text") is not None
