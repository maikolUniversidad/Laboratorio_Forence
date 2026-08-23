# Modelo de datos — MongoDB

> **Estado: propuesta.** No hay nada implementado todavía. Este documento se revisa antes
> de escribir la capa de datos (Bloque 6).

Contiene el mapeo desde el SQLite actual del recolector, el diseño de la colección
canónica de entidades, cómo se hace estructuralmente imposible consultar sin expediente, y
los índices.

Empieza por una decisión bloqueante, porque condiciona todo lo demás.

---

## ⛔ Decisión bloqueante: `$vectorSearch` no existe en MongoDB Community

El [ADR 0002](adr/0002-mongodb.md) justifica sustituir Qdrant por MongoDB con este
argumento: *"desde que MongoDB tiene `$vectorSearch` nativo, la razón que justificaba un
store vectorial aparte desapareció"*.

**Ese argumento no se sostiene en nuestro despliegue.** `$vectorSearch` es Atlas Vector
Search: lo sirve un proceso aparte (`mongot`) que viene con Atlas —la nube de MongoDB— o
con Enterprise Advanced. **MongoDB Community Server autoalojado no lo trae.**

Y Zona 1 es air-gap: no hay Atlas. Es exactamente el mismo error que ya corregimos con
Neo4j — dar por disponible en una edición abierta una función que es de la comercial.

Nada está roto todavía porque MongoDB aún no está declarado en ningún manifiesto. Pero hay
que decidir antes de implementar. Cuatro salidas:

| Opción | Qué implica | Valoración |
|---|---|---|
| **A. Mantener Qdrant solo para vectores** | Mongo para todo lo demás. Vuelve un componente que el ADR 0002 quitaba | **Mi recomendación.** Ya está desplegado, es Apache 2.0, y es mejor store vectorial que Mongo. Se revierte parcialmente el ADR 0002 con un ADR nuevo |
| B. MongoDB Enterprise Advanced | `$vectorSearch` autoalojado, con licencia comercial | Mismo problema de licencia que Neo4j Enterprise. Coherente solo si se compra |
| C. Imagen `mongodb/mongodb-atlas-local` | Empaqueta `mongod` + `mongot` | Está pensada para desarrollo y pruebas, no para producción. Hay que verificar su licencia antes de considerarla |
| D. Otro store abierto (Milvus, Weaviate) | Sustituye a Qdrant por otro | Componente nuevo sin ganancia sobre lo que ya funciona |

**El resto de este documento asume la opción A**: MongoDB como base documental única para
metadatos, documentos, entidades y custodia; Qdrant para los vectores. Si eliges otra, la
sección de vectores cambia y el resto no.

Un dato que refuerza la elección: el corpus declara ~14M registros. A 2-5 fragmentos por
registro son 30-70M vectores de 384 dimensiones — unos **75 GB solo de vectores**. A esa
escala el filtrado previo y la cuantización de Qdrant no son un lujo.

---

## Los dos espacios de datos

Es la distinción que gobierna el modelo entero y la que más se presta a error.

| | **Corpus público** | **Evidencia y derivados** |
|---|---|---|
| Origen | Zona 0 (raspado) | Cellebrite → Zona 2 → Zona 1 |
| Naturaleza | Base de conocimiento | Prueba |
| `expediente_id` | **No lleva** | **Obligatorio** |
| Volumen | ~14M registros | Por caso |
| Custodia | Manifiesto SHA-256 de frontera 0→2 | Cadena completa desde Cellebrite |
| Mutabilidad | Se re-raspa y actualiza | WORM, inmutable |

**El corpus público no lleva `expediente_id` porque es *case-agnostic*.** SECOP se raspa
una vez y sirve a N expedientes; duplicarlo por caso sería absurdo y además haría inviable
el cruce.

**El vínculo se crea en la ingesta de Zona 1**, en una colección propia
(`vinculos_corpus`), no marcando el corpus. Eso permite que dos expedientes citen el mismo
contrato de SECOP sin que ninguno pueda ver que el otro lo hizo.

---

## Principios

1. **Todo documento del espacio de evidencia lleva `expediente_id` como primer campo.**
2. **Toda función de acceso lo recibe como parámetro obligatorio y posicional.** No por
   defecto, no opcional, no deducible del contexto.
