"""
Configuración común de la suite.

Pone la raíz del repositorio en `sys.path` para que `shared/` sea importable
igual que lo es dentro del contenedor, donde `shared/Dockerfile.python` la copia
a `/app/shared/` y el WORKDIR es `/app`.
"""
from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
