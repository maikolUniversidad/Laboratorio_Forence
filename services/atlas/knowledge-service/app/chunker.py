"""
Markdown → `KbChunk`. Adaptador sobre `shared/chunking`.

El troceo en sí vive ahora en `shared/chunking/markdown.py`, que devuelve un
`TrozoMarkdown` neutro. Aquí solo se le añade lo que es propio del G-Brain: el
namespace de la KB, la versión de la base de conocimiento y el `case_id`.

La separación no es ceremonia. `shared/` no puede importar `app.schemas` sin
dejar de ser compartible —quedaría atado a los modelos de un servicio— así que la
frontera está en que el troceo devuelve datos y este módulo los tipa.

Los identificadores de trozo se calculan con la misma fórmula que antes
(`sha256(ruta|encabezados|texto)[:32]`), de modo que un trozo ya almacenado
conserva su id tras esta refactorización. Si cambiaran, toda cita pericial
existente dejaría de resolver.
"""
from __future__ import annotations

from pathlib import Path

from app.schemas import KbChunk, KbNamespace
from shared.chunking import sha256_texto, trocear_markdown

# Reexportado por compatibilidad: `keyword.py` y `retrieval.py` lo usan.
sha256_text = sha256_texto


def chunk_document(
    path: Path,
    kb_root: Path,
    kb_version: str,
    default_namespace: KbNamespace,
) -> list[KbChunk]:
    """Trocea un `.md` de la KB en `KbChunk` con su procedencia."""
    chunks: list[KbChunk] = []

    for trozo in trocear_markdown(path, kb_root):
        meta = trozo.meta

        # El frontmatter manda sobre el namespace por carpeta, pero un valor
        # inválido no puede tumbar la carga de la KB entera: se degrada al de la
        # carpeta, que siempre es válido.
        ns_crudo = meta.get("namespace")
        try:
            namespace = KbNamespace(ns_crudo) if isinstance(ns_crudo, str) else default_namespace
        except ValueError:
            namespace = default_namespace

        tags = meta.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]

        case_id = meta.get("case_id") if isinstance(meta.get("case_id"), str) else None

        chunks.append(
            KbChunk(
                id=trozo.id,
                doc_id=trozo.doc_id,
                doc_path=trozo.doc_path,
                namespace=namespace,
                title=trozo.titulo,
                heading_path=trozo.ruta_encabezados,
                text=trozo.texto,
                tokens=trozo.tokens,
                sha256=trozo.sha256,
                kb_version=kb_version,
                tags=[str(t) for t in tags],
                case_id=case_id,
                links=trozo.enlaces,
            )
        )

    return chunks


def load_kb(kb_root: Path, kb_version: str) -> list[KbChunk]:
    """
    Carga toda la KB desde disco. La carpeta de primer nivel define el namespace
    por defecto (kb/patrones/*.md → namespace=patrones), y el frontmatter manda
    si está presente.
    """
    if not kb_root.exists():
        return []
    chunks: list[KbChunk] = []
    for path in sorted(kb_root.rglob("*.md")):
        partes = path.relative_to(kb_root).parts
        carpeta = partes[0] if len(partes) > 1 else "metodologia"
        try:
            ns_defecto = KbNamespace(carpeta)
        except ValueError:
            ns_defecto = KbNamespace.METODOLOGIA
        chunks.extend(chunk_document(path, kb_root, kb_version, ns_defecto))
    return chunks
