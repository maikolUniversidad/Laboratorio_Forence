# CI/CD sin internet

El laboratorio es air-gap. El pipeline no puede descargar nada de PyPI, Docker Hub ni
GitHub, así que todo lo que necesita para construir tiene que existir **dentro**.

Este documento describe cómo se alimenta ese "dentro".

---

## La topología, y por qué hay dos mundos

```
   FUERA (con internet)                    DENTRO (Zona 1, air-gap)
   ┌──────────────────────┐                ┌──────────────────────────┐
   │  Estación de curado  │   medio        │  Harbor  (imágenes)      │
   │  · uv lock           │   físico       │  devpi   (paquetes)      │
   │  · descarga ruedas   │ ─────────────► │  Gitea   (código + CI)   │
   │  · descarga imágenes │   con          │  runners                 │
   │  · FIRMA el lote     │  manifiesto    └──────────────────────────┘
   └──────────────────────┘
```

**No hay un espejo automático.** Un proxy que sincronice PyPI hacia dentro sería una ruta
de red desde el exterior hacia Zona 1, y eso es exactamente lo que el air-gap existe para
impedir. La reposición es **por lotes, manual y con manifiesto**, igual que el corpus de
Zona 0: mismo procedimiento, misma verificación de hashes.

Quien cure el lote fuera es también quien responde por él. Un paquete que entra al
laboratorio entra porque alguien lo revisó, no porque un cron lo trajo.

---

## devpi — índice de paquetes Python

`uv.lock` fija versiones **y hashes** de los 177+ paquetes del árbol. Eso es lo que hace
viable la reposición offline: no hay que resolver nada dentro, solo descargar lo ya
decidido.

### Reponer

Fuera, con red:

```bash
make deps-lock                      # regenera uv.lock (solo se hace fuera)
uv export --format requirements-txt --all-groups > lote/requirements.txt
pip download -r lote/requirements.txt -d lote/ruedas/ --platform manylinux_2_28_x86_64 \
    --python-version 3.12 --only-binary=:all:
```

Se empaqueta el lote **con manifiesto y SHA-256 por archivo**, igual que el corpus. El
script `services/recoleccion/scripts/exportar_corpus.py` sirve tal cual: no hay razón para
tener dos mecanismos de traslado con distinto rigor.

Dentro, tras verificar el manifiesto:

```bash
devpi upload --index lab/interno lote/ruedas/*
```

### Consumir

```bash
UV_INDEX_URL=https://devpi.lab.interno/lab/interno/+simple/
UV_NO_INDEX_FALLBACK=1     # sin esto uv intenta PyPI y el job se cuelga
uv sync --frozen
```

`--frozen` es obligatorio: si alguien tocó `pyproject.toml` sin regenerar el lock, el job
debe fallar en vez de resolver por su cuenta contra lo que haya en devpi.

### El caso de `torch`

La rueda CUDA de `torch` no viene de PyPI sino del índice de NVIDIA, y pesa gigas. Se cura
aparte y se sube a devpi con su versión exacta. El `pyproject.toml` no la referencia a
propósito: meter el índice CUDA en el lock ataría el lockfile a una versión de driver
concreta.

---

## Harbor — registro de imágenes

Todas las imágenes base (`python:3.12-slim`, `mongo:7.0`, `neo4j:5.19-community`,
`qdrant`, `redis`, `minio`, `vault`) viven en Harbor. **Ninguna referencia a Docker Hub
sobrevive dentro**: un `FROM python:3.12-slim` sin prefijo de registro no resuelve.

### Reponer

```bash
# fuera
skopeo copy docker://docker.io/library/mongo:7.0 dir:lote/imagenes/mongo-7.0
# dentro, tras verificar el manifiesto
skopeo copy dir:lote/imagenes/mongo-7.0 docker://harbor.lab.interno/lab/mongo:7.0
```

