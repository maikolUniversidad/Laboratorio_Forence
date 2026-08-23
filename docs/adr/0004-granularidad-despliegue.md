# ADR 0004 — Cuatro desplegables, dieciocho módulos

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** todo el backend, `k8s/`, `docker-compose-archive/`

## Contexto

`k8s/` y `docker-compose-archive/` declaran hoy **~19 servicios**. Diez de ellos **no
existen**: no hay código detrás. Y el `agent-runtime` les despacha por HTTP a puertos
vacíos —`normalization-service:8201`, `enrichment-service:8202`, `alert-service:8204`,
`report-service:8205`, entre otros, en
[`roster.py`](../../services/atlas/agent-runtime/app/agents/roster.py).

La arquitectura declarada y la real llevan tiempo divergiendo. Y hay evidencia de que la
divergencia ya produce defectos: los puertos de `auth-service` y `audit-service` no
concuerdan entre el código y `k8s/`. `auth-service` escucha en `8000` según el manifiesto,
pero [`ingestion-service`](../../services/pipeline/ingestion-service/app/main.py) lo llama
en `:8001` y [`agent-runtime`](../../services/atlas/agent-runtime/app/main.py) en `:9000`.
Esas llamadas no resuelven. Nadie lo había notado porque el sistema aún no corre completo
— exactamente el tipo de fallo que una frontera HTTP oculta y un import no.

Hay que decidir la granularidad real antes de seguir construyendo encima.

## Decisión

**Cuatro desplegables, dieciocho módulos.**

| Desplegable | Zona | Razón de existir por separado |
|---|---|---|
| `recoleccion` | 0 | Necesita internet |
| `lab-core` | 1 | Monolito modular: todos los módulos del laboratorio en un proceso |
| `gpu-worker` | 1 | Workers ARQ de embeddings e inferencia: escala por GPU, no por peticiones |
| `portal-zona3` | 3 | Zona distinta, superficie expuesta, solo lectura de resultados |

**Cada uno de los cuatro existe por una razón que no es organizativa.** `recoleccion` por
la red, `gpu-worker` por el eje de escalado, `portal-zona3` por la zona de seguridad.
`lab-core` es lo que queda. Ningún desplegable se justifica por "es un dominio distinto":
eso es lo que justifica un **módulo**.

Los dieciocho módulos de `lab-core` están en la tabla del README. Cada uno:

- es un paquete `uv` con su propio `pyproject.toml`, su contrato explícito y sus tests;
- **no importa nada interno de otro módulo** — solo su interfaz pública, y CI lo verifica:
  si `correlation` toca las tripas de `secop`, el build falla;
- **es un microservicio futuro**, y se extrae el día que demuestre necesitar escalado
  propio. No antes.

Los diez servicios fantasma se convierten en módulos (Bloque 7), y `agent-runtime` pasa a
despachar en proceso en lugar de a URLs inexistentes.

## Alternativas descartadas

**Diecinueve microservicios reales**, que es lo que los manifiestos ya declaran. Da
aislamiento de fallo y escalado independiente desde el día uno. Descartado por lo que
cuesta *aquí*, que no es lo que cuesta en un SaaS con despliegue continuo:

- Diecinueve superficies de red que auditar en un entorno cuya propiedad definitoria es
  el air-gap. Cada frontera HTTP interna es una cosa más que puede fugar entre
  expedientes y que hay que probar que no lo hace.
- Diecinueve despliegues que sincronizar a mano, sin CI que alcance el laboratorio.
- Latencia HTTP en el camino caliente del pipeline, que es donde ya duele.
- Trazabilidad de custodia repartida entre procesos: reconstruir qué tocó un artefacto
  pasa a ser correlación de logs entre diecinueve fuentes en vez de una traza en proceso.

Y ninguno de los diez servicios fantasma tiene todavía un perfil de carga que justifique
ese precio, porque no tienen ni código.

**Un monolito único, sin fronteras de módulo.** Más simple hoy, imposible de partir
mañana. Sin la frontera de imports verificada en CI, los módulos se enredan en seis meses
y la extracción deja de ser viable. La disciplina hay que pagarla desde el principio o no
se paga nunca.

**Separar por zona y ya (tres desplegables).** Metería el `gpu-worker` dentro de
`lab-core`. Descartado porque el eje de escalado es distinto: la API escala por peticiones
concurrentes y el worker por GPU disponible. Juntarlos obliga a replicar GPU para servir
HTTP.

## Nota sobre el recuento

Este ADR y el README decían "dieciséis módulos" desde el Bloque 0. Son **dieciocho**:
3 en Core, 4 en Atlas, 6 en Pipeline, 3 Especializados y 2 Transversales. El error venía
del enunciado original, cuya propia tabla ya sumaba dieciocho, y se propagó al escribir la
documentación sin recontar. Se detectó al generar los paquetes en el Bloque 7, cuando el
catálogo de `modules/registro.py` salió con dieciocho entradas.

Queda anotado en lugar de corregirse en silencio: la tabla de módulos es la interfaz de
esta arquitectura, y un recuento que no cuadra con ella es exactamente el tipo de
inconsistencia que hace dudar del resto.

## Consecuencias

- La arquitectura declarada vuelve a coincidir con la real. `k8s/` deja de mentir.
- Desaparecen las llamadas HTTP a puertos vacíos, y con ellas la clase entera de bugs de
  puerto descrita arriba: un import mal resuelto falla al arrancar, no en producción.
- El aislamiento por expediente se prueba **una vez, en la capa de acceso a datos**, en
  lugar de en dieciocho fronteras HTTP.
- **Perdemos** aislamiento de fallo: un módulo que agote memoria tumba `lab-core`
  entero. Se mitiga sacando el trabajo pesado a workers ARQ
  ([ADR 0007](0007-arq-redis.md)) y con límites de recursos por pod.
- **Perdemos** escalado independiente por módulo. Es precisamente lo que dispara la
  extracción: cuando un módulo lo necesite de verdad, se extrae, y entonces habrá un dato
  que justifique el coste.
- **Queda deuda:** los descriptores tipados del roster de agentes están bien diseñados y
  se conservan como interfaces; hay que reapuntarlos de URL a módulo sin perder el
  contrato.
