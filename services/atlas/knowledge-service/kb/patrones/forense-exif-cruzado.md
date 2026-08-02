---
title: EXIF cruzado y trazabilidad de documentos
namespace: patrones
tags: [forense, metadatos, exif, documentos, patron-tesis, multicaso]
pattern_id: FOR-P02
pattern_version: 1.0
severity_base: HIGH
---

# EXIF cruzado y trazabilidad de documentos

## Qué detecta

La misma imagen, o el mismo autor de documento, apareciendo en lugares donde no
debería coincidir: dos casos distintos, dos proponentes que se presumen
independientes, o un documento fechado antes de que existiera el proceso.

## Señales en imágenes

- **Hash perceptual coincidente** (pHash con distancia de Hamming ≤ 6) entre
  imágenes de casos distintos → `alert_type=IMAGE_MATCH`.
- Mismo `Make` + `Model` + número de serie del cuerpo de cámara en fotos que
  se atribuyen a supervisiones independientes.
- GPS del EXIF que contradice el acta de visita.
- `DateTimeOriginal` posterior a la fecha del acta que la imagen soporta.
- Software de edición en el campo `Software` de una imagen que se presenta
  como registro directo de campo.

## Señales en documentos ofimáticos y PDF

- Mismo `Author` / `LastModifiedBy` en documentos de proponentes distintos.
  Es la señal más frecuente y la más difícil de explicar de forma inocente.
- `CreationDate` del PDF anterior a la publicación del pliego que responde.
- Cadena de `Producer` idéntica (misma versión de la misma herramienta) en
  ofertas supuestamente elaboradas por equipos independientes.
- Texto residual en objetos no visibles del PDF con el nombre de otra empresa.

## Umbrales de disparo

| Señal | MEDIUM | HIGH | CRITICAL |
|---|---|---|---|
| Distancia pHash entre imágenes de casos distintos | ≤ 10 | ≤ 6 | ≤ 2 |
| `Author` compartido entre proponentes | — | 1 | ≥ 2 documentos |
| Documento fechado antes del pliego | — | sí | — |
| Serie de cámara compartida entre "supervisiones independientes" | 1 | ≥ 2 | — |

## Contra-hipótesis obligatorias

1. Metadatos heredados de una plantilla corporativa o de un equipo compartido
   en una notaría, papelería o café internet.
2. Imagen de stock o fotografía oficial de la entidad reutilizada de forma
   legítima.
3. Reloj del dispositivo mal configurado — verificar coherencia con otros
   registros del mismo dispositivo antes de afirmar anacronismo.
4. Reprocesamiento por la plataforma (SECOP recomprime PDFs y puede reescribir
   `Producer`). Verificar contra el archivo original descargado con su hash.

## Nota de método

El anacronismo documental (documento anterior a su causa) es el hallazgo con
mayor tasa de supervivencia en juicio de todo este cuerpo de patrones, porque
es verificable de forma independiente y no depende de inferencia estadística.
Priorizarlo en el informe. Ver [[validacion-perito]] y
[[cadena-custodia-evidencia-digital]].