Se copian **por digest, no por etiqueta**. Una etiqueta se puede mover; un digest no. En
un sistema donde el informe declara con qué se produjo el análisis, la imagen tiene que
ser la misma dentro de dos años.

### Los plugins de Neo4j

`NEO4J_PLUGINS` descarga apoc y GDS de internet al arrancar el contenedor. **En Zona 1 eso
no funciona**, y es un bloqueante de despliegue anotado en el [ADR 0003](adr/0003-neo4j-community.md).
Los plugins se hornean en una imagen propia en Harbor, y **su versión y hash entran en lo
que declara el informe**: son código que participa en el análisis.

---

## Gitea Actions

Se eligió Gitea sobre GitLab CE por peso: GitLab pide varios gigas de RAM en reposo y en
el laboratorio esa memoria compite con la GPU y con Mongo. Gitea corre en un contenedor
pequeño, y no necesitamos casi nada de lo que GitLab añade.

Los runners son máquinas del laboratorio con la imagen `lab/python:3.12-ci` — que es
`python:3.12-slim` de Harbor más `uv`, `git`, `docker` y las CA internas.

### Qué hace el pipeline

[`.gitea/workflows/ci.yml`](../.gitea/workflows/ci.yml), en este orden:

| Etapa | Qué | Bloquea |
|---|---|---|
| `guardias` | Secretos en **todo el histórico**, fronteras entre módulos, lint | Sí |
| `pruebas` | Aislamiento → custodia → frontera 0→2 → resto → cobertura crítica | Sí |
| `integracion` | Validador de `$jsonSchema` contra un Mongo real | Sí |
| `contrato` | `openapi.json` coincide con el código; se publica como artefacto | Sí |
| `imagenes` | Construye y publica en Harbor (solo en `main`) | — |

Lo barato y bloqueante va primero. Un secreto en el histórico o una frontera rota no deben
esperar veinte minutos de tests para aparecer.

Las tres suites bloqueantes corren **por separado** y en ese orden. Si el aislamiento por
expediente falla, no hace falta saber si además fallaba otra cosa: no se despliega nada.

---

## Escaneo de secretos

Sobre **todo el histórico**, no solo HEAD. Un secreto commiteado y borrado después sigue
en los objetos de git y sigue siendo recuperable por cualquiera que clone; "ya lo borramos
en el commit siguiente" no es una respuesta cuando esa credencial abre el acceso a
evidencia de casos de corrupción.

```bash
make secretos            # todo el historico
make secretos-head       # rapido, para un hook local de pre-commit
```

Por eso el `checkout` del pipeline usa `fetch-depth: 0`. Con la profundidad por defecto,
el escaneo solo vería el último commit y daría verde sobre un repositorio comprometido.

**El script no purga nada, y es deliberado.** Reescribir el histórico es irreversible e
invalida las firmas de todos los commits posteriores — que en un repositorio cuya
trazabilidad puede acabar citada en un peritaje no es un efecto secundario menor. Si
aparece algo: se reporta, se **rota la credencial primero** (que es lo urgente: una clave
expuesta sigue siendo válida aunque se borre del repositorio), y después se decide si vale
la pena reescribir.

### Estado actual

Ejecutado sobre los 431 objetos de texto del histórico completo: **sin hallazgos**.

---

## Lo que este pipeline todavía no hace

- **No escanea vulnerabilidades de dependencias.** Harbor trae Trivy y puede escanear las
  imágenes, pero la base de datos de CVE también hay que reponerla por lote, y aún no está
  el procedimiento. Es la siguiente pieza.
- **No firma las imágenes.** Cosign contra una clave del Vault del laboratorio cerraría la
  cadena: hoy Harbor garantiza que la imagen no cambió desde que se subió, pero no quién
  la subió.
- **No despliega.** El paso a producción sigue siendo manual con `make zona1-up`, y para
  un laboratorio pericial eso es lo correcto: un despliegue automático a mitad del análisis
  de un caso cambiaría las versiones declaradas en un informe en curso.
