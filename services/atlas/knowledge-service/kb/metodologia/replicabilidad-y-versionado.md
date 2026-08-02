---
title: Replicabilidad y versionado
namespace: metodologia
tags: [perseo, replicabilidad, versiones, informe]
---

# Replicabilidad y versionado

## Principio

Un tercero con el mismo equipo, la misma evidencia y las mismas versiones debe
poder reproducir el hallazgo. Si no es reproducible, no va al informe.

## Qué se declara en cada informe

| Campo | Ejemplo | De dónde sale |
|---|---|---|
| `model_version` | `llama3.1:70b-instruct-q5_K_M` | LLM local |
| `embedding_model` | `nomic-embed-text-v1` | knowledge-service |
| `kb_version` | `kb-patrones-v1.2` | knowledge-service |
| `pattern_version` | `SECOP-P01 v1.0` | patrón que disparó la alerta |
| `extraction_tool` | `Cellebrite UFED 7.75.0` | acta de extracción |
| `retrieval_mode` | `hybrid` / `keyword` / `fallback_grep` | respuesta del G-Brain |

El `retrieval_mode` importa: un hallazgo producido en modo degradado se obtuvo
con menos capacidad de búsqueda que uno en modo híbrido. Se declara, y si el
hallazgo es central se repite con el sistema completo antes de firmar.

## Congelamiento por caso

Al abrir un caso se fija el juego de versiones. Cambiarlo a mitad de análisis
invalida las comparaciones internas: dos alertas del mismo caso producidas con
`kb-patrones-v1.1` y `v1.2` no son comparables entre sí.

Si una versión debe subirse en medio del caso (p. ej. corrección de un patrón
con falso positivo sistemático), se reprocesa el caso completo con la versión
nueva. No se parchea a mano.

## Determinismo

- Temperatura del LLM en `0` para toda generación que alimente el informe.
- Semilla fija declarada en la configuración del caso.
- El retrieval híbrido es determinista dado el mismo índice: BM25 y RRF no
  tienen aleatoriedad, y el backend vectorial se consulta con `top_k` fijo.

Aun así, el modelo puede variar entre corridas. Por eso lo que se replica y se
verifica es **la observación sobre el dato**, no la redacción del modelo. Ver
[[validacion-perito]].

## Trazabilidad de la KB

La base de conocimiento vive en markdown versionado. Cada chunk citado en una
alerta trae su `sha256`: si alguien edita el patrón después de emitida la
alerta, el hash deja de coincidir y la discrepancia salta en la auditoría.
