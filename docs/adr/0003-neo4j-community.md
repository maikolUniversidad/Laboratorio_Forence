# ADR 0003 — Neo4j Community, con aislamiento por expediente en la aplicación

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** `lab-core` (módulos `knowledge`, `correlation`, `multi_case`)

## Contexto

El repositorio declara hoy **`neo4j:5.19-enterprise`** en dos sitios:

- [`docker-compose-archive/docker-compose.zona1.yml:174`](../../docker-compose-archive/docker-compose.zona1.yml)
- [`k8s/zona1/infra/qdrant.yml:132`](../../k8s/zona1/infra/qdrant.yml)

Neo4j Enterprise es **software comercial de pago**. Ejecutarlo sin licencia es una
infracción de licencia, y en un sistema cuyo producto es prueba pericial eso no es un
riesgo administrativo: es munición para la contraparte. Un perito al que se le pregunta
en contrainterrogatorio si el software que produjo su análisis estaba correctamente
licenciado tiene que poder decir que sí.

Ambos despliegues cargan además `NEO4J_PLUGINS: ["apoc", "graph-data-science"]`. La
edición de GDS que se empaqueta con la imagen Enterprise también es licenciada.

## Decisión

**Neo4j Community en todos los entornos.** Se sustituye `*-enterprise` por `*-community`
en `k8s/` y en `docker-compose-archive/`.

El aislamiento por expediente —que en Enterprise se resolvería con una base de datos por
caso— se implementa **en la aplicación, con dos barreras independientes**:

**Barrera 1 — Etiqueta de expediente en todo nodo y toda relación.** Cada nodo y cada
arista lleva la propiedad `expediente_id`. Ninguna consulta Cypher se escribe a mano
suelta: todas pasan por un constructor que **exige** el expediente y lo inyecta en cada
patrón de la consulta. Una consulta sin expediente no se puede construir.

**Barrera 2 — Credencial acotada por expediente.** La sesión contra Neo4j se abre con un
usuario cuyos permisos están restringidos al subgrafo del expediente activo. Si la
Barrera 1 fallara por un error de programación, la consulta sigue sin poder leer nodos
de otro caso.

**Las dos barreras son independientes a propósito.** Una es de aplicación y otra de
motor; un mismo error no puede saltarse ambas. Una sola capa de aislamiento no es
aceptable en este sistema, y esto vale igual para Mongo que para el grafo.

La suite de tests de aislamiento (Bloque 8) prueba **cada ruta de acceso a datos**
intentando cruzar expedientes y verificando que falla. Es bloqueante: si no pasa, no se
despliega.

## Alternativas descartadas

**Comprar licencia Enterprise.** Resuelve el problema de raíz y da multi-database real.
Descartado por coste y por dependencia de un proveedor comercial en un sistema que debe
poder auditarse y reproducirse durante años. Si el presupuesto aparece, este ADR se
revisa: la decisión no es ideológica.

**ArangoDB o una base de grafos alternativa con licencia abierta.** Descartado porque el
código existente ya habla Cypher —[`graph.py`](../../services/atlas/knowledge-service/app/graph.py),
[`correlation-service`](../../services/pipeline/correlation-service/app/main.py)— y el
léxico de patrones de la KB está escrito contra ese modelo. El coste de traducción no lo
justifica un problema que se resuelve con dos barreras de aplicación.

**Una instancia de Neo4j Community por expediente.** Da aislamiento físico, que es el
más fuerte posible. Descartado porque hace inviable el módulo `multi_case`: el cruce
entre expedientes —que es una capacidad pedida, bajo control del perito— requiere
alcanzar más de un caso, y con instancias separadas eso se convierte en federación
manual. Además el coste de memoria por instancia es prohibitivo con decenas de casos
abiertos.

## Consecuencias

**Qué perdemos:**

- **Multi-database.** Community expone una sola base de datos por instancia. Es la
  pérdida principal, y es la que suplen las dos barreras.
