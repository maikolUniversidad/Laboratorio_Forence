"""
Grafo de conocimiento — la superficie visible del G-Brain Forense.

Dos fuentes, misma forma de salida:

1. **Neo4j** — el grafo real del caso: entidades, evidencias, alertas y las
   relaciones que el pipeline de correlación descubrió.
2. **Wikilinks de la KB** — grafo derivado de `[[enlaces]]` entre documentos
   markdown. Es el modo degradado y también el mapa de la doctrina en sí.

La salida alimenta directamente al visualizador force-directed de Zona 3, así
que nodos y aristas ya vienen con `weight` para el tamaño y grosor del trazo.
"""
from __future__ import annotations

import os
from collections import Counter

import httpx

from shared.tls import verificacion_tls

from app.schemas import (
    BackendStatus,
    GraphEdge,
    GraphNode,
    GraphNodeKind,
    GraphResponse,
    KbChunk,
    KbNamespace,
)

NEO4J_HTTP_URL = os.getenv("NEO4J_HTTP_URL", "")     # p.ej. https://neo4j:7473
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
# La confianza TLS se resuelve por llamada en shared/tls.py.
#
# Aqui habia `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`: si la
# variable no estaba definida -y no lo esta por defecto en ninguna parte- toda
# llamada HTTPS de este servicio corria sin verificar, en silencio. Los
# manifiestos de Zona 1 apuntan a https:// en todas partes, asi que la PKI del
# laboratorio estaba siendo decorativa en el despliegue real.
TIMEOUT = float(os.getenv("GRAPH_TIMEOUT_SECONDS", "20"))

MAX_NODES = int(os.getenv("GRAPH_MAX_NODES", "400"))

# Un caso real tiene miles de nodos; la gráfica sirve para orientar, no para
# volcar el expediente. Se piden los más conectados y se corta en MAX_NODES.
CASE_GRAPH_CYPHER = """
MATCH (n)-[r]->(m)
WHERE n.case_id = $case_id AND m.case_id = $case_id
RETURN
  n.id AS source_id, coalesce(n.label, n.name, n.id) AS source_label, labels(n)[0] AS source_kind,
  m.id AS target_id, coalesce(m.label, m.name, m.id) AS target_label, labels(m)[0] AS target_kind,
  type(r) AS rel_kind, coalesce(r.weight, 1.0) AS rel_weight
LIMIT $limit
"""

_LABEL_TO_KIND = {
    "Persona": GraphNodeKind.ENTITY,
    "Empresa": GraphNodeKind.ENTITY,
    "Entidad": GraphNodeKind.ENTITY,
    "Contrato": GraphNodeKind.ENTITY,
    "Evidencia": GraphNodeKind.EVIDENCE,
    "Alerta": GraphNodeKind.ALERT,
    "Caso": GraphNodeKind.CASE,
    "Patron": GraphNodeKind.PATTERN,
    "Agente": GraphNodeKind.AGENT,
}


