# ADR 0010 — Qdrant se conserva para vectores; MongoDB para todo lo demás

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Modifica parcialmente:** [ADR 0002](0002-mongodb.md)
- **Afecta a:** `lab-core`, `gpu-worker`, `knowledge-service`, `k8s/zona1`

## Contexto

El [ADR 0002](0002-mongodb.md) decidió MongoDB como base única y retiró Qdrant con este
argumento:

> Desde que MongoDB tiene `$vectorSearch` nativo, la razón que justificaba un store
> vectorial aparte desapareció.

**Ese argumento no se sostiene en este despliegue.** `$vectorSearch` es *Atlas Vector
Search*: lo sirve un proceso aparte (`mongot`) que se despliega con Atlas —la nube de
MongoDB— o con Enterprise Advanced. **MongoDB Community Server autoalojado no lo incluye.**

Zona 1 es air-gap total: no hay Atlas, y no va a haberlo.

Es el mismo error que corregimos en el [ADR 0003](0003-neo4j-community.md) con Neo4j: dar
por disponible en una edición abierta una capacidad que pertenece a la comercial. Que haya
aparecido dos veces indica que conviene verificar la edición antes de apoyar una decisión
en una función concreta.

Se detectó al escribir [`docs/modelo-datos.md`](../modelo-datos.md), antes de implementar
nada. MongoDB todavía no estaba declarado en ningún manifiesto, así que no hubo que
deshacer trabajo.

## Decisión

**MongoDB** para documentos, metadatos, entidades, custodia y auditoría.
**Qdrant** exclusivamente para los vectores.

- Los vectores **no** se guardan en Mongo. Mongo guarda el chunk —texto, procedencia,
  hash, modelo y dimensión— y Qdrant guarda el vector con el `_id` de Mongo como carga
  útil.
- Qdrant **no** guarda texto ni metadatos del caso. Es un índice de similitud, no una
  segunda base de datos: duplicar ahí los metadatos crearía dos fuentes de verdad sobre la
  procedencia de un hallazgo, que es justo lo que el ADR 0002 quería evitar.
- El aislamiento por expediente **también aplica a Qdrant**: cada punto lleva
  `expediente_id` en su carga útil y toda búsqueda del espacio de evidencia se emite con
  ese filtro.

Lo que sí se mantiene del ADR 0002: **PostgreSQL desaparece** y **SQLite desaparece**. La
consolidación de tres almacenes en uno se queda en dos, y el que sobra tiene una razón que
Mongo no cubre.

## Alternativas descartadas

**MongoDB Enterprise Advanced.** Da `$vectorSearch` autoalojado y mantendría el almacén
único. Descartada por lo mismo que Neo4j Enterprise: licencia comercial en un sistema cuyo
producto debe ser defendible y auditable durante años. Si se compra, este ADR se revisa.

**Imagen `mongodb/mongodb-atlas-local`.** Empaqueta `mongod` y `mongot` juntos. Está
pensada para desarrollo y pruebas locales, no para producción, y su licencia hay que
verificarla antes de siquiera considerarla. No se apoya un laboratorio pericial en una
imagen que su propio fabricante no destina a producción.

**Sustituir Qdrant por Milvus o Weaviate.** Ambos son abiertos y capaces. Descartados
porque Qdrant ya está desplegado, ya tiene TLS y secretos configurados en `k8s/zona1`, y
cambiar de motor no compra nada frente a mantener el que funciona. Un componente nuevo en
air-gap es coste operativo permanente.

**Similitud por fuerza bruta en la aplicación.** Es lo que hace hoy `buscar_similares()`:
lee todos los chunks y calcula coseno en Python. Descartada por escala — ver abajo.

## Consecuencias

- **Dos almacenes en lugar de uno**, no tres. Se conserva la mayor parte de la
  consolidación del ADR 0002.
- **Vuelve la fractura entre el vector y su procedencia** que el ADR 0002 señalaba como
  coste de Qdrant. Se acota con una regla: la procedencia vive **solo** en Mongo, y Qdrant
  devuelve identificadores que hay que resolver contra Mongo. Un hallazgo nunca se cita
  desde lo que devuelve Qdrant.
- **Un componente más que desellar, respaldar y certificar** en air-gap. Ya estaba
  desplegado, así que el coste es el que había, no uno nuevo.
- **El aislamiento por expediente hay que probarlo en dos motores**, no en uno. La suite
  del Bloque 8 cubre Mongo y Qdrant por separado.
- **Se gana lo que Mongo no daba:** filtrado previo a la búsqueda vectorial y cuantización.
  A nuestra escala no es un lujo — el corpus declara ~14M registros, que a 2-5 fragmentos
  por registro son 30-70M vectores de 384 dimensiones: unos **75 GB solo de vectores**. Es
  precisamente el régimen donde un store especializado deja de ser opcional.
- **La tarea del plan que decía "sustituye Qdrant en k8s/ y en knowledge-service" queda
  invertida.** Qdrant se queda; lo que sale de `k8s/zona1` es PostgreSQL. Y
  `k8s/zona1/infra/qdrant.yml`, que contiene Qdrant y Neo4j juntos, se parte en dos
  ficheros con nombre honesto.
