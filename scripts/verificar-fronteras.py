#!/usr/bin/env python3
"""
Verifica que ningún módulo importe las tripas de otro.

Es lo que sostiene el [ADR 0004](../docs/adr/0004-granularidad-despliegue.md). La
promesa de ese ADR es que cualquier módulo puede extraerse a su propio repositorio el día
que demuestre necesitar escalado propio, con `make split-repo`. Esa promesa **solo se
cumple si las fronteras se respetan desde el principio**: sin verificación automática, los
módulos se enredan en seis meses y la extracción deja de ser viable.

Reglas:

1. Un módulo **no importa otro módulo**. Se resuelven por nombre con
   `modules.registro.obtener()`, que es lo que permite sustituir una llamada en proceso
   por una llamada de red el día de la extracción sin tocar al consumidor.
2. Un módulo **sí puede importar `shared/`**. Es código transversal por diseño y viaja
   con el módulo cuando se extraiga.
3. Un módulo **no importa `services/`**. Esa es la estructura vieja, en migración.

Uso:
    python scripts/verificar-fronteras.py          # falla si hay violaciones
    python scripts/verificar-fronteras.py --listar # muestra el mapa de imports
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
MODULOS = RAIZ / "modules"

PERMITIDOS = ("shared", "modules.contratos", "modules.registro")


def _modulo_de(ruta: Path) -> str:
    """`modules/pipeline/correlation/x.py` → `pipeline.correlation`."""
    partes = ruta.relative_to(MODULOS).parts
    return ".".join(partes[:2]) if len(partes) > 2 else ".".join(partes[:1])


def _imports(ruta: Path) -> list[tuple[int, str]]:
    try:
        arbol = ast.parse(ruta.read_text(encoding="utf-8"), filename=str(ruta))
    except SyntaxError as err:
        return [(err.lineno or 0, f"<error de sintaxis: {err.msg}>")]

    encontrados: list[tuple[int, str]] = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            encontrados += [(nodo.lineno, a.name) for a in nodo.names]
        elif isinstance(nodo, ast.ImportFrom):
            # Los imports relativos se quedan dentro del propio modulo por
            # construccion: `from .x import y` no puede salir de su paquete.
            if nodo.level == 0 and nodo.module:
                encontrados.append((nodo.lineno, nodo.module))
    return encontrados


def verificar(listar: bool = False) -> int:
    if not MODULOS.exists():
        print(f"No existe {MODULOS}")
        return 1

    violaciones: list[str] = []
    mapa: dict[str, set[str]] = {}

    for ruta in sorted(MODULOS.rglob("*.py")):
        propio = _modulo_de(ruta)
        rel = ruta.relative_to(RAIZ).as_posix()

        for linea, importado in _imports(ruta):
            if importado.startswith(PERMITIDOS):
                continue

            if importado.startswith("services."):
                violaciones.append(
                    f"{rel}:{linea}: importa '{importado}'. `services/` es la estructura "
                    f"vieja, en migracion: un modulo no puede depender de ella."
                )
                continue

            if importado.startswith("modules."):
                otro = ".".join(importado.split(".")[1:3])
                if otro and otro != propio:
                    mapa.setdefault(propio, set()).add(otro)
                    violaciones.append(
                        f"{rel}:{linea}: el modulo '{propio}' importa '{importado}'. "
                        f"Los modulos se resuelven por nombre con "
                        f"modules.registro.obtener('...'), no por import: si se importan "
                        f"entre si, ninguno se puede extraer despues."
                    )

    if listar:
        print("Mapa de dependencias entre modulos:")
        if not mapa:
            print("  (ninguna: todos se resuelven por el registro)")
        for origen, destinos in sorted(mapa.items()):
            print(f"  {origen} -> {', '.join(sorted(destinos))}")
        print()

    n = len(list(MODULOS.rglob("*.py")))
    if violaciones:
        print(f"[FRONTERAS] {len(violaciones)} violacion(es) sobre {n} ficheros:\n")
        for v in violaciones:
            print(f"  - {v}")
        print("\n[FRONTERAS] La promesa del ADR 0004 -que cualquier modulo se puede")
        print("[FRONTERAS] extraer con make split-repo- no se sostiene con estas.")
        return 1

    print(f"[FRONTERAS] OK: {n} ficheros, ninguna frontera cruzada.")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--listar", action="store_true", help="muestra el mapa de imports")
    sys.exit(verificar(p.parse_args().listar))