3. **Los blobs no van en Mongo.** MinIO con esquema WORM. Mongo guarda metadatos y hash.
   **Nunca GridFS**: hablamos de hasta 200 TB por caso.
4. **Se embebe lo que se lee siempre junto y no crece sin cota.** Se referencia lo demás.
5. **Lo inmutable se declara inmutable** y se protege con validador de esquema en el motor,
   no solo en Python.

---

## Mapeo desde SQLite

Las siete tablas actuales del recolector. La decisión de embeber o referenciar sale de los
accesos que hace hoy `services/recoleccion/app/api/database.py`, no de intuición.

### `fuentes` → colección `fuentes`

Siete filas. Catálogo estable.

```js
{ _id: "secop", nombre: "SECOP I/II", url_base: "...", activa: true,
  tipo_acceso: "socrata_api", requiere_navegador: false,
  ultima_extraccion: ISODate, creado_en: ISODate }
```

`_id` pasa a ser el slug (`"secop"`) en vez de un autoincremental: es estable, legible en
un log y no obliga a resolver un join para saber de qué fuente vino un registro.

### `datasets` → colección `datasets`

~2.000 documentos. `columnas` y `clasificacion` eran JSON en `TEXT`; pasan a arrays
nativos, que es lo que Mongo hace bien.

```js
{ _id: ObjectId, fuente: "datos_gov", id_externo: "abcd-1234",
  titulo, descripcion, entidad, url_dataset,
  columnas: ["nit", "valor_contrato"],       // antes TEXT con JSON dentro
  clasificacion: ["contratacion"],
  fecha_actualizacion: ISODate, fecha_extraccion: ISODate,
  hash_registro: "sha256...",                // único
  vectorizado: false }
```

### `registros_detalle` → colección `registros`

**La colección grande: ~14M documentos.** Es el corpus real.

```js
{ _id: ObjectId, fuente: "secop", dataset_id: ObjectId,
  datos: { /* documento nativo, antes TEXT con JSON */ },
  hash_registro: "sha256...",
  fecha_extraccion: ISODate,
  vectorizado: false,
  entidades_ref: [ObjectId, ObjectId]   // → entidades. NUEVO, es la pieza del cruce
}
```

**Qué cambia y por qué:**

- `datos` deja de ser una cadena JSON y pasa a subdocumento. Hoy hay que deserializar en
  Python para consultar cualquier campo; en Mongo se indexa y se filtra directamente.
- **`chunk_ids` desaparece.** Era un array JSON dentro del registro que crecía cada vez que
  se vectorizaba: escritura sobre un documento de 14M para añadir un puntero. La relación
  se invierte — el chunk apunta al registro, no al revés.
- **`entidades_ref` es nuevo.** Se resuelve en la ingesta, una sola vez, y es lo que hace
  posible el cruce sin recorrer 14M documentos por consulta.

**Deduplicación.** Hoy `registro_existe()` hace `SELECT ... FROM datasets UNION SELECT ...
FROM registros_detalle` sobre el hash: el espacio de hashes es **global entre las dos
tablas**. Se conserva con índice único `hash_registro` en cada colección más una comprobación
en las dos. La alternativa —una colección `hashes` compartida— añade una escritura por
registro sobre 14M y no compra nada.

### `archivos_adjuntos` → colección `adjuntos`

**No se embebe en `registros`**, aunque la tentación es fuerte: un registro puede tener
decenas de adjuntos y su número no tiene cota. Embeberlos haría crecer documentos ya
grandes y forzaría reescrituras.

```js
{ _id: ObjectId, registro_id: ObjectId, dataset_id: ObjectId,
  nombre_archivo, url_origen, tipo_mime, tamano_bytes,
  sha256: "...",                     // antes `hash_contenido`
  almacen: { tipo: "minio", bucket: "corpus-zona0", clave: "..." },
  fecha_descarga: ISODate, vectorizado: false }
```

`ruta_local` se sustituye por `almacen`: la ruta de un disco concreto no sobrevive al
traslado 0→2, y el objeto sí.

### `logs_extraccion` → colección `ejecuciones`

Serie temporal, solo se lee `ORDER BY creado_en DESC LIMIT n`. Candidata a **colección de
series temporales** de Mongo, que comprime mejor.

