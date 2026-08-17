# ADR 0007 — ARQ sobre Redis para el trabajo largo

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** `lab-core`, `gpu-worker`

## Contexto

Analizar un expediente tarda **horas**: ingesta de volcados forenses, parseo documental,
embeddings sobre GPU, correlación, generación de alertas. La API no puede sostener eso en
una petición HTTP.

Hay además una restricción propia de este entorno. El laboratorio es air-gapped y
on-premise: **un corte de energía es un escenario esperado, no excepcional**. Si un corte
a las cinco horas de análisis obliga a reprocesar desde cero, el sistema no es usable. Y
hay una restricción probatoria encima: hay que poder decir exactamente **qué se ejecutó,
cuándo, con qué versión de modelo y de KB**. Un trabajo que se pierde sin dejar rastro es
un agujero en la cadena de custodia, no solo cómputo desperdiciado.

## Decisión

**ARQ sobre Redis** como cola de tareas. El `gpu-worker` es un worker ARQ.

Con tres exigencias que van con la decisión:

1. **Encolado desde la API.** La API acepta, encola y devuelve un identificador de
   trabajo. Nunca bloquea.
2. **Reanudación tras corte mediante checkpoints.** Las tareas largas persisten progreso
   por etapas. Tras un corte, el trabajo **retoma desde el último checkpoint**, no desde
   el principio. Esto obliga a que las etapas sean **idempotentes**: reejecutar una etapa
   ya completada debe dar el mismo resultado, que es la misma disciplina que ya exige la
   reproducibilidad.
3. **Registro auditable.** Cada ejecución deja constancia de qué tarea, con qué
   parámetros, en qué expediente, con qué versión de modelo y de KB, y con qué resultado.
   Va al log append-only, no a los logs de aplicación.

## Alternativas descartadas

**Celery.** Es el estándar del ecosistema, con mucho más recorrido y herramienta de
monitorización madura. Descartado por peso: su superficie de configuración es enorme, su
modelo de concurrencia arrastra decisiones históricas, y en air-gap cada dependencia
transitiva es algo que mirrorear y auditar. ARQ son unas pocas miles de líneas sobre
`asyncio` y Redis, y se lee entero en una tarde — que en un sistema que hay que poder
explicar ante un juez tiene valor propio.

**`BackgroundTasks` de FastAPI.** Cero infraestructura. Descartado de plano: las tareas
viven en el proceso de la API y **se pierden al reiniciar**. Inaceptable con trabajos de
horas y cortes de energía esperados.

**Kafka.** Ya está declarado en [`k8s/zona1/infra/kafka.yml`](../../k8s/zona1/infra/kafka.yml).
Es un log de eventos excelente, pero no es una cola de tareas: no da reintentos por
tarea, ni estado de trabajo, ni cancelación, y montarlo encima es reimplementar ARQ peor.
Kafka se mantiene si se justifica como bus de eventos entre módulos; **no** como cola de
trabajo.

**Trabajos de Kubernetes (`Job`/`CronJob`).** Reaprovecha el planificador que ya hay y
aísla cada trabajo. Descartado porque el arranque en frío del pod —cargar el modelo de
embeddings en GPU— cuesta más que muchas de las tareas, y la asignación de GPU por Job
lucha con el propio planificador. Un worker de vida larga con el modelo ya cargado es
mucho más eficiente.

## Consecuencias

- La API responde rápido siempre; el trabajo largo es observable por identificador.
- El `gpu-worker` escala por GPU disponible, independiente de la carga HTTP — que es la
  razón de que sea un desplegable propio ([ADR 0004](0004-granularidad-despliegue.md)).
- **Redis pasa a ser componente crítico**: si se pierde, se pierde la cola. Necesita
  persistencia en disco (AOF) y entrar en el plan de backup. Ya está desplegado, pero hoy
  como caché — hay que revisar su configuración con este nuevo papel.
- **Los checkpoints obligan a diseñar las tareas por etapas idempotentes.** Es más
  trabajo de diseño por tarea, y no es opcional.
- **Perdemos** el ecosistema de monitorización de Celery (Flower y compañía). Hay que
  exponer métricas de cola a Prometheus a mano.
- El registro auditable de ejecuciones es trabajo adicional que no da ARQ de fábrica.
