"""
Capa de acceso a datos del laboratorio.

    from shared.datos import ExpedienteId, RepositorioEvidencia, RepositorioCorpus

Dos clases base porque hay dos espacios de datos (ver docs/modelo-datos.md):
`RepositorioEvidencia` exige expediente en toda operacion; `RepositorioCorpus` no lo
acepta, porque el corpus publico es case-agnostic.

El cruce entre expedientes NO se reexporta aqui: vive en `shared.datos.multicaso` y hay
que importarlo por su nombre, para que quien lo use se vea en el diff.
"""
from .expediente import ExpedienteId
from .repositorio import (
    CAMPO_EXPEDIENTE,
    FiltroInvalido,
    RepositorioCorpus,
    RepositorioEvidencia,
)

__all__ = [
    "ExpedienteId",
    "RepositorioEvidencia",
    "RepositorioCorpus",
    "FiltroInvalido",
    "CAMPO_EXPEDIENTE",
]
