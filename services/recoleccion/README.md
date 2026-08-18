# recoleccion — Zona 0

Raspa fuentes públicas colombianas y exporta un corpus validado y hasheado hacia Zona 2.

**Es el único desplegable del sistema con salida a internet.** Nada de este directorio
puede acabar ejecutándose en Zona 1.

## Qué es este corpus, y qué no es

Es **base de conocimiento**: la línea base contra la que se comparan los hallazgos.
Registros de contratación de SECOP, hallazgos de la Contraloría, inversión pública,
regalías, presupuesto, censo electoral.

**No es evidencia.** La evidencia entra al laboratorio por Cellebrite, con su propia
cadena de custodia (UFDR). Este corpus es el trasfondo documental público contra el que
esa evidencia se correlaciona.

Esa distinción tiene una consecuencia de diseño: **el corpus no lleva `expediente_id`**.
Es *case-agnostic* por naturaleza — se raspa una vez y sirve a N expedientes. El vínculo
con un expediente concreto se crea en la ingesta de Zona 1, y es ahí donde vive el
aislamiento.

Que no sea evidencia no lo hace menos crítico: un registro alterado aquí produce una
alerta que cita un contrato que no existe, o silencia una que sí. Y como alimenta el RAG,
un corpus envenenado da recuperación envenenada.

## Fuentes

| Fuente | Acceso | Volumen declarado |
|---|---|---|
| datos.gov.co | **Selenium** + REST | ~2.000 datasets |
| SECOP I/II | REST (Socrata) | ~8,7M registros |
| SUIFP | REST (Socrata) | ~3M |
| SGR (regalías) | REST (Socrata) | ~600K |
| CUIPO/PGN | REST (Socrata) | ~800K |
| Contraloría | REST (Socrata) | ~200K |
| Registraduría | REST | ~500K |

**Solo `datos_gov` usa Selenium.** Los otros seis hablan REST. Por eso hay dos imágenes.

## Verificación TLS: no se desactiva

`app/red.py` es el **único** sitio por el que sale tráfico. Devuelve sesiones con
verificación activa y no expone forma de apagarla.

Antes, los siete scrapers hacían `self.session.verify = False`, y el vectorizador y tres
scripts parcheaban `ssl` y `httpx` globalmente antes de cualquier import — de modo que
todo lo cargado después heredaba conexiones sin verificar, incluido el módulo que calcula
los hashes. El comentario original explicaba la causa: *"Hyper-V sin CA chains"*. Era un
apaño de una máquina de desarrollo sin certificados raíz, y la imagen no instalaba
`ca-certificates`. Ahora sí.

**Si un portal del Estado tiene la cadena rota** —pasa—, se **amplía** el almacén de
confianza, no se desactiva:

```bash
export RECOLECCION_CA_EXTRA=/ruta/ca-del-portal.pem
```

La excepción queda registrada y **viaja en el manifiesto de exportación**: quien reciba el
corpus en Zona 2 ve bajo qué condiciones de confianza se recolectó. Una excepción anotada
es auditable; `verify=False` no.

Y lo que el hash no cubre: el SHA-256 demuestra que el fichero no cambió *después* de
recolectarlo. Que viniera de SECOP y no de alguien que interceptó la conexión lo garantiza
la verificación TLS, y solo ella.

## La frontera 0 → 2

Mover el corpus **no es un `scp`**. Es un punto de custodia:

```bash
make recoleccion-exportar DESTINO=/mnt/traslado ETIQUETA=corpus-2026-08-17
```

Produce un paquete con `manifiesto.json` (SHA-256 por archivo, conteos de la base,
condiciones de confianza) y `manifiesto.sha256`. Al otro lado, antes de sacar nada de
cuarentena:

```bash
make recoleccion-verificar PAQUETE=/mnt/traslado/corpus-2026-08-17
```

Detecta fichero alterado, ausente, **no declarado** —alguien metió algo en el paquete
después de sellarlo— y manifiesto manipulado. Si algo no cuadra, el corpus no entra.

