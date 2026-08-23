# Adaptación de FounderOS al Laboratorio Forense Digital

Referencia de origen: [FounderOS-DEMO](https://github.com/Bennettxai/FounderOS-DEMO)
(Next.js + TypeScript, MIT). Lo que se tomó son **patrones de arquitectura**, no
código: aquel proyecto es un panel de operaciones para emprendedores con datos
sembrados; este es un laboratorio pericial air-gapped en Python. Portar los
archivos no habría tenido sentido; portar las ideas, sí.

## Qué se tomó y en qué se convirtió

| FounderOS | Aquí | Por qué encajaba |
|---|---|---|
| **G-Brain** — markdown como verdad, chunking, embeddings, retrieval híbrido con RRF | `services/atlas/knowledge-service` — G-Brain Forense | El laboratorio ya necesitaba RAG + KG (Libros V y VI de Perseo). El markdown versionado da auditabilidad: un patrón se lee sin abrir una base de datos |
| **Degradación elegante** — si el vector store cae, `grep` local sobre el markdown | Cascada `híbrido → léxico → grep`, declarada en cada respuesta | En air-gap no hay a quién llamar si Qdrant no arranca. Y el peritaje debe declarar con qué calidad de búsqueda se produjo cada hallazgo |
| **Memoria compartida** — todos los agentes consultan el mismo store | Igual, pero con **aislamiento por caso**: el namespace `caso` solo se abre con `case_id` explícito | Compartir doctrina, sí; filtrar evidencia entre expedientes, jamás |
| **Agentes con `run()` real** y corridas persistidas en el tablero | `ForensicAgent.run()` + `AgentRun` en `store.py` + `/activity` | Convierte "agente" de prompt a objeto con trabajo verificable |
| **Conductor** — `@agente` explícito o routing por modelo | `app/conductor.py`, con un escalón intermedio de reglas léxicas | El perito no debería saber que existen ocho agentes. Las reglas evitan gastar GPU en lo obvio |
| **`chatTools()`** — herramientas de solo lectura por agente | `tools.py` + `descriptor.tools`, autorizadas por agente | Un agente no puede leer lo que no declaró |
| **Broadcast** — una pregunta a todo el equipo | `AgentRuntime.broadcast()` | Útil cuando el perito no sabe a quién preguntar |
| **Estado honesto de conectores** (`connected` / `not_configured` / `error`) | `BackendStatus` en el G-Brain, `degraded` en toda respuesta | Es la misma disciplina que exige la cadena de custodia: nada se da por bueno sin verificar |
| **Capa de repositorio** — cambiar la fuente no obliga a reescribir la app | `store.py` (SQLite → PostgreSQL) y `ServiceBackedAgent` | El runtime no reimplementa análisis; delega en su microservicio |
| **Grafo `/brain`** con d3-force | Simulación propia, **sin dependencias**, hoy en el repositorio `lab-forense-frontend` | En air-gap no hay CDN. d3 se sustituyó por ~120 líneas de Verlet amortiguado. Vivía en `case-portal/app/static/graph.html` hasta que el Bloque 2 separó el frontend; la restricción que lo motivó sigue vigente al otro lado |

## Lo que NO se trajo, y por qué

- **`larp-first`** (datos sembrados para que todo se vea funcional). Aquí un dato
  inventado en pantalla es un riesgo jurídico. Si un servicio no responde, la
  respuesta dice que no respondió.
- **Escritura desde agentes.** En FounderOS un agente puede publicar o agendar.
  Aquí todo agente es de solo lectura: la única escritura del sistema es la firma
  del perito, en Zona 3.
- **Vercel AI SDK / proveedores externos.** Reemplazado por `llm.py` contra
  Ollama o vLLM local, con `LLM_PROVIDER=stub` determinista para tests.
- **Colorways seleccionables.** Se sustituyó por una paleta validada (ver abajo).

## Componentes nuevos

### 1. `services/atlas/knowledge-service` — G-Brain Forense (puerto 8103)

```
app/schemas.py     contratos; todo hit sale con chunk_sha256 + kb_version
app/chunker.py     markdown → chunks respetando encabezados; frontmatter propio
app/keyword.py     BM25 Okapi en memoria, stdlib puro + fallback grep
app/vectors.py     Qdrant + embeddings vía Ollama; reporta estado, no lanza
app/fusion → retrieval.py   RRF (k=60) y cascada de degradación
app/graph.py       Neo4j (grafo del caso) y wikilinks (grafo de doctrina)
app/main.py        API
kb/                la base de conocimiento en markdown
```

Endpoints principales:

| Método | Ruta | Uso |
|---|---|---|
| `POST` | `/kb/query` | consulta completa (modo, namespaces, top_k) |
| `POST` | `/kb/search` | atajo para agentes |
| `GET` | `/kb/graph` | grafo de doctrina (wikilinks) |
| `GET` | `/kb/graph/case/{id}` | grafo del caso desde Neo4j |
| `GET` | `/kb/chunks/{id}` | texto completo de una cita, para verificarla |
| `GET` | `/kb/status` | estado honesto de cada backend |
| `POST` | `/kb/reload`, `/kb/index/vectors` | operación (admin) |

**Por qué BM25 propio y no una librería**: el índice léxico es el suelo firme
del air-gap. Sin GPU, sin red y sin Qdrant, el G-Brain sigue contestando.
Depender de un paquete para eso habría sido una dependencia de más en el único
componente que no puede fallar.

### 2. `services/atlas/agent-runtime` — runtime de agentes (puerto 8101)

```
app/schemas.py     AgentDescriptor, AgentRun, ToolCall, Broadcast…
app/agents/base.py contrato ForensicAgent + ServiceBackedAgent
app/agents/roster.py  los 8 agentes
app/tools.py       7 herramientas de solo lectura con citas
app/llm.py         Ollama / vLLM / stub
app/chat.py        bucle de herramientas acotado (MAX_TOOL_ROUNDS)
app/conductor.py   routing @explícito → reglas → modelo
app/runtime.py     ejecución, persistencia, broadcast, auditoría
app/store.py       SQLite/PostgreSQL
```

**Roster** — los `id` coinciden con los `agent_type` que emite el planificador de
ATLAS, así que una tarea del plan se despacha sin traducción:

| id | rol | patrones | herramientas |
|---|---|---|---|
| `normalization-agent` | pipeline | — | — |
| `enrichment-agent` | pipeline | — | `entity_lookup`, `kb_search` |
| `forensic-digital-agent` | especializado | FOR-P01, FOR-P02 | `forensic_timeline`, `entity_lookup`, `kb_search`, `case_graph` |
| `secop-agent` | especializado | SECOP-P01..P03 | `secop_processes`, `case_graph`, `entity_lookup`, `kb_search` |
| `multi-case-agent` | especializado | SECOP-P03, FOR-P02 | `cross_case_lookup`, `entity_lookup`, `case_graph`, `kb_search` |
| `alert-agent` | pipeline | — | `case_alerts`, `kb_search`, `case_graph` |
| `report-agent` | pipeline | — | `case_alerts`, `kb_search` |
| `doctrina-agent` | apoyo | — | `kb_search` (sin acceso a casos) |

**División con ATLAS**: el orquestador *decide qué hacer* (planifica, ordena
dependencias, escala al humano); el runtime *lo hace y deja registro*. ATLAS no
sabe cómo corre un agente; el runtime no sabe por qué se le pidió.

**Invariantes codificadas, no documentadas**:

- `AlertAgent.run()` y `ReportAgent.run()` fuerzan `requires_human_validation=True`
  responda lo que responda el servicio de respaldo.
- El Conductor le quita el `case_id` al agente de doctrina antes de entregarle
  el mensaje: ese agente no tiene por qué ver expedientes.
- `chat.py` rechaza toda herramienta que el agente no haya declarado.
- Un servicio caído produce `ok=False` con el motivo, nunca una respuesta
  plausible.

### 3. Visualizador de grafo — `services/perito/case-portal/app/static/graph.html`

Servido en Zona 3 en `/cases/{case_id}/graph/view`. El armazón HTML va sin datos
(una navegación de navegador no puede portar el bearer token); la página pide
`/cases/{case_id}/graph`, que sí exige autenticación y queda auditado.

**Cero dependencias externas.** La simulación de fuerzas —resorte en aristas,
repulsión O(n²), atracción al centro, colisión— está implementada en el archivo.
Con el tope de 400 nodos del `knowledge-service` corre de sobra a 60 fps, y evita
traer d3 por una red que no existe. La respuesta lleva `Content-Security-Policy`
sin orígenes externos permitidos.

**Codificación visual.** Un grafo pone todos los pares de tipos en pantalla a la
vez, así que solo tres tonos superan la verificación de daltonismo con todos los
pares (validado en claro y oscuro):

| Rol | Claro | Oscuro | Forma |
|---|---|---|---|
| Entidad | `#2a78d6` | `#3987e5` | círculo |
| Evidencia / Documento | `#1baf7a` | `#199e70` | cuadrado / círculo |
| Alerta | `#eb6834` | `#d95926` | triángulo |
| Caso / Agente (estructural) | `#898781` | `#898781` | hexágono / cuadrado |

La **forma** y la **etiqueta directa** son el canal secundario: la identidad
nunca depende del color. Incluye vista de tabla equivalente, leyenda que filtra
por tipo, búsqueda, foco por clic con atenuación del resto, y aviso visible
cuando el grafo llega degradado.

### 4. Base de conocimiento inicial — `knowledge-service/kb/`

11 documentos, 66 chunks:

- `patrones/` — 5 patrones de tesis con umbrales, contra-hipótesis obligatorias
  y qué NO es cada patrón.
- `legal/` — marco de contratación estatal, cadena de custodia digital.
- `jerga/` — léxico colombiano para NER, con su advertencia de sesgo.
- `metodologia/` — validación del perito, replicabilidad y versionado, cómo
  escribir un patrón.

Los `[[wikilinks]]` entre documentos son los que construyen el grafo de doctrina
de `/kb/graph`.

## Configuración

```bash
# knowledge-service
KB_PATH=/kb
KB_VERSION=kb-patrones-v1.0
QDRANT_URL=https://qdrant.lab-zona1.svc.cluster.local:6333
EMBEDDING_URL=http://ollama.lab-zona1.svc.cluster.local:11434
EMBEDDING_MODEL=nomic-embed-text-v1
NEO4J_HTTP_URL=https://neo4j.lab-zona1.svc.cluster.local:7473
GRAPH_MAX_NODES=400

# agent-runtime
LLM_PROVIDER=ollama          # ollama | openai | stub
LLM_URL=http://ollama.lab-zona1.svc.cluster.local:11434
LLM_MODEL=llama3.1:70b
LLM_TEMPERATURE=0            # determinismo: exigido por el informe
LLM_SEED=42
KNOWLEDGE_SERVICE_URL=https://knowledge-service.lab-zona1.svc.cluster.local:8103
RUNTIME_DB_PATH=/tmp/agent-runtime.db
MAX_TOOL_ROUNDS=3
```

Sin `LLM_URL` el runtime arranca en `stub`: determinista, offline y explícito
sobre que no hubo inferencia. Sin `QDRANT_URL` el G-Brain opera en modo léxico y
lo declara en cada respuesta.

## Verificación ejecutada

- G-Brain: 66 chunks / 11 documentos cargados; consultas en español devuelven el
  patrón correcto; aislamiento por caso confirmado; degradación a grep confirmada;
  grafo de doctrina con 11 nodos y 25 aristas resueltas desde wikilinks.
- Runtime: 8 agentes registrados; corrida sin `case_id` falla limpio; corrida con
  servicio caído degrada y persiste; 8/8 casos de routing correctos; aislamiento
  doctrina/caso confirmado; broadcast responde por los 8.
- Paleta: verificada con el validador (todos los pares, claro y oscuro).

## Pendiente

- Los microservicios que respaldan a los agentes (`normalization-service`,
  `enrichment-service`, `forensic-digital`, `alert-service`, `report-service`,
  `multi-case`) todavía no existen: el runtime los llama y degrada correctamente,
  pero no hay nadie al otro lado salvo `secop-analysis` y `correlation-service`.
- ATLAS aún no despacha las tareas del plan al runtime (`_execute_plan` sigue
  comentado en el orquestador).
- Falta un `Dockerfile` por servicio y la entrada en `Makefile` / compose.
