"""
Markdown → trozos que respetan la jerarquía de encabezados. **Stdlib puro.**

El markdown es la fuente de verdad del G-Brain: se versiona en git, se lee en
claro y se audita sin abrir una base de datos. El troceo respeta los encabezados
para que un trozo nunca mezcle dos patrones distintos — si un patrón se parte, la
cita pierde sentido pericial.

Este módulo devuelve un `TrozoMarkdown` neutro y **no conoce `KbChunk`**. Es
deliberado: `shared/` no puede depender de los modelos de un servicio concreto, o
deja de ser compartible. Cada consumidor mapea a su propio modelo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .texto import estimar_tokens, partir_por_parrafos, sha256_texto

ENCABEZADO_RE = re.compile(r"^(#{1,6})\s+(.*)$")
WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class TrozoMarkdown:
    """Un trozo con su procedencia completa. La procedencia no es opcional."""

    id: str
    doc_id: str
    doc_path: str
    titulo: str
    ruta_encabezados: list[str]
    texto: str
    tokens: int
    sha256: str
    enlaces: list[str] = field(default_factory=list)
    meta: dict[str, str | list[str]] = field(default_factory=dict)


def parsear_frontmatter(crudo: str) -> tuple[dict[str, str | list[str]], str]:
    """
    Frontmatter YAML mínimo: `clave: valor` y listas `[a, b]`. Sin dependencias.

    Suficiente para la KB y una dependencia menos que tiene que estar presente
    para que el G-Brain arranque.
    """
    coincidencia = FRONTMATTER_RE.match(crudo)
    if not coincidencia:
        return {}, crudo
    meta: dict[str, str | list[str]] = {}
    for linea in coincidencia.group(1).splitlines():
        if ":" not in linea:
            continue
        clave, _, valor = linea.partition(":")
        clave, valor = clave.strip(), valor.strip()
        if valor.startswith("[") and valor.endswith("]"):
            meta[clave] = [v.strip().strip("\"'") for v in valor[1:-1].split(",") if v.strip()]
        else:
            meta[clave] = valor.strip("\"'")
    return meta, crudo[coincidencia.end():]


def trocear_markdown(
    ruta: Path,
    raiz: Path,
    max_chars: int | None = None,
    solape: int | None = None,
) -> list[TrozoMarkdown]:
    """Trocea un `.md` conservando la ruta de encabezados de cada trozo."""
    crudo = ruta.read_text(encoding="utf-8")
    meta, cuerpo = parsear_frontmatter(crudo)

    ruta_rel = ruta.relative_to(raiz).as_posix()
    doc_id = sha256_texto(ruta_rel)[:16]
    titulo = meta.get("title") if isinstance(meta.get("title"), str) else ruta.stem

    kwargs = {}
    if max_chars is not None:
        kwargs["max_chars"] = max_chars
    if solape is not None:
        kwargs["solape"] = solape

    trozos: list[TrozoMarkdown] = []
    pila: list[str] = []
    lineas_seccion: list[str] = []

    def volcar() -> None:
        texto = "\n".join(lineas_seccion).strip()
        lineas_seccion.clear()
        if not texto:
            return
        for pieza in partir_por_parrafos(texto, **kwargs):
            ruta_enc = list(pila)
            # El id incluye ruta, encabezados y texto: dos secciones con el mismo
            # contenido bajo encabezados distintos son trozos distintos, porque
            # se citan distinto.
            trozos.append(
                TrozoMarkdown(
                    id=sha256_texto(f"{ruta_rel}|{'/'.join(ruta_enc)}|{pieza}")[:32],
                    doc_id=doc_id,
                    doc_path=ruta_rel,
                    titulo=str(titulo),
                    ruta_encabezados=ruta_enc,
                    texto=pieza,
                    tokens=estimar_tokens(pieza),
                    sha256=sha256_texto(pieza),
                    enlaces=sorted(set(WIKILINK_RE.findall(pieza))),
                    meta=meta,
                )
            )

    for linea in cuerpo.splitlines():
        encabezado = ENCABEZADO_RE.match(linea)
        if encabezado:
            volcar()
            nivel = len(encabezado.group(1))
            pila = pila[: nivel - 1]
            pila.append(encabezado.group(2).strip())
            continue
        lineas_seccion.append(linea)
    volcar()

    return trozos
