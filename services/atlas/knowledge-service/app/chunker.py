"""
Markdown → chunks. El markdown es la fuente de verdad del G-Brain: se versiona
en git, se lee en claro y se puede auditar sin abrir una base de datos.

El troceo respeta la jerarquía de encabezados para que un chunk nunca mezcle
dos patrones distintos — si un patrón se parte, la cita pierde sentido pericial.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.schemas import KbChunk, KbNamespace

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)

MAX_CHARS = 1400          # ~350 tokens; cabe holgado en el contexto de llama3.1
OVERLAP_CHARS = 180       # solape para no cortar una definición a la mitad


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_frontmatter(raw: str) -> tuple[dict[str, str | list[str]], str]:
    """Frontmatter YAML mínimo (clave: valor y listas [a, b]). Sin dependencias."""
    match = FRONTMATTER_RE.match(raw)
    if not match:
        return {}, raw
    meta: dict[str, str | list[str]] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key] = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
        else:
            meta[key] = value.strip("\"'")
    return meta, raw[match.end():]


def _estimate_tokens(text: str) -> int:
    """Aproximación suficiente para presupuestar contexto (≈4 chars/token en es)."""
    return max(1, len(text) // 4)


def _split_long(text: str) -> list[str]:
    """Parte un bloque largo por párrafos, con solape."""
    if len(text) <= MAX_CHARS:
        return [text]
    parts: list[str] = []
    buffer = ""
    for paragraph in text.split("\n\n"):
        if len(buffer) + len(paragraph) + 2 > MAX_CHARS and buffer:
            parts.append(buffer.strip())
            buffer = buffer[-OVERLAP_CHARS:] + "\n\n" + paragraph
        else:
            buffer = f"{buffer}\n\n{paragraph}" if buffer else paragraph
    if buffer.strip():
        parts.append(buffer.strip())
    return parts


def chunk_document(
    path: Path,
    kb_root: Path,
    kb_version: str,
    default_namespace: KbNamespace,
) -> list[KbChunk]:
    """Trocea un .md en chunks con su ruta de encabezados y procedencia."""
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)

    rel_path = path.relative_to(kb_root).as_posix()
    doc_id = sha256_text(rel_path)[:16]

    ns_raw = meta.get("namespace")
    try:
        namespace = KbNamespace(ns_raw) if isinstance(ns_raw, str) else default_namespace
    except ValueError:
        namespace = default_namespace

    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    case_id = meta.get("case_id") if isinstance(meta.get("case_id"), str) else None
    doc_title = meta.get("title") if isinstance(meta.get("title"), str) else path.stem

    chunks: list[KbChunk] = []
    heading_stack: list[str] = []
    section_lines: list[str] = []

    def flush() -> None:
        text = "\n".join(section_lines).strip()
        section_lines.clear()
        if not text:
            return
        for piece in _split_long(text):
            heading_path = list(heading_stack)
            digest = sha256_text(piece)
            chunk_id = sha256_text(f"{rel_path}|{'/'.join(heading_path)}|{piece}")[:32]
            chunks.append(
                KbChunk(
                    id=chunk_id,
                    doc_id=doc_id,
                    doc_path=rel_path,
                    namespace=namespace,
                    title=str(doc_title),
                    heading_path=heading_path,
                    text=piece,
                    tokens=_estimate_tokens(piece),
                    sha256=digest,
                    kb_version=kb_version,
                    tags=[str(t) for t in tags],
                    case_id=case_id,
                    links=sorted(set(WIKILINK_RE.findall(piece))),
                )
            )

    for line in body.splitlines():
        heading = HEADING_RE.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            heading_stack = heading_stack[: level - 1]
            heading_stack.append(heading.group(2).strip())
            continue
        section_lines.append(line)
    flush()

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
        rel_parts = path.relative_to(kb_root).parts
        folder = rel_parts[0] if len(rel_parts) > 1 else "metodologia"
        try:
            default_ns = KbNamespace(folder)
        except ValueError:
            default_ns = KbNamespace.METODOLOGIA
        chunks.extend(chunk_document(path, kb_root, kb_version, default_ns))
    return chunks
