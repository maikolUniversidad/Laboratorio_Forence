# Percona Server for MongoDB — evaluación

> **Evaluación, no decisión.** Nada de esto está implementado ni adoptado. El despliegue
> actual usa MongoDB Community (`k8s/zona1/infra/mongodb.yml`).

## El problema que intentaría resolver

**MongoDB Community no tiene auditoría nativa.** El *audit log* del motor —qué usuario
ejecutó qué operación contra qué colección— es exclusivo de Enterprise Advanced.

Eso importa aquí más que en otros sistemas. El [ADR 0009](adr/0009-modelo-de-acceso-zona3.md)
establece que en un laboratorio forense **quién miró qué es parte de la cadena de
custodia**, no telemetría de producto. Hoy esa bitácora la lleva el módulo `audit` **en la
aplicación**, y eso tiene un límite honesto: audita lo que pasa por la aplicación. No
audita a quien se conecte directamente al motor con credenciales válidas —un administrador
de base de datos, o alguien que las haya obtenido.

Es la diferencia entre *"la aplicación registra lo que hace"* y *"el motor registra todo lo
que le ocurre"*. En un contrainterrogatorio, la segunda es notablemente más difícil de
rebatir.

Es además el tercer caso del mismo patrón que ya nos ha mordido dos veces: Neo4j
Enterprise, `$vectorSearch` de Atlas, y ahora la auditoría de MongoDB. Las tres son
funciones de custodia o seguridad que la edición abierta no trae.

## Qué es Percona Server for MongoDB

Un *fork* de MongoDB Community mantenido por Percona, compatible a nivel de protocolo y de
formato de datos, que incorpora bajo licencia abierta varias funciones que MongoDB reserva
a Enterprise.

## Qué aportaría

| Función | En Community | En Percona |
|---|---|---|
| **Auditoría del motor** | No | **Sí**, con filtrado por usuario, base y operación |
| Cifrado en reposo | No | Sí, con integración a gestores de claves externos |
| `HotBackup` | No | Sí — respaldo consistente sin parar la instancia |
| Perfilado avanzado de consultas | Limitado | Ampliado |
| LDAP / Kerberos | No | Sí |

Las dos primeras filas son las que interesan. La tercera resuelve, en Mongo, el mismo
problema que ya tenemos anotado en Neo4j Community: **sin respaldo en caliente hay que
programar ventana de parada**, y en un laboratorio con análisis de horas eso es fricción
real.

## Qué implicaría adoptarlo

**Compatibilidad.** Es reemplazo directo a nivel de protocolo y de datos: PyMongo, los
repositorios de `shared/datos/` y el script de migración no cambiarían. La sustitución
sería de imagen de contenedor y configuración.

**Licencia.** Percona Server for MongoDB se distribuye bajo **SSPL**, la misma licencia
que MongoDB Community. Eso quiere decir que **no resuelve ninguna objeción de licencia** —
solo añade funciones. Nuestro uso (servicio interno, no ofrecer la base como servicio a
terceros) encaja igual con una y con otra, pero conviene que lo confirme quien lleve la
parte jurídica, igual que con Neo4j.

**Volumen de auditoría.** Auditar en el motor sobre un corpus de ~14M registros genera
mucho más log que auditar en la aplicación. Hay que dimensionar retención y almacenamiento
WORM antes de activarlo, y decidir **qué se audita**: auditar toda lectura del corpus
público sería ruido; auditar toda lectura del espacio de evidencia es exactamente lo que
queremos.

**Dependencia de proveedor.** Se cambia el ritmo de publicación de MongoDB Inc. por el de
Percona, que históricamente va algo por detrás en versiones. En air-gap, donde las
actualizaciones ya son manuales y planificadas, el retraso pesa menos que en un servicio
en la nube. Pero es una dependencia nueva que hay que mirroreat en Harbor.

**Duplicidad con la auditoría de aplicación.** La del motor **no sustituye** a la del
módulo `audit`: esa registra intención y contexto de negocio —qué perito consultó qué
alerta desde qué dispositivo—, que el motor no puede saber. Serían dos bitácoras
complementarias, y hay que decidir cómo se concilian sin duplicar el registro de custodia.

## Recomendación

**Adoptarlo, pero no ahora.** El argumento a favor es sólido —auditoría de motor y respaldo
en caliente son ambos de custodia, no de comodidad— y el coste de migración es bajo mientras
no haya datos: hoy MongoDB ni siquiera está desplegado.

Aun así, propongo esperar a dos cosas:

1. **Que el modelo de datos esté asentado** tras el Bloque 7. Cambiar de motor y de
   estructura a la vez hace imposible atribuir un problema a uno de los dos.
2. **Que la auditoría de aplicación esté completa.** Es la que registra intención, y hace
   falta con Percona o sin él. Montar primero la del motor invitaría a considerarla
   suficiente, y no lo es.

Momento natural: **después del Bloque 7**, junto con la decisión de retención de auditoría
que quedó abierta en el modelo de datos. Si se adopta, va con su propio ADR.

Y una alternativa más barata que conviene tener presente: gran parte del beneficio de
respaldo en caliente se obtiene con **snapshots del volumen a nivel de almacenamiento**, si
la cabina lo permite. Eso no da auditoría, pero sí quita la ventana de parada — que es la
mitad urgente del problema.
