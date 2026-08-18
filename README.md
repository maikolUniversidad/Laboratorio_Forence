# Laboratorio Forense Digital con IA

Backend del laboratorio que analiza evidencia de casos de corrupción en Colombia y
produce **prueba pericial defendible ante un juez**.

Este repositorio contiene **solo el backend**. El frontend vive en un repositorio
aparte y se comunica con nosotros únicamente por contrato HTTP: el `openapi.json`
versionado que publica este repo (ver [ADR 0005](docs/adr/0005-separacion-front-back.md)).

---

## Por qué el dominio manda sobre la técnica

Casi todas las decisiones de este repositorio se explican por una sola cosa: lo que
produce el sistema tiene que sostenerse en un estrado. Eso no es una consideración de
producto, es una restricción de ingeniería, y aparece en el código.

### Reglas inderogables

Ninguna de estas seis se negocia. Si una tarea choca con alguna, la tarea está mal
planteada.

#### 1. Human-in-the-loop

La IA filtra, correlaciona y **genera alertas**. El perito humano **valida, firma y
defiende**. Ninguna ruta del sistema puede emitir una conclusión sin validación humana.

Todo agente es de solo lectura. La única escritura que produce el sistema es la firma
del perito. Si encuentras una ruta en la que un agente escribe una conclusión, es un
defecto, no una funcionalidad.

#### 2. Reproducibilidad

Todo lo que alimente un informe debe poder repetirse y dar lo mismo. Un peritaje que
no se puede replicar no es peritaje.

Por eso [`llm.py`](services/atlas/agent-runtime/app/llm.py) fija `temperature=0` y
`seed=42`. **No introduzcas no-determinismo en esas rutas**: nada de muestreo
aleatorio, nada de `datetime.now()` dentro del cómputo, nada de orden de iteración
dependiente del hash.

#### 3. Cadena de custodia

Todo artefacto lleva hash SHA-256 y registro *append-only* de quién lo tocó, cuándo, y
con qué versión de modelo y de base de conocimiento. El registro no se edita ni se
compacta: se anexa.

#### 4. Aislamiento estricto por expediente

Ninguna consulta, recorrido de grafo o recuperación RAG puede cruzar expedientes. Es
literalmente la diferencia entre prueba admisible e inadmisible.

Se implementa con **dos barreras independientes**, nunca una sola capa
(ver [ADR 0003](docs/adr/0003-neo4j-community.md)). La suite de tests de aislamiento es
bloqueante: si no pasa, no se despliega nada.

#### 5. Ninguna configuración ausente degrada un control de seguridad

Si falta la clave, el bundle de CA o el certificado, el servicio **falla**. Nunca sigue
funcionando "sin verificar".

Esta regla se escribió después de encontrar el mismo defecto tres veces: `auth-service`
aceptaba cualquier firma JWT si no encontraba la clave pública; ocho ficheros de Zona 1
hacían `TLS_VERIFY = os.getenv("TLS_CA_BUNDLE", "") or False`; y los siete scrapers de
Zona 0 llevaban `verify=False`. En los tres casos el disparador era una variable ausente
o un fichero que no estaba — nunca una decisión.

#### 6. Nada que requiera red dentro de Zona 1

Zona 1 es air-gap total. El error más grave que se puede cometer en este repositorio es
colocar código que abre una conexión a internet dentro de Zona 1. Los scrapers usan
Selenium: viven en Zona 0 y en ninguna otra parte.

---

## Las cuatro zonas

Cuatro zonas con fronteras duras. El corte no es organizativo, es de seguridad.

| Zona | Nombre | Red | Qué vive ahí |
|---|---|---|---|
| **0** | Recolección | DMZ **con** internet | Scrapers de fuentes públicas colombianas. Exporta corpus validado y hasheado |
| **2** | Traslado | Ninguna — medio físico | Disco cifrado, verificación SHA-256, cuarentena |
| **1** | Laboratorio | **Air-gap total** | GPU, evidencia, LLM local (Ollama/vLLM), agentes, correlación |
| **3** | Acceso | On-premise aislado | Solo resultados, **nunca** evidencia. WAF, TLS, y el modelo de acceso del [ADR 0009](docs/adr/0009-modelo-de-acceso-zona3.md) |

