"""
La frontera 0→2 detecta cualquier alteración del corpus.

Mover el corpus de Zona 0 a Zona 2 no es un `scp`: es un punto de custodia. Un
paquete cuyo manifiesto no cuadre **no entra al laboratorio**, y estas pruebas
son lo que sostiene esa afirmación.

Cada caso reproduce una forma distinta de manipulación. Las cuatro tienen que
fallar, y fallar diciendo cuál fichero y por qué — un "corpus inválido" a secas
no sirve a quien está en Zona 2 decidiendo si lo saca de cuarentena.

Lo que estas pruebas NO demuestran: que el corpus venga de donde dice. Eso lo
garantiza la verificación TLS en el momento de recolectar (`app/red.py`). El
hash solo cubre el tramo entre zonas.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
EXPORTADOR = RAIZ / "services" / "recoleccion" / "scripts" / "exportar_corpus.py"


def _ejecutar(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(EXPORTADOR), *args],
        capture_output=True, text=True,
    )


@pytest.fixture
def paquete(tmp_path: Path) -> Path:
    """Corpus mínimo ya exportado y verificado."""
    origen = tmp_path / "data"
    (origen / "secop").mkdir(parents=True)
    (origen / "contraloria").mkdir(parents=True)
    (origen / "secop" / "a.json").write_text('{"contrato": "A"}', encoding="utf-8")
    (origen / "secop" / "b.json").write_text('{"contrato": "B"}', encoding="utf-8")
    (origen / "contraloria" / "h.json").write_text('{"hallazgo": 1}', encoding="utf-8")

    salida = tmp_path / "traslado"
    r = _ejecutar("--origen", str(origen), "--destino", str(salida), "--etiqueta", "corpus-test")
    assert r.returncode == 0, r.stdout + r.stderr
    return salida / "corpus-test"


def test_paquete_intacto_pasa(paquete: Path):
    """Control: sin esto, que los demás fallen no demuestra nada."""
    r = _ejecutar("--verificar", str(paquete))
    assert r.returncode == 0
    assert "puede salir de cuarentena" in r.stdout


def test_fichero_alterado_se_detecta(paquete: Path):
    """El caso que importa: alguien cambia un contrato en tránsito."""
    (paquete / "secop" / "a.json").write_text('{"contrato": "FALSIFICADO"}', encoding="utf-8")
    r = _ejecutar("--verificar", str(paquete))
    assert r.returncode == 1
    assert "ALTERADO  secop/a.json" in r.stdout
    assert "NO entra al laboratorio" in r.stdout


def test_fichero_ausente_se_detecta(paquete: Path):
    """Suprimir un registro incómodo es tan eficaz como alterarlo."""
    (paquete / "secop" / "b.json").unlink()
    r = _ejecutar("--verificar", str(paquete))
    assert r.returncode == 1
    assert "FALTA     secop/b.json" in r.stdout


def test_fichero_no_declarado_se_detecta(paquete: Path):
    """
    Un fichero de más es tan sospechoso como uno de menos: significa que alguien
    metió algo en el paquete después de sellarlo. Un verificador que solo
    comprueba lo declarado no lo vería.
    """
    (paquete / "secop" / "colado.json").write_text("{}", encoding="utf-8")
    r = _ejecutar("--verificar", str(paquete))
    assert r.returncode == 1
    assert "NO DECLARADO  secop/colado.json" in r.stdout


def test_manifiesto_alterado_se_detecta(paquete: Path):
    """
    Quien altere un fichero intentará recalcular su hash en el manifiesto. El
    hash del propio manifiesto es lo que cierra esa vía.
    """
    ruta = paquete / "manifiesto.json"
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    datos["total_bytes"] = 99999
    ruta.write_text(json.dumps(datos, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    r = _ejecutar("--verificar", str(paquete))
    assert r.returncode == 1
    assert "el manifiesto fue alterado" in r.stdout


def test_sin_manifiesto_no_entra(paquete: Path):
    """Un corpus sin manifiesto no se evalúa: se rechaza."""
    (paquete / "manifiesto.json").unlink()
    r = _ejecutar("--verificar", str(paquete))
    assert r.returncode == 1
    assert "no entra al laboratorio" in r.stdout.lower()


def test_no_sobrescribe_un_paquete_existente(tmp_path: Path, paquete: Path):
    """Un paquete de custodia ya sellado no se pisa."""
    origen = tmp_path / "data"
    r = _ejecutar("--origen", str(origen), "--destino", str(paquete.parent),
                  "--etiqueta", "corpus-test")
    assert r.returncode == 1
    assert "no se sobrescribe" in r.stdout


def test_el_manifiesto_declara_que_no_es_evidencia(paquete: Path):
    """
    El corpus de Zona 0 es base de conocimiento; la evidencia entra por
    Cellebrite. Que el manifiesto lo diga explícitamente evita que río abajo
    alguien lo trate como lo que no es.
    """
    datos = json.loads((paquete / "manifiesto.json").read_text(encoding="utf-8"))
    assert datos["es_evidencia"] is False
    assert datos["naturaleza"] == "corpus-publico"
    assert "condiciones_recoleccion" in datos
