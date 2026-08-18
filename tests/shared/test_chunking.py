"""
Troceo compartido: el núcleo es stdlib puro y no muta el texto.

Las dos propiedades que importan aquí son de custodia, no de rendimiento:

1. **El núcleo importa sin dependencias pesadas.** El G-Brain debe arrancar
   aunque Mongo, Neo4j y el modelo de embeddings estén caídos; en air-gap no hay
   a quién llamar.
2. **El trozo guardado coincide con el texto de origen.** Si no, una alerta que
   lo cite estará citando algo que no existe tal cual en la fuente, y su hash
   certificará la versión mutilada.
"""
from __future__ import annotations

import subprocess
import sys

import pytest

from shared.chunking import (
    normalizar_espacios,
    partir_por_parrafos,
    partir_por_ventana,
    sha256_texto,
)


# ── El núcleo no arrastra dependencias ───────────────────────────────────────

def test_el_nucleo_importa_sin_dependencias_pesadas():
    """
    Se comprueba en un intérprete aparte con los módulos pesados bloqueados. Si
    alguien añade `import numpy` al núcleo "porque ya está instalado", el
    G-Brain deja de arrancar en un despliegue degradado y esto lo caza.
    """
    guion = (
        "import sys\n"
        "for m in ('numpy','torch','pdfplumber','docx','openpyxl',"
        "'pydantic','sentence_transformers'):\n"
        "    sys.modules[m] = None\n"
        "from shared.chunking import partir_por_ventana, trocear_markdown, sha256_texto\n"
        "print('ok')\n"
    )
    r = subprocess.run([sys.executable, "-c", guion], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "ok" in r.stdout


def test_documentos_no_se_importa_desde_el_paquete_raiz():
    """
    `shared.chunking.documentos` necesita pdfplumber. Reexportarlo desde el
    `__init__` obligaría a instalarlo solo para trocear Markdown.
    """
    import shared.chunking as paquete

    assert not hasattr(paquete, "extraer_texto")
    assert "documentos" not in paquete.__all__


# ── El texto no se altera ────────────────────────────────────────────────────

@pytest.mark.parametrize("original", [
    "Calle 100 # 15-20, Bogota",
    "Contrato por $5.000.000 COP",
    "PEREZ & CIA S.A.S.",
    "Resolucion N° 1234 de 2024",
    "NIT 900.123.456-7 [vigente]",
    "Convenio 001*2024 => adjudicado",
    "correo: contratos@entidad.gov.co",
])
def test_no_se_borran_caracteres_del_texto(original: str):
    """
    La versión anterior filtraba por lista blanca y borraba `#`, `$`, `&`, `[`,
    `]`, `*`, `°`, `=` y `@`. Cada uno de estos casos es dato real de
    contratación colombiana que quedaba mutilado antes de guardarse.
    """
    assert normalizar_espacios(original) == original


def test_solo_se_colapsan_espacios():
    assert normalizar_espacios("uno   dos\n\ttres  ") == "uno dos tres"


def test_el_trozo_esta_contenido_en_el_original():
    """Propiedad de custodia: nada aparece en un trozo que no estuviera en la fuente."""
    texto = "Contrato #4521 por $1.000.000 con PEREZ & CIA. " * 40
    normalizado = normalizar_espacios(texto)
    for trozo in partir_por_ventana(texto):
        assert trozo in normalizado


# ── Las dos estrategias ──────────────────────────────────────────────────────

def test_ventana_cubre_todo_el_texto():
    texto = "".join(f"palabra{i} " for i in range(500))
    trozos = partir_por_ventana(texto, tamano=200, solape=20)
    assert len(trozos) > 1
    # Con solape, el final del texto tiene que estar en el último trozo.
    assert normalizar_espacios(texto)[-30:] in trozos[-1]


def test_ventana_rechaza_solape_invalido():
    """
    Un solape mayor o igual que la ventana da avance <= 0 y el bucle no termina.
    Sobre un corpus de millones de registros eso es un cuelgue silencioso, así
    que se rechaza en vez de tolerarse.
    """
    with pytest.raises(ValueError, match="menor que"):
        partir_por_ventana("x" * 5000, tamano=100, solape=100)


def test_parrafos_respeta_los_limites():
    """
    La estrategia del G-Brain no parte a mitad de párrafo si puede evitarlo: un
    patrón partido produce una cita sin sentido pericial.
    """
    parrafos = ["Parrafo numero %d con su contenido completo." % i for i in range(30)]
    trozos = partir_por_parrafos("\n\n".join(parrafos), max_chars=300, solape=50)
    assert len(trozos) > 1
    for t in trozos:
        assert t == t.strip()


def test_texto_corto_no_se_trocea():
    assert partir_por_ventana("corto") == ["corto"]
    assert partir_por_ventana("") == []


# ── Hash ─────────────────────────────────────────────────────────────────────

def test_hash_estable_y_utf8():
    """Toda cita de un trozo se ancla en este valor: no puede depender del entorno."""
    assert sha256_texto("Pérez & Cía") == sha256_texto("Pérez & Cía")
    assert len(sha256_texto("x")) == 64
    assert sha256_texto("a") != sha256_texto("b")