Se le añade `condiciones_tls`, coherente con el manifiesto de exportación: bajo qué
condiciones de confianza corrió cada extracción.

### `programaciones` → **se elimina**

APScheduler desaparece en el Bloque 7, sustituido por ARQ ([ADR 0007](adr/0007-arq-redis.md)).
La programación pasa a ser configuración del worker, no filas en la base. Se migra el
histórico y se retira la tabla.

### `chunks_vectores` → colección `chunks` + Qdrant

**Se parte en dos**, y esta es la decisión de diseño más consecuente del mapeo.

Hoy el vector va en un `BLOB` con `struct.pack` dentro de la misma fila que el texto. Eso
obliga a leer los 14M+ de filas y calcular similitud coseno en Python — que es literalmente
lo que hace `buscar_similares()` hoy. No escala.

```js
// Mongo: el texto, su procedencia y su hash
{ _id: ObjectId, origen: { tipo: "registro", id: ObjectId },
  texto: "...", sha256: "...",
  modelo_embedding: "paraphrase-multilingual-MiniLM-L12-v2",
  dimension: 384,
  estrategia: "ventana",              // ventana | parrafos | docling
  posicion: 3,
  creado_en: ISODate }

// Qdrant: solo el vector, con el _id de Mongo como payload
```

**`modelo_embedding` y `dimension` van en cada chunk, no en configuración global.** Si se
cambia de modelo hay que **re-vectorizar**: los vectores no se convierten, y un índice que
mezcle vectores de dos modelos devuelve resultados sin sentido. Guardarlo por chunk permite
detectar la mezcla en vez de sufrirla, y migrar por lotes sin parar el sistema. Ambos son
configurables por entorno.

`origen: {tipo, id}` conserva el polimorfismo actual (`dataset` | `registro` | `archivo`).

---

## La colección `entidades` — la pieza del cruce

Sin ella el sistema no correlaciona nada. Es una **colección canónica** con NIT o cédula
como llave natural, a la que apuntan tanto los registros de SECOP como las entidades
extraídas de volcados forenses.

```js
{ _id: ObjectId,
  tipo: "juridica",                    // juridica | natural
  documento: { tipo: "NIT", numero: "900123456" },   // llave natural, normalizada
  nombre_canonico: "CONSTRUCTORA XYZ S.A.S.",
  alias: ["CONSTRUCTORA XYZ", "XYZ SAS"],
  // ── Presencia en el corpus público (sin expediente) ──
  presencia_corpus: { fuentes: ["secop", "cuipo"], primer_visto: ISODate,
                      ultimo_visto: ISODate, n_registros: 431 },
  // ── Apariciones en expedientes: NUNCA se leen sin autorización ──
  expedientes: [ { expediente_id: UUID, primera_aparicion: ISODate,
                   origen: "ufdr" } ],
  creado_en: ISODate, actualizado_en: ISODate }
```

### La normalización de la llave es donde se gana o se pierde el cruce

Un NIT aparece como `900.123.456-7`, `900123456`, `9001234567` y `900123456-7`. Si no se
normaliza, la misma empresa son cuatro entidades y **no se cruza nada**.

- **Se guarda normalizado** (solo dígitos, sin dígito de verificación) en
  `documento.numero`, y se conserva la forma original en el registro de origen.
- **El dígito de verificación se calcula y se comprueba**, no se almacena como parte de la
  llave: un NIT con dígito incorrecto es un dato sucio que hay que marcar, no una entidad
  distinta.
- Índice **único** sobre `{tipo, documento.tipo, documento.numero}`.

### Fusión de entidades: es un acto humano

Dos entidades sin documento —solo nombre— pueden ser la misma. **La fusión automática por
similitud de nombre no se hace.** Fusionar "CONSTRUCTORA XYZ" con "CONSTRUCTORA XYZ SAS"
por heurística y presentarlo como hallazgo es exactamente el tipo de conclusión que no
puede emitirse sin validación humana.

El sistema **propone** candidatos de fusión; el perito decide, y la decisión queda en el
log append-only con quién y cuándo.

### Cómo apuntan los dos mundos

```
registros.entidades_ref  ──┐
                           ├──►  entidades._id
entidades_forenses.ref ────┘
```

