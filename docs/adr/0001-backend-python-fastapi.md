# ADR 0001 — Backend en Python con FastAPI

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** los cuatro desplegables

## Contexto

El laboratorio tiene que hacer tres cosas a la vez: exponer una API al portal del perito,
ejecutar un pipeline de análisis pesado (parseo documental, embeddings, inferencia con
LLM local), y correr en air-gap sobre GPU propia.

Eso condiciona el lenguaje más de lo habitual. El grueso del ecosistema que necesitamos
—`sentence-transformers`, `torch`, `docling`, `pdfplumber`, clientes de Ollama/vLLM, el
driver de Neo4j— es Python de primera clase y, en varios casos, **solo** Python. Y el
código existente (~4.700 líneas de servicios más ~5.250 del recolector) ya lo es.

## Decisión

Backend en **Python con FastAPI y Pydantic v2**, servido por Uvicorn.

Pydantic v2 no es un accesorio: los contratos de datos del sistema son parte de la
cadena de custodia. Un modelo tipado que rechaza una entrada malformada en la frontera
es una barrera probatoria, no una comodidad de desarrollo.

## Alternativas descartadas

**Go o Rust para el pipeline, Python solo para el ML.** Mejor rendimiento y binarios más
fáciles de auditar en air-gap. Descartado porque partiría el sistema en dos lenguajes
con dos cadenas de build, dos superficies de dependencias que mirrorear en devpi y dos
formas de escribir la trazabilidad de custodia. En un sistema donde cada artefacto tiene
que poder explicarse ante un juez, la homogeneidad vale más que los milisegundos.

**Node/TypeScript en todo el stack**, compartiendo tipos con el frontend. Descartado por
el ecosistema de ML: habría que salir a Python por subproceso para embeddings e
inferencia, que es exactamente la frontera que queríamos evitar. El contrato con el
frontend se resuelve mejor generando el cliente desde el OpenAPI
([ADR 0005](0005-separacion-front-back.md)).

## Consecuencias

- Un solo lenguaje, un solo lockfile, un solo mirror interno que mantener.
- El OpenAPI sale gratis de FastAPI + Pydantic, y con él el contrato del frontend.
- **Perdemos** el rendimiento bruto de un lenguaje compilado en el pipeline. Se mitiga
  moviendo el trabajo CPU-bound a workers ARQ fuera del proceso de la API
  ([ADR 0007](0007-arq-redis.md)).
- **Perdemos** la comodidad del binario único: el despliegue arrastra un intérprete y un
  árbol de dependencias. Por eso el lockfile con hashes es obligatorio
  ([ADR 0008](0008-uv-lockfile.md)).
- El GIL obliga a ser explícitos sobre qué es I/O-bound (API, async) y qué es CPU-bound
  (workers, procesos). Esa frontera hay que respetarla al escribir cada módulo.
