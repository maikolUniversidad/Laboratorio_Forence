"""
Cola de trabajo del laboratorio: ARQ sobre Redis (ADR 0007).

Un caso tarda HORAS -ingesta, parseo, embeddings sobre GPU, correlacion- y la API no
puede sostener eso en una peticion HTTP. Encola, devuelve identificador, y el worker
trabaja.

    from shared.tareas import Etapa, TareaConCheckpoints

Lo que este paquete anade sobre ARQ pelado son las dos cosas que el ADR 0007 exige y
que ARQ no da de fabrica: reanudacion por checkpoints tras un corte de energia, y
registro auditable de que se ejecuto, cuando, y con que version de modelo y de KB.
"""
from .checkpoint import (
    AlmacenDeProgreso,
    EstadoTarea,
    Etapa,
    RegistroAuditable,
    TareaConCheckpoints,
)

__all__ = [
    "Etapa", "EstadoTarea", "TareaConCheckpoints",
    "AlmacenDeProgreso", "RegistroAuditable",
]