`entidades_forenses` es la colección del lado de la evidencia: lo que se extrae de un UFDR
—contactos, números, empresas mencionadas— **con `expediente_id` obligatorio**. Apunta a la
entidad canónica pero no vive en ella.

Esa separación es lo que permite decir *"este NIT del expediente A también aparece en
SECOP"* sin que el corpus público quede contaminado con datos de un caso.

---

## Aislamiento por expediente

### Cómo se hace imposible escribir una consulta sin expediente

No basta con "acordarse de filtrar". Tres barreras:

**1. Firma obligatoria.** Ninguna función de acceso al espacio de evidencia acepta llamada
sin expediente, y no es un argumento con valor por defecto:

```python
async def buscar_alertas(expediente: ExpedienteId, *, severidad: str | None = None): ...
```

`ExpedienteId` es un tipo propio, no un `str`. Pasar una cadena suelta no compila el
tipado, y un `case_id` que venga del cuerpo de una petición tiene que convertirse
explícitamente — que es el punto donde se valida que el perito tiene acceso a él.

**2. El repositorio inyecta el filtro.** Las consultas no se escriben a mano en los
módulos: se construyen en una capa que antepone `{expediente_id: ...}` a todo filtro. Un
módulo no tiene forma de emitir un `find` crudo.

**3. Validador de esquema en el motor.** Las colecciones de evidencia declaran
`expediente_id` como requerido en el `$jsonSchema` de Mongo. Un documento sin él **no se
inserta**, aunque el error esté en la aplicación.

La barrera 3 es independiente de las otras dos a propósito: un fallo de programación no
puede saltarse el motor. Es el mismo criterio que el [ADR 0003](adr/0003-neo4j-community.md)
aplica al grafo.

### La excepción autorizada: `multi_case`

Aquí hay que ser explícito, porque el sistema **sí necesita cruzar expedientes** — es una
capacidad pedida, y el código actual ya la ejerce:

```cypher
MATCH (e:Entity)-[r]-(other:Entity)
WHERE e.id IN $entity_ids AND other.case_id <> $case_id
```

Un aislamiento que lo impidiera del todo rompería `multi_case`. Así que el cruce es una
**ruta distinta, con nombre propio y condiciones**:

- Sólo la ejerce el módulo `multi_case`, por una función que se llama distinto y que
  ningún otro módulo importa.
- Requiere **lista explícita de expedientes** y un perito con potestad para ello.
- **Devuelve el puntero, no el contenido.** El resultado es *"el NIT 900123456 también
  aparece en el expediente X"*, nunca los datos del expediente X. Para ver ese contenido
  hay que abrir el expediente X con su propia autorización.
- Queda **auditado como cruce**, con qué entidad, qué expedientes y qué perito.

Esa distinción entre *puntero* y *contenido* es lo que hace defendible el cruce: revela una
coincidencia sin volcar prueba de un caso en otro.

---

## Evidencia: la cadena empieza en Cellebrite

La evidencia **no la produce este sistema**. Llega con su propia custodia — extracción
Cellebrite, UFDR, acta en papel — y el laboratorio la recibe.

`shared/models/evidence.py` ya modela esto bien y se conserva: `EvidenceItem` (frozen),
`CustodyEvent` con `previous_hash`/`event_hash` encadenados, `Case`.

```js
// evidencia — refleja EvidenceItem, inmutable
{ _id: UUID, expediente_id: UUID,
  filename, formato: "ufdr", size_bytes,
  sha256, sha3_256,
  origen: "Cellebrite UFDR — iPhone 13 / IMEI ...",
  herramienta_extraccion: "Cellebrite UFED 7.75.0",
  fecha_extraccion: ISODate,
  acta_custodia: "ACTA-2026-0042",          // el papel manda
  almacen: { bucket: "evidencia", clave: "...", key_id_vault: "..." },
  ingresado_en: ISODate, ingresado_por: "op-01" }

// custodia — append-only, encadenada por hash
{ _id: UUID, expediente_id: UUID, evidencia_id: UUID,
  accion: "ANALYZED", actor_id, actor_rol, timestamp,
  hash_anterior: "...", hash_evento: "..." }
```

`custodia` se protege con validador de esquema **y sin permisos de `update` ni `delete`**
para el usuario de aplicación. Append-only tiene que ser una propiedad del motor, no una
convención.

