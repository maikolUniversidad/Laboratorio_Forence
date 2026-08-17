# ADR 0006 — API asíncrono de PyMongo, no Motor

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** capa de acceso a datos de `lab-core` y `gpu-worker`

## Contexto

Con MongoDB como base única ([ADR 0002](0002-mongodb.md)) hay que elegir driver. Motor
es el driver asíncrono histórico de MongoDB para Python y es lo que la mayoría de
tutoriales sigue enseñando.

**Motor está deprecado desde mayo de 2025 y su fin de vida fue mayo de 2026.** Su
funcionalidad se absorbió en el propio PyMongo, que desde la versión 4.9 expone API
asíncrona nativa.

Adoptar hoy un driver ya fuera de soporte, en un sistema que debe seguir siendo
reproducible y parcheable durante años, no tiene defensa.

## Decisión

**API asíncrona de PyMongo 4.9+** (`AsyncMongoClient`). Motor no se usa.

Y una segunda decisión, sobre dónde usar async:

**Async en la API. En los workers, medir antes de asumir.** El pipeline de ingesta es
**CPU-bound** —parseo documental, cálculo de embeddings—, no I/O-bound. En trabajo
CPU-bound, `async` no compra nada: no hay espera de red que solapar, y la sobrecarga del
bucle de eventos puede hacerlo más lento. El driver **síncrono** dentro de workers ARQ
puede rendir igual o mejor.

La regla queda escrita para que nadie la "arregle" por reflejo: async en la API, síncrono
en los workers salvo que una medición diga lo contrario.

## Alternativas descartadas

**Motor.** Descartado por EOL. No es una preferencia de estilo: es un driver sin soporte.

**PyMongo síncrono en todo, incluida la API, con `run_in_threadpool`.** Más simple y
evita colorear funciones. Descartado porque la API sí es I/O-bound —espera a Mongo, a
Neo4j, al LLM local, a MinIO— y un pool de hilos por petición desperdicia la ventaja que
FastAPI ya da gratis.

**Una capa ODM (Beanie, ODMantic).** Modelos Pydantic mapeados a documentos, que encaja
con el resto del stack. Descartado por dos razones. La primera: Beanie se apoya en Motor.
La segunda pesa más — un ODM **esconde la consulta**, y aquí la consulta es justo lo que
no puede esconderse: el `expediente_id` obligatorio en cada acceso es una barrera
probatoria y tiene que ser visible y testeable en el código, no derivado de una capa
mágica.

## Consecuencias

- Driver con soporte, y con las funcionalidades nuevas de MongoDB al día.
- La capa de repositorios es explícita: cada consulta se ve, y se ve su `expediente_id`.
- **Perdemos** el grueso de la documentación y los ejemplos de la comunidad, que siguen
  escritos contra Motor. Hay que traducirlos al leerlos.
- **Perdemos** la comodidad de un ODM. Se compensa con modelos Pydantic explícitos en la
  frontera del repositorio, que es donde de todas formas los queremos.
- Mantener dos rutas (async en API, sync en workers) tiene un coste real de código
  duplicado en la capa de datos. Es deliberado, y hay que medir para confirmar que se
  gana algo: si la medición dice que no, se unifica.
