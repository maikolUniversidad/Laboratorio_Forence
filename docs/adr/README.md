# Decisiones de arquitectura (ADR)

Cada ADR registra **una** decisión estructural: el contexto que obligó a decidir, lo que
se decidió, **qué alternativas se descartaron y por qué**, y qué se pierde con ello.

Esa tercera sección es la razón de que estos documentos existan. El código muestra lo que
se hizo; no muestra lo que se rechazó, y en este sistema casi todas las opciones
técnicamente más cómodas están descartadas por una restricción del dominio —licencia
defendible, air-gap, aislamiento por expediente, reproducibilidad— que no se deduce
leyendo el fuente.

## Índice

| ADR | Decisión | Estado |
|---|---|---|
| [0001](0001-backend-python-fastapi.md) | Backend en Python con FastAPI | Aceptado |
| [0002](0002-mongodb.md) | MongoDB como base de datos única | Aceptado |
| [0003](0003-neo4j-community.md) | Neo4j Community + aislamiento en aplicación | Aceptado |
| [0004](0004-granularidad-despliegue.md) | Cuatro desplegables, dieciocho módulos | Aceptado |
| [0005](0005-separacion-front-back.md) | Frontend aparte, OpenAPI como contrato | Aceptado |
| [0006](0006-pymongo-async.md) | PyMongo async, no Motor | Aceptado |
| [0007](0007-arq-redis.md) | ARQ sobre Redis para el trabajo largo | Aceptado |
| [0008](0008-uv-lockfile.md) | `uv` con lockfile | Aceptado |
| [0009](0009-modelo-de-acceso-zona3.md) | Modelo de acceso a Zona 3: dispositivo, persona y consulta | Aceptado |
| [0010](0010-qdrant-para-vectores.md) | Qdrant para vectores; modifica el ADR 0002 | Aceptado |

## Cómo escribir uno

Copia [`0000-plantilla.md`](0000-plantilla.md) al siguiente número libre. Los números no
se reutilizan nunca, ni siquiera si el ADR se revierte.

**Un ADR no se edita cuando la decisión cambia.** Se escribe uno nuevo que lo sustituye,
y el antiguo pasa a estado *Sustituido por* con el enlace. El histórico de decisiones es
parte de la trazabilidad del sistema: dentro de dos años hay que poder explicar no solo
qué hace el laboratorio, sino en qué momento pasó a hacerlo así y qué se sabía entonces.