class GraphBackend:
    def __init__(self) -> None:
        self.status: BackendStatus = (
            BackendStatus.NOT_CONFIGURED if not NEO4J_HTTP_URL else BackendStatus.CONNECTED
        )
        self.last_error: str | None = None

    @property
    def configured(self) -> bool:
        return bool(NEO4J_HTTP_URL and NEO4J_PASSWORD)

    async def case_graph(self, case_id: str) -> tuple[list[GraphNode], list[GraphEdge]] | None:
        """Grafo del caso desde Neo4j. None si el backend no pudo responder."""
        if not self.configured:
            return None
        payload = {
            "statements": [
                {
                    "statement": CASE_GRAPH_CYPHER,
                    "parameters": {"case_id": case_id, "limit": MAX_NODES * 3},
                }
            ]
        }
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, verify=verificacion_tls(NEO4J_HTTP_URL)) as client:
                resp = await client.post(
                    f"{NEO4J_HTTP_URL}/db/{NEO4J_DATABASE}/tx/commit",
                    auth=(NEO4J_USER, NEO4J_PASSWORD),
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json()
            if body.get("errors"):
                raise ValueError(str(body["errors"][0]))

            nodes: dict[str, GraphNode] = {}
            edges: list[GraphEdge] = []
            degree: Counter[str] = Counter()

            for result in body.get("results", []):
                for row in result.get("data", []):
                    (
                        src_id, src_label, src_kind,
                        tgt_id, tgt_label, tgt_kind,
                        rel_kind, rel_weight,
                    ) = row["row"]
                    if not src_id or not tgt_id:
                        continue
                    for node_id, label, kind in (
                        (src_id, src_label, src_kind),
                        (tgt_id, tgt_label, tgt_kind),
                    ):
                        if node_id not in nodes:
                            nodes[node_id] = GraphNode(
                                id=node_id,
                                label=str(label),
                                kind=_LABEL_TO_KIND.get(kind, GraphNodeKind.ENTITY),
                                case_id=case_id,
                            )
                    edges.append(
                        GraphEdge(
                            source=src_id,
                            target=tgt_id,
                            kind=str(rel_kind),
                            weight=float(rel_weight or 1.0),
                        )
                    )
                    degree[src_id] += 1
                    degree[tgt_id] += 1

            for node_id, node in nodes.items():
                node.weight = 1.0 + degree[node_id] * 0.35

            # Poda por conectividad: se quedan los nodos que estructuran el caso.
            if len(nodes) > MAX_NODES:
                keep = {node_id for node_id, _ in degree.most_common(MAX_NODES)}
                nodes = {k: v for k, v in nodes.items() if k in keep}
                edges = [e for e in edges if e.source in nodes and e.target in nodes]

            self.status = BackendStatus.CONNECTED
            self.last_error = None
            return list(nodes.values()), edges
        except Exception as err:  # noqa: BLE001 — degradación deliberada
            self.status = BackendStatus.ERROR
            self.last_error = f"{type(err).__name__}: {err}"
            return None


def kb_link_graph(chunks: list[KbChunk], kb_version: str) -> GraphResponse:
    """
    Grafo de la doctrina: un nodo por documento, una arista por wikilink.
    Es lo que se dibuja en `/brain` cuando no se está mirando un caso concreto,
    y el respaldo cuando Neo4j no contesta.
    """
    docs: dict[str, GraphNode] = {}
    chunk_count: Counter[str] = Counter()
    edges: list[GraphEdge] = []
    seen_edges: set[tuple[str, str]] = set()

    slug_to_doc: dict[str, str] = {}
    for chunk in chunks:
        doc_key = chunk.doc_path
        chunk_count[doc_key] += 1
        stem = doc_key.rsplit("/", 1)[-1].removesuffix(".md")
        slug_to_doc[stem.lower()] = doc_key
        slug_to_doc[chunk.title.lower()] = doc_key
        if doc_key not in docs:
            kind = (
                GraphNodeKind.PATTERN
                if chunk.namespace == KbNamespace.PATRONES
                else GraphNodeKind.DOC
            )
            docs[doc_key] = GraphNode(
                id=doc_key,
                label=chunk.title,
                kind=kind,
                namespace=chunk.namespace,
                case_id=chunk.case_id,
                meta={"tags": chunk.tags},
            )

    for chunk in chunks:
        source = chunk.doc_path
        for link in chunk.links:
            target = slug_to_doc.get(link.strip().lower())
            if not target or target == source:
                continue
            key = (source, target)
            if key in seen_edges:
                continue
            seen_edges.add(key)
            edges.append(GraphEdge(source=source, target=target, kind="cita"))

    for doc_key, node in docs.items():
        node.weight = 1.0 + chunk_count[doc_key] * 0.25

    return GraphResponse(
        nodes=list(docs.values()),
        edges=edges,
        source="kb_links",
        kb_version=kb_version,
    )
