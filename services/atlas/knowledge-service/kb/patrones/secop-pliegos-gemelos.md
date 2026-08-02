---
title: Pliegos gemelos
namespace: patrones
tags: [secop, contratacion, direccionamiento, patron-tesis]
pattern_id: SECOP-P01
pattern_version: 1.0
severity_base: HIGH
---

# Pliegos gemelos

## Qué detecta

Dos o más procesos de contratación cuyos pliegos de condiciones comparten
estructura, redacción y requisitos habilitantes con un grado de coincidencia
que no se explica por el uso de plantillas oficiales. Indicio de que el pliego
fue redactado por —o para— un proponente determinado y luego reutilizado.

## Señales observables

- Similitud textual ≥ 0.85 (coseno sobre embeddings del pliego completo)
  entre procesos de entidades distintas o de la misma entidad en vigencias
  distintas.
- Requisitos habilitantes con umbrales idénticos y no redondeados
  (experiencia de "37 meses", patrimonio de "1.240 SMMLV"): las plantillas
  oficiales usan cifras redondas; los umbrales tallados a la medida no.
- Errores tipográficos, saltos de numeración o referencias a una entidad ajena
  que se repiten literalmente entre documentos.
- Metadatos del PDF con el mismo `Author`, `Producer` o `CreationDate` a
  minutos de distancia — ver [[forense-exif-cruzado]].

## Umbrales de disparo

| Señal | Umbral alerta MEDIUM | Umbral alerta HIGH |
|---|---|---|
| Similitud textual del pliego | ≥ 0.75 | ≥ 0.85 |
| Requisitos habilitantes idénticos | ≥ 4 | ≥ 7 |
| Error tipográfico compartido | 1 | ≥ 2 |
| Autor del PDF coincidente | — | sí |

## Qué NO es este patrón

Las entidades territoriales reutilizan plantillas de Colombia Compra Eficiente:
una similitud alta en el articulado estándar es normal y **no** constituye
alerta. El patrón exige que la coincidencia caiga sobre requisitos habilitantes
y especificaciones técnicas, no sobre el clausulado general. El motor descuenta
los bloques que aparecen en más del 30 % de los procesos del acervo.

## Contra-hipótesis obligatorias

El agente debe descartar por escrito, antes de emitir la alerta:

1. Que ambos procesos deriven de la misma plantilla pública vigente.
2. Que la entidad haya contratado la estructuración con la misma consultora de
   forma legítima y declarada.
3. Que el objeto contractual sea tan específico que la redacción converja de
   forma natural (p. ej. equipos médicos de una sola marca por norma técnica).

## Evidencia a citar

Toda alerta de este patrón cita, como mínimo:

- `evidence_id` de ambos pliegos y su `sha256`.
- `field_path` del requisito habilitante coincidente.
- El extracto textual enfrentado de los dos documentos.
- `pattern_version` y `kb_version` usados.

Ver [[validacion-perito]] para el procedimiento de confirmación y
[[secop-oferente-unico]], que suele aparecer en el mismo proceso.
