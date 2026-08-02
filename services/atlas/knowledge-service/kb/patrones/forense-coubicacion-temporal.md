---
title: Coubicación temporal y coordinación
namespace: patrones
tags: [forense, ubicacion, comunicaciones, patron-tesis]
pattern_id: FOR-P01
pattern_version: 1.0
severity_base: MEDIUM
---

# Coubicación temporal y coordinación

## Qué detecta

Dos o más actores que estuvieron en el mismo lugar y momento, o que sostienen
un patrón de comunicación acoplado a hitos del proceso contractual.

## Fuentes admisibles

Solo datos extraídos por la herramienta forense sobre la **copia de trabajo**;
la IA nunca toca el dispositivo ni la copia de respaldo — ver
[[cadena-custodia-evidencia-digital]].

- Registros de llamadas y mensajería (UFDR de Cellebrite).
- Datos de ubicación del dispositivo, con su margen de error declarado.
- EXIF de imágenes — ver [[forense-exif-cruzado]].
- Conexiones Wi-Fi y celdas registradas.

## Señales observables

### Coubicación

- Dos dispositivos en un radio ≤ 200 m dentro de una ventana ≤ 30 min, en
  ≥ 2 ocasiones no explicadas por residencia o lugar de trabajo común.
- Coubicación dentro de las 72 h anteriores a un hito del proceso: cierre de
  pliegos, audiencia de adjudicación, firma de acta parcial.

### Comunicación acoplada

- Pico de comunicación (≥ 3σ sobre la media del par) en la ventana de 72 h
  previa a un hito.
- Silencio total posterior a la adjudicación en un par que antes se comunicaba
  a diario — el corte abrupto es tan informativo como el pico.
- Uso de canal cifrado alterno que aparece exactamente cuando cesa el canal
  ordinario.

## Umbrales de disparo

| Señal | MEDIUM | HIGH |
|---|---|---|
| Coubicaciones no explicadas | 2 | ≥ 4 |
| Coubicación en ventana previa a hito | 1 | ≥ 2 |
| Pico de comunicación pre-hito | 3σ | ≥ 4σ |
| Precisión de ubicación peor que 500 m | degrada a INFO | — |

## Límite duro de precisión

Si el margen de error del dato de ubicación supera los 500 m, la señal se
registra como `INFO` y **no** puede sostener una alerta por sí sola. Una celda
urbana cubre manzanas enteras: afirmar coubicación con ese margen es
insostenible en juicio y es exactamente el tipo de tecnicismo que tumba el
peritaje.

## Contra-hipótesis obligatorias

1. Vecindad o lugar de trabajo compartido (verificar contra domicilio
   registrado).
2. Evento público concurrido en el lugar y hora — un estadio genera miles de
   coubicaciones espurias.
3. Desfase horario del dispositivo: verificar zona horaria y sincronización
   declarada en el reporte de extracción.
4. Relación personal preexistente y lícita entre los actores.

Toda alerta cita el `record_hash` del registro concreto de llamada o ubicación,
no el archivo completo. Ver [[validacion-perito]].
