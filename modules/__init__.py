"""
Los dieciseis modulos de `lab-core`.

Cada modulo tiene frontera dura: expone el contrato de `modules/contratos.py` y nada
mas. Ningun modulo importa las tripas de otro -CI lo verifica con
`scripts/verificar-fronteras.py`- y por eso cualquiera puede extraerse a su propio
proceso el dia que demuestre necesitar escalado propio, sin reescribir a sus
consumidores (ADR 0004).

Se resuelven por nombre con `modules.registro.obtener()`. NO se importan directamente
entre si: importar `modules.pipeline.correlation` desde otro modulo salta la frontera
y rompe el build.
"""
from .contratos import ModuloDeCaso, ModuloNoImplementado, ResultadoModulo
from .registro import CATALOGO, ModuloDesconocido, obtener, verificar_catalogo

__all__ = [
    "ModuloDeCaso", "ModuloNoImplementado", "ResultadoModulo",
    "CATALOGO", "ModuloDesconocido", "obtener", "verificar_catalogo",
]
