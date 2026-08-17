# ADR 0008 — `uv` con lockfile para dependencias reproducibles y offline

- **Estado:** Aceptado
- **Fecha:** 2026-08-17
- **Afecta a:** los cuatro desplegables, CI, imágenes de contenedor

## Contexto

Las dependencias del sistema estaban repartidas en `requirements*.txt` sueltos —uno base
en `shared/` y uno por servicio— **sin lockfile**. Eso significa que las versiones
transitivas no están fijadas: dos builds del mismo commit en fechas distintas producen
árboles de dependencias distintos.

En este sistema eso rompe una regla inderogable. Un informe pericial declara con qué
versiones se produjo; si el árbol de dependencias no es reproducible, la declaración no
vale nada y el análisis no se puede repetir.

Hay además divergencias reales entre el repositorio y el recolector que absorbemos:

| Paquete | Repositorio | Recolector (Zona 0) |
|---|---|---|
| `fastapi` | 0.111.0 | 0.115.5 |
| `pydantic` | 2.7.1 | 2.9.2 |
| `httpx` | 0.27.0 | 0.28.1 |
| `torch` | 2.3.0 | 2.5.1 |

Y una restricción operativa: **Zona 1 no tiene internet**. Un `pip install` que salga a
PyPI durante el build sencillamente no funciona ahí.

## Decisión

**`uv` con `uv.lock` commiteado** como única fuente de verdad de las dependencias.

- `pyproject.toml` en la raíz con **grupos de dependencias por desplegable**
  (`recoleccion`, `lab-core`, `gpu-worker`, `portal-zona3`, más `documentos` y `dev`).
  Cada desplegable instala su grupo y **solo** su grupo.
- `uv.lock` fija versiones **y hashes** de todo el árbol transitivo. Se commitea.
- **Resolución acotada a Linux x86_64**, que es donde corren los contenedores. El
  repositorio se edita en Windows pero no se despliega ahí; resolver para todas las
  plataformas metería ruedas de `torch` que nunca se usan y haría el lock frágil.
- **`shared/requirements-base.txt` se conserva**, pero pasa a **generarse desde el lock**
  con `uv export`. Los `Dockerfile` actuales siguen funcionando sin tocarlos, y dejan de
  ser una fuente de verdad paralela que se desincroniza.

Comandos: `make deps-lock`, `make deps-sync`, `make deps-export`, `make deps-tree`.

**Las divergencias de versión se resuelven hacia arriba** (a la del recolector) y las fija
el lock. No se elige "la última disponible": se elige una versión concreta, presente en
el sistema, y se congela.

## Alternativas descartadas

**`pip-tools`.** Da lockfile con hashes, es maduro y no añade herramienta nueva sobre
`pip`. Es una alternativa razonable. Se descarta porque no tiene noción de workspace ni de
grupos de dependencias, y con dieciséis módulos que en algún momento serán paquetes
propios ([ADR 0004](0004-granularidad-despliegue.md)) haría falta un `requirements.in` por
módulo compilado a mano. `uv` lo resuelve de fábrica y además es mucho más rápido, que
importa cuando el árbol arrastra `torch`.

**Poetry.** Workspace, lockfile y grupos, todo lo que pedimos. Descartado por su
resolución lenta con dependencias pesadas y por su historial de fricción con paquetes de
ML que traen ruedas específicas por plataforma. Y su lockfile no exporta con hashes de
forma tan directa, que aquí es requisito, no adorno.

**Mantener `requirements*.txt` con todo pinneado a mano.** Cero herramientas nuevas.
Descartado porque pinnear el árbol transitivo a mano es inviable —`torch` solo ya arrastra
decenas de paquetes— y porque no da hashes, que es lo que convierte el lock en garantía de
integridad y no solo en una lista de versiones.

## Consecuencias

- Dos builds del mismo commit dan el mismo árbol de dependencias. La reproducibilidad
  deja de ser una aspiración.
- Los hashes del lock son también una **barrera de integridad de suministro**: un paquete
  alterado en el mirror interno no instala. Con un matiz: `shared/requirements-base.txt`
  se exporta **sin** hashes, porque `pip` exige que si un requirement los lleva los
  lleven todos, y los `requirements.txt` de servicio que lo encadenan con `-r` no los
  tienen. Hasta que los `Dockerfile` migren a `uv sync`, esa garantía vive en `uv.lock`,
  no en el fichero exportado.
- El lock es lo que hace viable el build offline: `uv sync --offline` contra devpi no
  necesita resolver nada, solo descargar lo ya fijado (ver `docs/ci-offline.md`,
  Bloque 9).
- **`uv.lock` solo se regenera fuera de Zona 1**, en una máquina con red. Es un paso
  manual y deliberado, y su diff debe revisarse: un cambio no explicado en el lock es
  exactamente lo que hay que mirar con lupa.
- **Aparece una herramienta más** que instalar en las máquinas de build y que mirrorear
  para el laboratorio.
- **Queda deuda:** los `Dockerfile` actuales siguen consumiendo `requirements*.txt`
  exportados. Migrarlos a `uv sync` directo es más limpio y más rápido, pero se hace
  cuando se reorganicen los desplegables (Bloque 7), no ahora.