El flujo es unidireccional: `0 → 2 → 1 → 3`. Zona 1 nunca contesta hacia Zona 0, y
Zona 3 nunca alcanza la evidencia.

### La frontera 0→2 es un punto de custodia

Mover el corpus de Zona 0 a Zona 2 **no es un `scp`**. Es empaquetado con manifiesto y
SHA-256 por archivo, verificado al otro lado antes de salir de cuarentena. Un corpus que
llega sin manifiesto válido no entra al laboratorio.

---

## Los dos espacios de datos

Esta distinción es fácil de pasar por alto y rompe cosas si se pasa por alto.

**Corpus público (Zona 0).** SECOP, Contraloría, datos.gov, CUIPO, SUIFP, SGR,
Registraduría. Es *case-agnostic* por definición: se raspa una vez y sirve a N
expedientes. Duplicar SECOP entero por cada expediente sería absurdo, así que **el
corpus público no lleva `expediente_id`**.

**Evidencia y derivados (Zona 1).** Volcados forenses, chunks, entidades extraídas,
correlaciones, alertas, informes. Aquí **`expediente_id` es obligatorio en todo
documento**, y toda función de acceso a datos lo recibe como parámetro obligatorio: la
API está diseñada para que sea imposible escribir una consulta sin expediente.

El vínculo entre ambos espacios se crea **en la ingesta de Zona 1**, no antes. Es ahí
donde un registro del corpus público pasa a estar asociado a un expediente concreto, y
es ahí donde vive el aislamiento.

---

## Los cuatro desplegables

Dieciocho módulos, cuatro procesos. Cada módulo tiene interfaz explícita y **es un
microservicio futuro**: se extrae el día que demuestre necesitar escalado propio, no
antes (ver [ADR 0004](docs/adr/0004-granularidad-despliegue.md)).

| Desplegable | Zona | Razón de existir por separado |
|---|---|---|
| `recoleccion` | 0 | Necesita internet |
| `lab-core` | 1 | Monolito modular: todos los módulos del laboratorio en un proceso |
| `gpu-worker` | 1 | Workers ARQ de embeddings e inferencia: escala por GPU, no por peticiones |
| `portal-zona3` | 3 | Zona distinta, superficie expuesta, solo lectura de resultados |

### Los dieciocho módulos de `lab-core`

| Grupo | Módulos | Responsabilidad |
|---|---|---|
| Core (3) | `auth`, `audit`, `policy` | Identidad, bitácora inmutable, reglas de acceso |
| Atlas (4) | `orchestrator`, `agent_runtime`, `knowledge`, `memory` | Plan del caso, ejecución de agentes, G-Brain/RAG, estado |
| Pipeline (6) | `ingestion`, `normalization`, `enrichment`, `correlation`, `alerting`, `reporting` | De evidencia cruda a informe |
| Especializados (3) | `secop`, `forensic_digital`, `multi_case` | Contratación, EXIF/coubicación, cruce entre expedientes |
| Transversal (2) | `boveda`, `entidades` | WORM + custodia; entidad canónica para el cruce |

Viven en [`modules/`](modules/) y se resuelven **por nombre**, con
`modules.registro.obtener()`, nunca importándose entre sí — eso es lo que permite
sustituir una llamada en proceso por una de red el día de la extracción sin tocar al
consumidor. `python scripts/verificar-fronteras.py` lo verifica y falla el build si
alguno cruza la frontera.

De los dieciocho, **ocho tienen implementación parcial y diez estaban vacíos**: eran los
servicios fantasma a los que `agent-runtime` despachaba por HTTP a puertos que nunca
existieron. Ahora existen como módulos que cumplen el contrato y declaran con precisión
qué falta, en vez de producir un error de conexión que no dice nada.

**`entidades` es la pieza que hace posible correlacionar.** Es una colección canónica
con NIT/cédula como llave natural, a la que apuntan tanto los registros de SECOP como
las entidades extraídas de volcados forenses. Sin ella el sistema no cruza nada.

### Un repositorio, extracción preparada

El backend es un monorepo. Cada módulo es un paquete `uv` con su propio contrato y sus
propios tests, y la frontera de imports se verifica en CI: si `correlation` importa algo
interno de `secop`, el build falla.

