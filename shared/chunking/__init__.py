"""
Troceo de texto compartido por el laboratorio.

    from shared.chunking import partir_por_ventana, sha256_texto   # stdlib puro
    from shared.chunking.documentos import extraer_texto           # extra opcional

El núcleo es stdlib pura y se importa siempre. `documentos` necesita el grupo
`documentos` de pyproject.toml y por eso NO se reexporta aquí: importarlo desde
este `__init__` obligaría a instalar pdfplumber para usar el troceo de Markdown.
"""
from .markdown import (
    TrozoMarkdown,
    parsear_frontmatter,
    trocear_markdown,
)
from .texto import (
    MAX_CHARS_PARRAFO,
    SOLAPE_PARRAFO,
    SOLAPE_VENTANA,
    TAMANO_VENTANA,
    estimar_tokens,
    normalizar_espacios,
    partir_por_parrafos,
    partir_por_ventana,
    sha256_texto,
)

__all__ = [
    "TrozoMarkdown",
    "parsear_frontmatter",
    "trocear_markdown",
    "MAX_CHARS_PARRAFO",
    "SOLAPE_PARRAFO",
    "SOLAPE_VENTANA",
    "TAMANO_VENTANA",
    "estimar_tokens",
    "normalizar_espacios",
    "partir_por_parrafos",
    "partir_por_ventana",
    "sha256_texto",
]