- **Control de acceso por rol y a nivel de grafo.** Community no tiene RBAC granular
  nativo. La Barrera 2 se implementa con las credenciales disponibles y se documenta su
  alcance real: es más débil que el RBAC de Enterprise, y por eso **no se usa nunca
  sola**.
- **GDS licenciado.** La edición abierta de Graph Data Science corre sobre Community,
  pero con límite de concurrencia (4 núcleos). Los algoritmos de detección de comunidades
  y componentes conectados que necesita el análisis de redes de contratistas
  —[`secop-analysis/app/main.py:159`](../../services/specialized/secop-analysis/app/main.py)—
  funcionan, pero más lento. A nuestro tamaño de grafo es asumible; queda como umbral a
  vigilar.
- **Sin clustering ni réplicas causales.** Instancia única. En air-gap la alta
  disponibilidad se resuelve con backup y restauración, no con réplicas.
- **Sin backup en caliente.** Community requiere parar la instancia para un backup
  consistente. Hay que programar ventana.

**Qué ganamos:**

- Licencia limpia y defendible en estrado.
- El aislamiento deja de depender de una capacidad del motor y pasa a ser **código
  testeable**. Un test puede demostrar que el aislamiento funciona; una promesa de
  producto comercial, no.

## Obligaciones que arrastra esta decisión

Tres cosas que no son opcionales si mantenemos Neo4j, y que salieron al aplicar el
cambio.

### 1. Semilla explícita en todo algoritmo de GDS

Los algoritmos de detección de comunidades de GDS —Louvain, Leiden, y los de etiquetado
por propagación— **no son deterministas bajo paralelismo** salvo que se fije semilla:
dos ejecuciones sobre el mismo grafo pueden producir agrupaciones distintas porque los
hilos resuelven los empates en orden distinto.

Eso choca de frente con la regla de reproducibilidad. **Toda invocación de GDS declara
semilla y concurrencia explícitas**, igual que [`llm.py`](../../services/atlas/agent-runtime/app/llm.py)
fija `temperature=0` y `seed=42`. Una llamada a GDS sin semilla es un defecto, y los
golden tests del Bloque 8 deben cazarla: ejecutar dos veces y comparar.

Si un algoritmo no admite semilla, no se usa para producir hallazgos: se usa como
exploración para el perito, y la respuesta lo declara.

### 2. Los plugins no se pueden descargar en Zona 1

Ambos despliegues configuran `NEO4J_PLUGINS: '["apoc","graph-data-science"]'`. Ese
mecanismo hace que el contenedor **descargue los plugins de internet al arrancar**.

En Zona 1 no hay internet. El contenedor intentaría salir a la red desde la zona
air-gapped, las NetworkPolicies lo bloquearían, y Neo4j no levantaría. Los plugins tienen
que estar **dentro de la imagen o montados desde un volumen**, y su versión y hash
formar parte de lo que se declara en el informe — son código que participa en el
análisis.

Se resuelve al reorganizar los desplegables (Bloque 7). Hasta entonces queda anotado
como bloqueante de despliegue real.

### 3. Nomenclatura de configuración desactualizada

Las variables de memoria usan nombres de Neo4j 4.x (`dbms.memory.heap.*`), que Neo4j 5
renombró a `server.memory.heap.*`. La versión 5 los sigue aceptando por su capa de
migración, con aviso de obsolescencia — pero apoyarse en un *shim* de compatibilidad en
un sistema que debe seguir arrancando igual dentro de cinco años no es aceptable. Se
corrigen en el Bloque 7, junto con el punto anterior.

Un indicio de que esta configuración nunca llegó a ejecutarse: la imagen Enterprise
**exige** `NEO4J_ACCEPT_LICENSE_AGREEMENT` para arrancar, y no estaba puesta en ningún
sitio. El despliegue habría fallado igualmente.