Cuando un módulo justifique su propio repositorio, `make split-repo MODULO=<nombre>`
lo extrae con **su histórico completo** vía `git subtree split`. La separación es un
comando, no una migración — y el histórico no se fragmenta, que en un sistema probatorio
importa: dentro de dos años, un solo `git log` tiene que poder responder con qué código
exacto se produjo un informe.

---

## Stack

| Capa | Elección | Nota |
|---|---|---|
| API | FastAPI + Pydantic v2 | |
| Servidor | Uvicorn | |
| Base de datos | MongoDB | Sustituye a PostgreSQL y al SQLite del recolector ([ADR 0002](docs/adr/0002-mongodb.md)) |
| Vectores | **Qdrant** | Se conserva: `$vectorSearch` es de Atlas, no de Community ([ADR 0010](docs/adr/0010-qdrant-para-vectores.md)) |
| Grafo | **Neo4j Community** | Enterprise es comercial de pago ([ADR 0003](docs/adr/0003-neo4j-community.md)) |
| Objetos | MinIO (WORM) | Blobs de evidencia. **Nunca GridFS**: hasta 200 TB por caso |
| Driver Mongo | API asíncrono de PyMongo 4.9+ | **No Motor**: deprecado desde mayo 2025, EOL mayo 2026 ([ADR 0006](docs/adr/0006-pymongo-async.md)) |
| Cola de tareas | ARQ sobre Redis | Un caso tarda horas; la API no puede bloquear ([ADR 0007](docs/adr/0007-arq-redis.md)) |
| Secretos | Vault | |
| Dependencias | `uv` con lockfile | Reproducibilidad y builds offline ([ADR 0008](docs/adr/0008-uv-lockfile.md)) |
| Observabilidad | Prometheus + Grafana | |

---

## Cómo se levanta

Requisitos: `uv`, `docker`, `kubectl` con Kustomize, `make`.

### Dependencias

```bash
make deps-sync
```

Instala el entorno desde `uv.lock`. En air-gap, `uv` resuelve contra el mirror interno
(devpi) sin tocar PyPI — el lockfile ya fija todas las versiones y hashes.

Otros comandos de dependencias:

| Comando | Qué hace |
|---|---|
| `make deps-lock` | Regenera `uv.lock` (requiere red; se ejecuta fuera de Zona 1) |
| `make deps-sync` | Instala el entorno exactamente como lo fija el lock |
| `make deps-export` | Regenera los `requirements*.txt` desde el lock |
| `make deps-tree` | Árbol de dependencias resueltas |

### Zona 0 — recolección

```bash
make zona0-up
```

Único desplegable con salida a internet. Sus NetworkPolicies lo permiten
explícitamente, y solo a él.

### Zona 1 — laboratorio

```bash
make zona1-up
```

Air-gap. Levanta `lab-core` y `gpu-worker` sobre el overlay de producción.

### Zona 3 — portal del perito

```bash
make zona3-up
```

### Desarrollo

```bash
make dev-up
```

Overlay de desarrollo: recursos reducidos, sin GPU.

`make help` lista la operación completa.

> **Nota.** El repositorio está a mitad de una migración planificada por bloques (ver
> abajo). Este README describe la arquitectura **objetivo**, que es la que gobierna las
> decisiones — no un inventario de lo ya construido.

### El contrato con el frontend

```bash
make openapi
```

Genera `contracts/case-portal.openapi.json`, que se versiona en el repositorio. Es el
**único** contrato con `lab-forense-frontend`. De sus `operation_id` salen los nombres de
las funciones del cliente TypeScript, así que son explícitos y estables: no cambian
solos.

`make openapi-check` no escribe: falla si el contrato guardado ya no coincide con el
código. Va en CI, porque un contrato desactualizado significa que el frontend está
generando su cliente contra una API que ya no existe.

El generador **verifica además de exportar**. Rechaza cualquier operación sin
`response_model`, sin `tags`, o con un `operation_id` autogenerado por FastAPI a partir
del nombre de la función Python — porque entonces renombrar un handler rompería el
frontend en silencio.

---

## Estructura

