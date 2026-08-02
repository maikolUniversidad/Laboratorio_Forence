---
title: Cómo escribir un patrón
namespace: metodologia
tags: [doctrina, patrones, autoria, kb]
---

# Cómo escribir un patrón

Un patrón mal escrito produce alertas que el perito descarta en masa y le hace
perder confianza en el sistema. Esta es la plantilla obligatoria.

## Estructura mínima

```markdown
---
title: <nombre corto>
namespace: patrones
tags: [dominio, ...]
pattern_id: <PREFIJO-Pnn>
pattern_version: <mayor.menor>
severity_base: LOW | MEDIUM | HIGH | CRITICAL
---

# <nombre>

## Qué detecta          ← una frase, sin jerga
## Señales observables  ← cada una medible sobre un campo concreto
## Umbrales de disparo  ← tabla con severidad por umbral
## Qué NO es este patrón
## Contra-hipótesis obligatorias
## Evidencia a citar
```

## Reglas de redacción

1. **Toda señal debe ser observable sobre un campo con nombre.** "Comportamiento
   sospechoso" no es una señal; "≥ 3 llamadas en 72 h previas al cierre de
   pliegos" sí.
2. **Todo umbral es numérico y justificado.** Si el número salió de la
   experiencia del perito y no de un cálculo, dígalo en el texto. Un umbral sin
   origen se cae en contrainterrogatorio.
3. **Las contra-hipótesis son obligatorias.** Un patrón sin contra-hipótesis no
   se despliega. El agente debe descartarlas por escrito antes de alertar.
4. **Enlace a los patrones vecinos** con `[[wikilinks]]`: eso construye el
   grafo de doctrina que se dibuja en el visualizador.
5. **Un patrón, un archivo.** El troceo respeta encabezados; mezclar dos
   patrones en un archivo hace que una cita apunte al patrón equivocado.

## Versionado

- **Menor** (1.0 → 1.1): se ajusta un umbral, se añade una contra-hipótesis.
- **Mayor** (1.0 → 2.0): cambia qué detecta o desaparece una señal. Los casos
  abiertos con la versión anterior no se migran automáticamente — ver
  [[replicabilidad-y-versionado]].

## Antes de desplegar

- [ ] Probado contra al menos 3 casos históricos cerrados.
- [ ] Tasa de falsos positivos medida y anotada en el propio archivo.
- [ ] Revisado por el perito responsable, no solo por el equipo técnico.
- [ ] `kb_version` incrementada y declarada en el despliegue.
