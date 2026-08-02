---
title: Validación del perito
namespace: metodologia
tags: [perito, validacion, zona3, perseo]
---

# Validación del perito

## Principio

El cliente del sistema es el perito. La IA filtra y alerta; el perito valida y
firma. Ninguna salida del laboratorio tiene efecto jurídico mientras su estado
sea `PENDING`.

## Qué recibe el perito

Una alerta llega a Zona 3 con:

- Tipo, severidad y `confidence_score`.
- El patrón aplicado y su `pattern_version`.
- El razonamiento del modelo (XAI) en lenguaje llano.
- `sources`: una o más `EvidenceReference`, cada una con `evidence_id`,
  `case_id`, `field_path`, extracto, `sha256`, `record_hash`, `model_version`
  y `kb_version`.
- Las contra-hipótesis que el agente descartó y por qué.

Si falta cualquiera de estos campos, la alerta **no se despacha**: se marca
como defectuosa y se registra en el audit log.

## Decisiones posibles

| Decisión | Efecto |
|---|---|
| `VALIDATED` | La alerta entra al borrador del informe con su cita |
| `FALSE_POSITIVE` | Se descarta y alimenta el registro de falsos positivos |
| `UNDER_REVIEW` | Requiere diligencia adicional antes de decidir |

Solo `perito_senior` y `supervisor` pueden validar. Toda decisión se firma y
queda en el log WORM con cadena de hash.

## Lista de verificación antes de validar

1. ¿La cita apunta a un registro concreto y verificable, no a un archivo entero?
2. ¿El `sha256` de la evidencia citada coincide con el del acta de custodia en
   papel?
3. ¿El agente enunció y descartó las contra-hipótesis del patrón?
4. ¿La señal se sostiene sin el modelo? Es decir: ¿puede un tercero llegar a la
   misma observación mirando el mismo dato?
5. ¿La `kb_version` y el `model_version` son los declarados para este caso?
   Si cambiaron a mitad del análisis, el hallazgo se repite con la versión
   vigente antes de validar — ver [[replicabilidad-y-versionado]].

## Falsos positivos

El descarte es información valiosa, no un fracaso. Cada `FALSE_POSITIVE`
registra el motivo, y los motivos recurrentes se convierten en contra-hipótesis
nuevas dentro del patrón que falló. Ese es el único mecanismo por el que la
doctrina cambia: el patrón se corrige, sube de versión y se vuelve a desplegar.
El sistema no "aprende" solo ni ajusta umbrales sin que un humano lo firme.

## Lo que el perito nunca delega

- La conclusión pericial.
- La calificación jurídica de un hecho.
- La decisión de qué entra al informe.
- La firma.