```
services/          Servicios actuales (en migración a modules/ — ver ADR 0004)
  core/            auth-service, audit-service
  atlas/           orchestrator, agent-runtime, knowledge-service
  pipeline/        ingestion-service, correlation-service
  specialized/     secop-analysis
  perito/          case-portal
  recoleccion/     Zona 0 — scrapers y frontera de exportación 0→2
contracts/         openapi.json versionado — el contrato con el frontend
tests/             Suite de pruebas (`make test`)
modules/           Los 18 módulos de lab-core, con frontera verificada
shared/            Código transversal: modelos, cripto, chunking, datos, tareas
k8s/               Kustomize: base, overlays dev/prod, network policies, RBAC
infrastructure/    Vault, nginx, Prometheus
scripts/           Operación: PKI, secretos, integridad, traslado
docs/adr/          Decisiones de arquitectura registradas
```

### La base de conocimiento es código fuente

[`services/atlas/knowledge-service/kb/`](services/atlas/knowledge-service/kb/) contiene
la doctrina en Markdown: patrones de corrupción, léxico colombiano, marco legal,
metodología. **Está versionada y se trata como código fuente**: se revisa, se testea y
cambia con commit. Un informe declara con qué versión de la KB se produjo.

---

## Convenciones

- **Comentarios en español**, y explican el **porqué**, no el qué. El código ya dice qué
  hace; lo que se pierde con el tiempo es la razón por la que se hizo así.
- **Diseño defensivo.** El chunker y el índice léxico son stdlib puro *a propósito*: el
  G-Brain tiene que arrancar aunque Mongo y Neo4j estén caídos. En air-gap no hay a
  quién llamar cuando algo no levanta.
- **Estado honesto.** Si un backend no responde, la respuesta lo dice (`degraded`,
  `not_configured`). Nunca se rellena con datos sembrados: un dato inventado en pantalla
  es un riesgo jurídico.
- **Commits atómicos**, Conventional Commits en español, con el porqué en el cuerpo.

---

## Estado de la migración

El repositorio se está reorganizando por bloques. Cada bloque termina con un commit
atómico y una revisión.

| Bloque | Qué hace | Estado |
|---|---|---|
| 0 | Rama, README, ADRs, dependencias con `uv` | **Hecho** |
| 1 | Neo4j Enterprise → Community | **Hecho** |
| 2 | Separar el frontend; OpenAPI como contrato | **Hecho** |
| 3 | Absorber el recolector como Zona 0 (`k8s/zona0/`, frontera 0→2) | **Hecho** |
| 4 | Unificar el chunking duplicado en `shared/chunking/` | **Hecho** |
| 5 | Modelo de datos MongoDB ([`docs/modelo-datos.md`](docs/modelo-datos.md)) | **Propuesta escrita**, pendiente de revisión |
| 6 | Capa de datos, migración SQLite→Mongo, retirar PostgreSQL | **Hecho** |
| 7 | Los 10 servicios fantasma → módulos; ARQ; reorganizar `k8s/` | **Hecho** |
| 8 | Testing: aislamiento, custodia, frontera, golden tests | **Hecho** |
| 9 | CI/CD offline (Harbor + devpi), escaneo de secretos | **Hecho** |

### Deuda conocida

Anotada aquí para que no se pierda, no para excusarla:

- **`/auth/logout` no revoca nada.** Devuelve 200 y el token sigue válido hasta que
  expira (60 min por defecto): un token robado no se puede matar. Se cierra con
  blocklist por `jti` en Redis consultada desde `/auth/verify`. Bloque 7, cuando exista
  el ciclo de vida de la conexión a Redis.
- **TOTP sin protección de reutilización**, y phishable por diseño. El código sirve
  durante ~90 s y quien lo intercepte puede reusarlo. La corrección de fondo es
  WebAuthn/FIDO2, que ata la credencial al origen.

- **Puertos incoherentes.** `auth-service` escucha en `8000` según los manifiestos, pero
  `ingestion-service` lo llama en `:8001` y `agent-runtime` en `:9000`. Igual con
  `audit-service` (`8001` / `:8002` / `:9004`). Esas llamadas no resuelven. Lo elimina el
  Bloque 7 al pasar a módulos en proceso.
- **Scripts que el Makefile invoca y no existen:** `scripts/vault-unseal.sh`,
  `scripts/backup-nas.sh`, `scripts/test-security.sh`. Hoy `make vault-unseal`,
  `make backup` y `make test-security` fallan.
