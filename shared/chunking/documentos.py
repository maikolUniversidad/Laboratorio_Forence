"""
Extracción de texto de PDF, DOCX y XLSX — **extra opcional**.

Este es el único módulo de `shared/chunking/` con dependencias fuera de la
stdlib, y por eso vive aparte: el núcleo (`texto.py`, `markdown.py`) tiene que
seguir importándose y funcionando sin que nada de esto esté instalado.

Las dependencias se importan **dentro** de cada función, no arriba. Así
`import shared.chunking` no falla en un despliegue que no procesa documentos —el
portal de Zona 3, por ejemplo, que solo sirve resultados— y el error, cuando
llega, dice exactamente qué instalar.

Se instalan con el grupo `documentos` de `pyproject.toml`.
"""
from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger("shared.chunking.documentos")

EXTENSIONES = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".txt", ".md"}


class DependenciaAusente(RuntimeError):
    """Falta un extra opcional. El mensaje dice cuál y cómo instalarlo."""


def _exigir(modulo: str, paquete: str):
    try:
        return __import__(modulo)
    except ImportError as err:
        raise DependenciaAusente(
            f"Para leer este formato hace falta '{paquete}', que es un extra "
            f"opcional. Instala el grupo: uv sync --group documentos"
        ) from err


def extraer_pdf(ruta: Path) -> str:
    pdfplumber = _exigir("pdfplumber", "pdfplumber")
    with pdfplumber.open(ruta) as pdf:
        # `extract_text()` devuelve None en páginas que son solo imagen. Se
        # sustituye por cadena vacía y NO se silencia el hecho: un PDF escaneado
        # entero produce texto vacío, y quien lo procese debe poder notarlo en
        # lugar de creer que el documento no decía nada.
        paginas = [p.extract_text() or "" for p in pdf.pages]
    vacias = sum(1 for p in paginas if not p.strip())
    if vacias and vacias == len(paginas):
        logger.warning(
            "PDF sin texto extraible (%s): %d paginas, probablemente escaneado. "
            "Necesitaria OCR, que no se aplica aqui.", ruta.name, len(paginas),
        )
    elif vacias:
        logger.info("PDF %s: %d de %d paginas sin texto extraible", ruta.name, vacias, len(paginas))
    return " ".join(paginas)


def extraer_docx(ruta: Path) -> str:
    docx = _exigir("docx", "python-docx")
    documento = docx.Document(str(ruta))
    partes = [p.text for p in documento.paragraphs]
    # Las tablas no están en `paragraphs`. En documentos de contratación es justo
    # donde vive lo que interesa —cuadros de oferentes, valores, plazos—, así que
    # omitirlas perdía la parte sustantiva del documento.
    for tabla in documento.tables:
        for fila in tabla.rows:
            partes.append(" ".join(c.text for c in fila.cells))
    return " ".join(p for p in partes if p)


def extraer_excel(ruta: Path) -> str:
    openpyxl = _exigir("openpyxl", "openpyxl")
    libro = openpyxl.load_workbook(str(ruta), data_only=True, read_only=True)
    try:
        partes: list[str] = []
        for hoja in libro.worksheets:
            for fila in hoja.iter_rows(values_only=True):
                celdas = " ".join(str(c) for c in fila if c is not None)
                if celdas:
                    partes.append(celdas)
        return " ".join(partes)
    finally:
        # read_only deja descriptores abiertos hasta cerrar el libro. Sobre miles
        # de adjuntos, no cerrarlo agota los descriptores del proceso.
        libro.close()


def extraer_texto(ruta: str | Path) -> str:
    """
    Texto plano de un documento, según su extensión.

    Devuelve cadena vacía para formatos no soportados en vez de lanzar: el
    recolector procesa lotes grandes de adjuntos heterogéneos y un `.zip` suelto
    no debe detener el lote. Lo que sí lanza es la falta de una dependencia, que
    es un error de despliegue y hay que verlo.
    """
    ruta = Path(ruta)
    sufijo = ruta.suffix.lower()

    if sufijo == ".pdf":
        return extraer_pdf(ruta)
    if sufijo in (".docx", ".doc"):
        return extraer_docx(ruta)
    if sufijo in (".xlsx", ".xls"):
        return extraer_excel(ruta)
    if sufijo in (".txt", ".md"):
        return ruta.read_text(encoding="utf-8", errors="ignore")

    logger.info("Formato no soportado, se omite: %s", ruta.name)
    return ""
