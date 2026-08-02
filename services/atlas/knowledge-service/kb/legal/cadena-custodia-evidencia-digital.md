---
title: Cadena de custodia de evidencia digital
namespace: legal
tags: [custodia, evidencia, perseo, procedimiento]
---

# Cadena de custodia de evidencia digital

## Regla que ordena todo lo demás

La IA **nunca** toca la evidencia original. Trabaja exclusivamente sobre la
copia de trabajo extraída por la herramienta forense. La copia de respaldo se
sella y no se abre.

## Las dos copias

| Copia | Uso | Acceso |
|---|---|---|
| Respaldo | preservación, sellada | ninguno hasta orden expresa |
| Trabajo | análisis del laboratorio | Zona 1, cifrada en reposo |

Ambas se hashean en el momento de la extracción (SHA-256 y SHA3-256) y los
hashes constan en el acta física firmada.

## Cadena manual sobre la digital

El registro de custodia es **papel con firmas**. El sistema lleva un espejo
digital (`chain_of_custody_ref`) que apunta al número de acta, pero el acta
manda. Si hay discrepancia entre el registro digital y el acta, prevalece el
acta y la discrepancia se investiga.

## Verificación de integridad

Antes de cada análisis y antes de emitir el informe:

1. Se recalcula el hash de la copia de trabajo.
2. Se compara contra el hash del acta.
3. Si no coincide, el análisis se detiene. No hay excepción operativa a esto.

## Lo que sale del laboratorio

De Zona 1 a Zona 3 viajan **resultados**, nunca evidencia: alertas, grafos ya
calculados y borradores de informe. El traslado es físico y cifrado. Zona 3 no
tiene ni puede tener una copia de la evidencia.

## Qué invalida un peritaje

Las causas más frecuentes de caída en juicio, en orden:

1. Ruptura o vacío en la cadena de custodia.
2. Hash que no coincide o que nunca se registró.
3. Análisis sobre la copia equivocada.
4. Hallazgo no reproducible — ver [[replicabilidad-y-versionado]].
5. Conclusión sin cita verificable a un registro concreto.

Cada una de esas cinco causas tiene un control automatizado en el pipeline, y
ninguno de esos controles puede desactivarse desde la interfaz. Ver
[[validacion-perito]].