---

## Dispositivos y auditoría ([ADR 0009](adr/0009-modelo-de-acceso-zona3.md))

```js
// dispositivos
{ _id: ObjectId, usuario_id, dispositivo_id: "huella-cert",
  alias: "portatil laboratorio 03",
  alta_en, alta_por, ultimo_visto, ultima_ip,
  estado: "activo",                     // activo | revocado
  baja_en, baja_por, motivo }

// auditoria — append-only, encadenada
{ _id: ObjectId, expediente_id: UUID | null,
  evento: "PERITO_VIEW_ALERTS",
  actor_id, actor_rol, dispositivo_id,       // el dispositivo, siempre
  recurso: { tipo: "alerta", id: "..." },    // la REFERENCIA, nunca el contenido
  resultado: "concedido",                    // concedido | denegado
  timestamp, hash_anterior, hash_evento }
```

Se auditan **las lecturas igual que las escrituras**, y **los accesos denegados con el
mismo detalle que los concedidos**: diez intentos rechazados contra expedientes ajenos son
la señal, y solo existe si se registra.

Se guarda la **referencia y nunca el contenido**. Volcar la alerta al log duplicaría prueba
en un almacén distinto, con otro control de acceso y otra retención.

---

## Índices

| Colección | Índice | Por qué |
|---|---|---|
| `registros` | `{hash_registro: 1}` **único** | Deduplicación en ingesta |
| `registros` | `{vectorizado: 1, _id: 1}` **parcial** `vectorizado:false` | Cola de pendientes. Parcial porque el 99% estará en `true` |
| `registros` | `{entidades_ref: 1}` | Cruce por entidad |
| `registros` | `{fuente: 1, fecha_extraccion: -1}` | Listados por fuente |
| `datasets` | `{hash_registro: 1}` **único** | Deduplicación |
| `entidades` | `{tipo:1, documento.tipo:1, documento.numero:1}` **único** | Llave natural canónica |
| `entidades` | `{alias: 1}` | Búsqueda por nombre alterno |
| `chunks` | `{origen.tipo:1, origen.id:1}` | Recuperar los chunks de un registro |
| `chunks` | `{modelo_embedding: 1}` | Migración por lotes al cambiar de modelo |
| evidencia/alertas/… | `{expediente_id: 1, ...}` **prefijo obligatorio** | Todo índice del espacio de evidencia empieza por expediente |
| `custodia` | `{expediente_id:1, evidencia_id:1, timestamp:1}` | Reconstruir la cadena |
| `auditoria` | `{expediente_id:1, timestamp:-1}`, `{actor_id:1, timestamp:-1}` | "¿Quién miró qué?" |

**Todo índice del espacio de evidencia empieza por `expediente_id`.** No es solo
rendimiento: hace que una consulta sin expediente sea también una consulta sin índice —
lenta y visible en los planes de ejecución, en vez de silenciosamente correcta.

---

## Problemas conocidos

**`estadisticas()` hace `COUNT(*)` sobre cada tabla.** En Mongo `countDocuments` sobre 14M
documentos recorre la colección. El panel de recolección lo llama en cada carga. Se
sustituye por `estimatedDocumentCount` —que lee metadatos— o por contadores mantenidos en
la escritura. No es cosmético: hoy ese panel se volvería inusable al crecer el corpus.

**El `_id` autoincremental desaparece.** Los scripts que pasan enteros como identificadores
hay que revisarlos en la migración; `origen_id` en `chunks_vectores` es un entero hoy.

**Transacciones.** Mongo las soporta pero exigen replica set y no son gratis. Se usan donde
importan —firma del perito, escritura de custodia— y no por defecto.

---

## Lo que necesito que decidas

1. **La opción de vectores** (A/B/C/D de arriba). Bloquea el Bloque 6.
2. **Tope de dispositivos activos por usuario.** Propuse 2 en el ADR 0009.
3. **Retención de auditoría.** Al auditar lecturas el volumen crece bastante; ¿cuánto
   tiempo se conserva en línea antes de archivar a WORM?
4. **Si el histórico de `programaciones` se migra o se descarta.** Son pocas filas, pero es
   un dato de operación pasada.
