---
title: Léxico y jerga en comunicaciones
namespace: jerga
tags: [ner, lenguaje, colombia, normalizacion]
kb_section: lexico
---

# Léxico y jerga en comunicaciones

Vocabulario para el enriquecimiento (NER) y para la interpretación de
comunicaciones interceptadas o extraídas. **Ningún término de esta lista
constituye por sí mismo indicio**: su función es priorizar qué conversaciones
lee el perito primero, no concluir nada.

## Términos de intermediación de valor

| Término | Sentido en contexto | Ambigüedad |
|---|---|---|
| "la comisión", "el porcentaje", "los puntos" | participación pactada | alta — uso comercial legítimo |
| "la vuelta", "el favor", "la ayudita" | gestión pactada | muy alta |
| "el aporte", "la colaboración" | pago encubierto | muy alta |
| "mochada", "tajada", "mordida" | desvío de recursos | media |
| "aceite", "engrasar" | pago para acelerar trámite | media |
| "los papeles", "el sobre" | documentación o entrega física | alta |

## Términos de proceso contractual

| Término | Sentido |
|---|---|
| "amarrar el pliego", "pliego sastre", "traje a la medida" | direccionamiento — ver [[secop-pliegos-gemelos]] |
| "poner el pliego", "acomodar los requisitos" | redacción a favor de un proponente |
| "los acompañantes", "los de relleno", "hacer bulto" | proponentes de competencia aparente — [[secop-oferente-unico]] |
| "el ganador ya está", "eso ya tiene dueño" | adjudicación predeterminada |
| "cartelizar", "repartirse la torta" | acuerdo colusorio |

## Términos de encubrimiento

| Término | Sentido |
|---|---|
| "hablamos por el otro", "nos vemos en el otro" | cambio a canal alterno |
| "bórralo", "no dejes rastro" | destrucción de evidencia |
| "eso no por aquí", "no por acá" | rechazo de canal registrado |
| "presencial", "de frente", "tomamos un tinto" | traslado a comunicación no registrada |

## Reglas de normalización para NER

1. **Alias de personas**: unificar diminutivos y apodos con el nombre completo
   solo si hay confirmación documental. "El Doctor", "el Mono", "el Paisa" se
   registran como alias sin resolver hasta que exista soporte.
2. **Entidades**: normalizar razón social contra el NIT, nunca contra el
   nombre comercial. Dos "Constructora del Norte" pueden ser dos empresas.
3. **Cifras**: "500", "quinientos", "medio palo", "500 barras" → normalizar a
   valor numérico con marca de baja confianza. La unidad casi nunca es
   explícita y ese es justo el punto.
4. **Negación y sarcasmo**: el modelo debe marcar el contexto negado. "No le
   di ni un peso" contiene el término de valor pero lo niega.

## Advertencia de método

Este léxico se construyó a partir de expedientes públicos y sesgará hacia lo
que ya se ha visto. Un esquema nuevo usará palabras que no están aquí. Por eso
el disparo por léxico se combina siempre con señal estructural
([[secop-red-contratistas]]) o temporal ([[forense-coubicacion-temporal]])
antes de generar alerta con severidad superior a `LOW`.