- **`k8s/zona1/infra/qdrant.yml` contiene Neo4j** además de Qdrant. Hay que partirlo
  cuando Qdrant salga (Bloque 6).
- **Neo4j intentaría descargar sus plugins desde Zona 1.** `NEO4J_PLUGINS` los baja de
  internet al arrancar, y en air-gap eso no funciona: hay que hornearlos en la imagen o
  montarlos. Bloqueante de despliegue real, se resuelve en el Bloque 7
  ([ADR 0003](docs/adr/0003-neo4j-community.md)).
- **Variables de memoria de Neo4j con nomenclatura 4.x** (`dbms.memory.heap.*`), que la
  versión 5 solo acepta por capa de compatibilidad. Bloque 7.
- **Nadie sirve el frontend en Zona 3 todavía.** El nginx del gateway devuelve 404 en
  `location /`. Lo natural es que sirva ahí el bundle de `lab-forense-frontend`, en el
  mismo origen que proxea la API — así no hace falta CORS. Bloque 7.
- **`tls-gen.sh` no crea los secretos de Kubernetes.** Genera la PKI en disco, pero los
  `Secret` con `secretName: <servicio>-tls` se crean aparte, y **deben incluir `ca.crt`**
  ademas del par del servicio: sin el, `TLS_CA_BUNDLE=/tls/ca.crt` apunta a un fichero
  ausente y el servicio falla al primer HTTPS — que es el comportamiento correcto, pero
  hay que aportarle el fichero.
- **Duplicación pendiente, detectada en el Bloque 4 y no tocada todavía:**
  - `_verify_token` — cuatro implementaciones de la misma verificación de token
    (`case-portal`, `ingestion-service`, y en línea dentro de `agent-runtime/main.py` y
    `knowledge-service/main.py`).
  - `_audit` / `_log_audit` — tres copias del envoltorio de auditoría
    (`case-portal`, `ingestion-service`, `agent-runtime/runtime.py`).
  - Serialización de embeddings (`struct.pack`) y similitud coseno — duplicadas entre
    `vectorizer/chunker.py` y `vectorizer/docling_pipeline.py`.

  Las dos primeras **desaparecen solas en el Bloque 7**: al pasar a módulos en proceso,
  verificar un token y escribir en la bitácora dejan de ser llamadas HTTP. Adelantarlas
  ahora sería unificar cuatro clientes HTTP que están a punto de no existir.
- **`postgres.yml` sigue en el árbol pero fuera del `kustomization`.** No se borra hasta
  que la migración se haya ejecutado y verificado en el entorno real: borrarlo antes
  dejaría sin camino de vuelta si la verificación descuadra.
- **`k8s/` conserva los manifiestos por servicio** fuera del `kustomization`, igual que
  `postgres.yml`. Se retiran cuando `lab-core` haya arrancado con los dieciocho módulos
  en un entorno real.
- **`shared/crypto/encryption.py` nunca se pudo importar** hasta el Bloque 8: llevaba
  `from typing import tuple as Tuple`, que no existe. La duplicación de hashing entre
  `ingestion-service` y `audit-service` catalogada en el Bloque 4 existe por eso.
  Corregido; queda unificar los dos consumidores.
- **Varios servicios registran métricas de Prometheus a nivel de módulo**, lo que los
  hace no reimportables (`Duplicated timeseries`). No rompe producción —se importan una
  vez— pero obliga a cachear módulos en la suite. Registro perezoso pendiente.

## Decisiones de arquitectura

Están en [`docs/adr/`](docs/adr/). Si vas a cambiar algo estructural, léelas primero:
casi todas registran una alternativa que se descartó por una razón que no es obvia
desde el código.

## Documentos de diseño

- [`docs/diseno/sdd.md`](docs/diseno/sdd.md) — **qué es el sistema**: zonas, desplegables,
  los dos espacios de datos, invariantes verificables y estado real frente al objetivo.
- [`docs/diseno/tdd.md`](docs/diseno/tdd.md) — **cómo se ejecuta**: ATLAS, runtime de
  agentes, los tres loops y el diseño del ejecutor de planes que todavía falta.

Los ADR mandan sobre ambos: si un documento de diseño contradice un ADR aceptado, el
documento está desactualizado.
