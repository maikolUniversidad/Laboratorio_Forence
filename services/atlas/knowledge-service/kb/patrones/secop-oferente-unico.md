---
title: Oferente único y competencia aparente
namespace: patrones
tags: [secop, contratacion, competencia, patron-tesis]
pattern_id: SECOP-P02
pattern_version: 1.0
severity_base: HIGH
---

# Oferente único y competencia aparente

## Qué detecta

Procesos que formalmente son competitivos pero cuyo resultado estaba
determinado: un solo proponente hábil, o varios proponentes que en realidad
pertenecen a la misma red — [[secop-red-contratistas]].

## Señales observables

### Oferente único recurrente

- La misma entidad declara desierto o adjudica a proponente único en ≥ 3
  procesos de la misma vigencia y el mismo objeto.
- El adjudicatario acumula ≥ 40 % del valor contratado por la entidad en la
  vigencia.

### Competencia aparente

- Proponentes que comparten dirección de notificación, teléfono, contador,
  revisor fiscal o representante suplente.
- Ofertas presentadas desde la misma IP o el mismo dispositivo (metadatos de
  la plataforma), o cargadas con minutos de diferencia.
- Ofertas perdedoras con errores que las descalifican de forma trivial
  (póliza vencida, RUP desactualizado): "acompañantes" para completar el
  requisito de pluralidad.
- Diferencia porcentual entre ofertas anormalmente estrecha y estable entre
  procesos (p. ej. siempre 1,8 %–2,2 % por encima del ganador).

## Umbrales de disparo

| Señal | MEDIUM | HIGH |
|---|---|---|
| Procesos con proponente único, misma entidad y objeto | 2 | ≥ 3 |
| Concentración del valor adjudicado en un proveedor | ≥ 30 % | ≥ 40 % |
| Atributos societarios compartidos entre proponentes | 1 | ≥ 2 |
| Descalificaciones triviales entre proponentes vinculados | 1 | ≥ 2 |

## Contra-hipótesis obligatorias

1. Mercado genuinamente concentrado: objetos con un solo distribuidor
   autorizado en el país. Debe verificarse contra el registro de proveedores.
2. Urgencia manifiesta declarada y motivada conforme a la ley — ver
   [[marco-contratacion-estatal]].
3. Coincidencia de dirección por uso de oficinas compartidas o coworking:
   requiere verificación adicional antes de sostener la vinculación.

## Nota pericial

Este patrón produce **indicios**, no conclusiones. La vinculación societaria
se afirma solo con documento que la respalde (certificado de existencia y
representación legal, RUES); la coincidencia de metadatos sirve para orientar
la búsqueda, no para sostenerla por sí sola. Ver [[validacion-perito]].
