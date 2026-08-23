# ADR 0005 — Frontend en repositorio aparte, OpenAPI como único contrato

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** `portal-zona3` (`perito/case-portal`), `recoleccion`, `Makefile`, CI

## Contexto

Hoy hay HTML servido desde dos backends distintos:

- [`services/perito/case-portal/app/static/`](../../services/perito/case-portal/app/static/)
  — `login.html` y `graph.html`, este último con una simulación de fuerzas Verlet escrita
  a mano para no depender de un CDN en air-gap.
- `extraccion_lab/frontend/index.html` en el recolector de Zona 0.

Mezclar ambas capas en un backend probatorio tiene un problema concreto: el portal de
Zona 3 es **la superficie expuesta** del sistema. Cada plantilla servida desde ahí es
superficie de ataque en el proceso que además habla con el laboratorio. Y en la práctica
el ciclo de vida es otro: el frontend itera en días, el contrato de datos pericial en
meses.

## Decisión

**El frontend vive en un repositorio aparte.** Este repositorio es exclusivamente
backend. `perito/case-portal` queda como **API pura**.

**El `openapi.json` versionado es el único contrato** entre ambos. Se genera con
`make openapi` y se publica como artefacto de CI.

De ahí salen tres exigencias sobre cada endpoint, y no son cosméticas:

1. **`response_model` en todos.** Sin él, FastAPI no puede describir la respuesta y el
   cliente generado se queda en `any`. Además es la barrera que impide que un campo
   interno se escape a Zona 3 por descuido — y aquí lo que se escapa puede ser evidencia.
2. **`tags` coherentes.** Determinan cómo se agrupa el cliente generado.
3. **`operation_id` explícitos y estables.** De ellos salen los **nombres de las
   funciones** del cliente TypeScript. Si FastAPI los deriva del nombre de la función
   Python, renombrar un handler rompe el frontend en silencio. Se declaran a mano y no
   cambian solos.

**El `graph.html` que se elimina no se pierde:** su simulación de fuerzas sin
dependencias se traslada al repositorio del frontend. Fue escrita para funcionar sin CDN
en air-gap y esa restricción sigue vigente allí.

## Alternativas descartadas

**Mantener el frontend servido por FastAPI.** Un despliegue menos y cero CORS.
Descartado por la superficie de ataque en Zona 3 y por el acoplamiento de ciclos de vida.

**Monorepo con front y back juntos, desplegados por separado.** Tipos compartidos sin
publicar paquetes y refactor atómico entre capas. Es defendible en general; aquí se
descarta porque desdibuja la frontera que más importa: **el frontend no debe poder
importar nada del backend**. Si están en el mismo repositorio, tarde o temprano lo hará,
y el contrato deja de ser el OpenAPI para ser "lo que resulte que hace el código".

**Contrato escrito a mano (documento aparte, o gRPC/protobuf).** Descartado porque un
contrato que se mantiene aparte del código se desincroniza. El OpenAPI que genera FastAPI
sale de los propios modelos Pydantic: no puede mentir sobre lo que el servidor hace.

## Consecuencias

- El frontend genera su cliente TypeScript desde `openapi.json`. Un cambio incompatible
  en el backend rompe la compilación del frontend, que es donde debe romper.
- Los `operation_id` pasan a ser **API pública**. Cambiar uno es *breaking change* y se
  trata como tal.
- **Aparece CORS** que antes no existía, y en Zona 3 hay que configurarlo restrictivo:
  origen explícito, nunca `*`.
- **Aparece un despliegue más** (el frontend) y la necesidad de versionar el contrato
  entre ambos repositorios.
- **Coste de coordinación:** un cambio que toca las dos capas pasa a ser dos PRs en dos
  repositorios. Es el precio de la frontera, y se paga a sabiendas.
- Los tests de contrato (Schemathesis sobre el OpenAPI, Bloque 8) se vuelven la red de
  seguridad de esta frontera.
