"""
Invariantes del troceo sobre entradas generadas (Hypothesis).

Los ejemplos concretos de `test_chunking.py` prueban los casos que ya conocemos: el `#`
de una dirección, el `$` de un monto, el `&` de una razón social. Esto prueba lo otro —
que la propiedad se cumple para **cualquier** texto, incluidos los que no se nos han
ocurrido.

Es la diferencia que importa aquí. El corpus son ~14M de registros de siete fuentes
públicas con esquemas que cambian sin avisar: la entrada real es mucho más rara que
cualquier lista de ejemplos que escribamos a mano, y un carácter que rompa el troceo
aparecerá en producción antes que en una prueba.

La propiedad central es de custodia, no de rendimiento:

    Ningún trozo puede contener texto que no estuviera en la fuente.

Si se rompe, una alerta puede citar un fragmento que no existe tal cual en el
documento original — y su hash certificaría esa versión inventada.
"""
from __future__ import annotations

import pytest

hypothesis = pytest.importorskip(
    "hypothesis", reason="hypothesis no instalado: uv sync --group dev"
)
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from shared.chunking import (  # noqa: E402
    normalizar_espacios,
    partir_por_parrafos,
    partir_por_ventana,
    sha256_texto,
)

# Texto realista: acentos, símbolos de contratación colombiana y espacios raros.
# `st.text()` a pelo genera sobre todo caracteres exóticos que aquí no aportan;
# esto se parece más a lo que llega de SECOP.
TEXTO = st.text(
    alphabet=st.characters(
        codec="utf-8",
        categories=("Lu", "Ll", "Nd", "Zs", "Po", "Sc", "Pd", "Ps", "Pe"),
    ),
    max_size=3000,
)


@given(TEXTO)
@settings(max_examples=200)
def test_ningun_trozo_inventa_texto(texto: str):
    """
    **La propiedad de custodia.** Todo trozo tiene que estar contenido en el texto
    normalizado: el troceo puede perder espacios, nunca añadir contenido.
    """
    normalizado = normalizar_espacios(texto)
    for trozo in partir_por_ventana(texto):
        assert trozo in normalizado


@given(TEXTO)
@settings(max_examples=200)
def test_el_troceo_termina_siempre(texto: str):
    """
    Sobre 14M de registros, una entrada que haga bucle infinito es un cuelgue que nadie
    diagnostica. Si esta prueba no termina, Hypothesis la mata y falla.
    """
    assert isinstance(partir_por_ventana(texto), list)


@given(TEXTO)
def test_normalizar_es_idempotente(texto: str):
    """
    Normalizar dos veces da lo mismo que una. Sin esto, un registro reprocesado tras un
    corte produciría un hash distinto al del primer intento, y la reanudación por
    checkpoints dejaría de ser transparente.
    """
    una = normalizar_espacios(texto)
    assert normalizar_espacios(una) == una


@given(TEXTO)
def test_normalizar_no_borra_caracteres_visibles(texto: str):
    """
    Solo colapsa espacios. Todo carácter que no sea espacio en blanco sobrevive, y en el
    mismo orden — que es lo que el filtro por lista blanca anterior rompía.
    """
    visibles = [c for c in texto if not c.isspace()]
    resultado = [c for c in normalizar_espacios(texto) if not c.isspace()]
    assert resultado == visibles


@given(TEXTO, st.integers(min_value=10, max_value=500), st.integers(min_value=0))
def test_el_solape_invalido_siempre_se_rechaza(texto: str, tamano: int, solape: int):
    """
    Para cualquier combinación: o el solape es menor que la ventana, o lanza. Nunca
    devuelve un resultado a medias ni entra en bucle.
    """
    if solape >= tamano:
        with pytest.raises(ValueError, match="menor que"):
            partir_por_ventana(texto, tamano=tamano, solape=solape)
    else:
        assert isinstance(partir_por_ventana(texto, tamano=tamano, solape=solape), list)


@given(TEXTO)
@settings(max_examples=200)
def test_los_trozos_por_parrafo_no_llevan_espacios_sobrantes(texto: str):
    """Todo trozo sale ya recortado: un trozo con espacios al borde ensucia la cita."""
    for trozo in partir_por_parrafos(texto):
        assert trozo == trozo.strip()


@given(st.text(max_size=500))
def test_el_hash_es_estable_y_de_longitud_fija(texto: str):
    """
    Toda cita de un trozo se ancla en este valor. Para cualquier entrada: 64 caracteres
    hexadecimales, y el mismo texto siempre el mismo hash.
    """
    h = sha256_texto(texto)
    assert len(h) == 64
    assert all(c in "0123456789abcdef" for c in h)
    assert sha256_texto(texto) == h


@given(st.text(max_size=200), st.text(max_size=200))
def test_textos_distintos_dan_hashes_distintos(a: str, b: str):
    """
    No demuestra ausencia de colisiones —eso no lo prueba ningún test— pero sí caza un
    hash que ignorara parte de la entrada, que es el fallo realista.
    """
    if a != b:
        assert sha256_texto(a) != sha256_texto(b)
