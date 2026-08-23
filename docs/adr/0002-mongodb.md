# ADR 0002 — MongoDB como base de datos única

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** `lab-core`, `gpu-worker`, `recoleccion`

## Contexto

El estado actual del repositorio tiene **tres almacenes** para datos que en el fondo son
el mismo objeto: PostgreSQL para metadatos, Qdrant para vectores, y SQLite dentro del
recolector de Zona 0.

Esa dispersión tiene un coste que en este sistema es serio. Un chunk vive en Qdrant, su
documento de origen en PostgreSQL y su procedencia en SQLite; para responder *"¿de dónde
salió este hallazgo?"* —que es literalmente la pregunta que hará un juez— hay que cruzar
tres sistemas con tres modelos de consistencia distintos. Y cada uno es un componente más
que mirrorear, versionar y desellar en air-gap.

Desde que MongoDB tiene `$vectorSearch` nativo, la razón que justificaba un store
vectorial aparte desapareció.

## Decisión

**MongoDB como base de datos única** para metadatos, documentos y vectores. Sustituye a
PostgreSQL, a Qdrant y al SQLite del recolector.

Reglas que van con la decisión:

- **Los blobs de evidencia no van en Mongo.** Van a MinIO con esquema WORM. Mongo guarda
  metadatos y hash. **Nunca GridFS**: hablamos de hasta 200 TB por caso, y GridFS
  convertiría la base de datos en un sistema de ficheros mediocre.
- **Todo documento del espacio de evidencia lleva `expediente_id`**, y toda función de
  acceso a datos lo recibe como parámetro obligatorio.
- El corpus público de Zona 0 **no** lleva `expediente_id`: es case-agnostic por
  naturaleza. El vínculo se crea en la ingesta de Zona 1. Los dos espacios de datos están
  descritos en el README.
- **Modelo y dimensión de embedding son configurables por entorno.** Los vectores
  actuales son de 384 dimensiones (MiniLM). Cambiar de modelo obliga a **re-vectorizar**:
  los vectores no se convierten, y un índice con vectores de dos modelos distintos
  devuelve resultados sin sentido.

El detalle del modelo está en [`docs/modelo-datos.md`](../modelo-datos.md).

## Alternativas descartadas

**PostgreSQL + pgvector.** Habría unificado metadatos y vectores en un motor
transaccional serio, con `JSONB` para lo semiestructurado. Es una opción defendible. Se
descarta porque el corpus es fuertemente heterogéneo —siete fuentes públicas con esquemas
distintos que además cambian sin avisar— y modelarlo relacionalmente obliga a migraciones
constantes o a un `JSONB` que renuncia a las garantías por las que se elegiría Postgres.

**Mantener Qdrant.** Es mejor store vectorial que Mongo, sin discusión. Pero es un
componente más en air-gap y reintroduce la fractura entre el vector y su procedencia.
El diferencial de calidad no compensa a nuestra escala.

**Elasticsearch/OpenSearch.** Búsqueda léxica y vectorial en un solo motor. Descartado
por peso operativo (JVM, tuning de shards) para un beneficio que el índice léxico stdlib
del G-Brain ya cubre en su nivel de degradación.

## Consecuencias

- Un solo almacén: una procedencia, un backup, un componente que desellar.
- La pregunta *"¿de dónde salió esto?"* se responde con un `find` en una colección.
- **Perdemos** las garantías transaccionales que daba PostgreSQL sobre metadatos. Mongo
  tiene transacciones multi-documento, pero exigen replica set y no son gratis: hay que
  usarlas donde importan (custodia, firma del perito) y no por defecto.
- **Perdemos** calidad de búsqueda vectorial frente a Qdrant (filtrado previo, índices
  cuantizados). Aceptable a nuestro volumen; queda anotado como umbral a revisar.
- **Perdemos** el audit log nativo del motor: en MongoDB es exclusivo de Enterprise.
  Percona Server for MongoDB lo trae bajo licencia abierta — se evalúa en el Bloque 6.
- Aparece trabajo de migración: SQLite → Mongo, con script idempotente y verificación de
  conteos e integridad.