> **Anota el hash del manifiesto por fuera del medio de traslado.** Si viaja solo dentro
> del disco, quien pueda alterar el corpus puede alterar también el manifiesto y su hash.

## Privilegios del contenedor

Dos objetivos de build, y la separación **es** la reducción de privilegios:

| Objetivo | Para | Navegador |
|---|---|---|
| `base` | Seis scrapers REST | No |
| `con-navegador` | Solo `datos_gov` | Chromium |

Ambos: usuario sin privilegios, `capabilities: drop ALL`, `readOnlyRootFilesystem`,
`seccompProfile: RuntimeDefault`.

**Qué se quitó y por qué se podía quitar.** El compose original pedía `cap_add: SYS_ADMIN`
y `shm_size: 2gb` "por Chrome" — pero su Dockerfile no instalaba Chrome, usaba un
`requirements` sin Selenium y fijaba `SELENIUM_DISPONIBLE=0`. Privilegio de más y
capacidad de menos a la vez.

- `SYS_ADMIN` se pedía para el sandbox de Chromium, que necesita *user namespaces*. Se
  desactiva el sandbox (`--no-sandbox`) y el aislamiento lo pone el contenedor, que aquí
  es más fuerte: acota las syscalls del proceso entero, no solo del renderizador. Chromium
  procesa HTML de portales públicos del Estado, no contenido arbitrario.
- `shm_size: 2gb` no hace falta con `--disable-dev-shm-usage`: Chromium usa `/tmp` en vez
  de `/dev/shm`. Algo más lento, y da igual — raspamos HTML, no renderizamos vídeo.

## Los scripts, y el criterio

`scripts/` contiene lo que antes eran ficheros sueltos en la raíz del recolector. El
criterio para decidir dónde iba cada uno:

**Operación deliberada que alguien invoca** → comando del Makefile, código en `scripts/`.
Son `extraer.py`, `vectorizar.py`, `descargar_documentos.py`, `extraccion_completa.py` y
el nuevo `exportar_corpus.py`.

**Proceso de larga duración** → eso no es un script, es un *worker*.
`vectorizar_continuo.py` se conserva funcionando, pero está marcado para convertirse en
tarea ARQ con checkpoints en el Bloque 7. Un bucle infinito lanzado a mano no sobrevive a
un corte de energía ni deja registro auditable de qué procesó.

**Lanzador de una máquina de desarrollo concreta** → no pertenece al desplegable.
`instalar.bat`, `iniciar.bat` y `extraccion_secuencial.ps1` no se trajeron: creaban un
`venv`, instalaban dependencias y montaban directorios, todo lo cual hacen ahora el
`Dockerfile` y `make deps-sync`. El `.ps1` además tenía todas sus rutas fijadas a
`C:\Users\MAIKOL\...`, que no es ni el usuario actual. Siguen en el ZIP original.

**Muerto** → `get_db_total.py` era una consulta de nueve líneas contra esa misma ruta
absoluta. No se trajo.

Se corrigieron además tres rutas absolutas a `C:\Users\MAIKOL\...` que quedaban dentro de
`descargar_documentos.py` y `vectorizar_continuo.py`: ahora leen `DB_PATH` y `DOCS_DIR`
del entorno, como el resto.

## Deuda conocida

- **`docling` no está declarado** en ningún `requirements`, pero se importa en cinco
  sitios. El import está protegido y degrada en silencio a `chunker_basico`, así que el
  vectorizador Docling **no puede ejecutarse hoy**. Declarado en el grupo `docling` de
  `pyproject.toml`, pendiente de decidir dónde vive.
- **La vectorización no debería estar en Zona 0.** Hacerla aquí implica que los vectores
  cruzan la frontera y que la versión del modelo de embeddings queda repartida entre dos
  zonas, lo que rompe la trazabilidad de reproducibilidad. Lo natural es que viva en el
  `gpu-worker` de Zona 1. Por eso `k8s/zona0/` fija `requests.nvidia.com/gpu: "0"`.
- **SQLite** sigue siendo el almacén. Migra a MongoDB en el Bloque 6.
- **APScheduler** para las programaciones. Se sustituye por ARQ en el Bloque 7.
