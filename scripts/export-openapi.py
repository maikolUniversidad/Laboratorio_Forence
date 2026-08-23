#!/usr/bin/env python3
"""
Exporta el openapi.json de un servicio como artefacto versionado.

Ese fichero es el ÚNICO contrato con el repositorio del frontend
(docs/adr/0005-separacion-front-back.md). De sus operation_id salen los nombres
de las funciones del cliente TypeScript, así que no basta con generarlo: hay que
garantizar que sea estable y completo.

Por eso el script no solo exporta, también VERIFICA. Falla —y con él la CI— si
encuentra:

  * una operación sin `operation_id` explícito, o con uno autogenerado por
    FastAPI a partir del nombre de la función Python: renombrar un handler
    rompería el frontend en silencio;
  * una operación sin `response_model`, que deja al cliente generado en `any` y
    elimina la barrera que impide que un campo interno se escape a Zona 3;
  * una operación sin `tags`, que determinan cómo se agrupa el cliente.

Uso:
    python scripts/export-openapi.py case-portal
    python scripts/export-openapi.py --all --check
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "contracts"

# Servicios que exponen contrato al exterior. El resto son internos de Zona 1 y
# no publican: su superficie no la consume ningún frontend.
SERVICIOS = {
    "case-portal": {
        "ruta": RAIZ / "services" / "perito" / "case-portal",
        "modulo": "app.main",
        "consumidor": "lab-forense-frontend",
    },
}

# FastAPI, cuando no se declara operation_id, lo deriva del nombre de la función
# y la ruta: "health_health_get", "list_cases_cases_get". Ese sufijo es la señal.
SUFIJOS_AUTOGENERADOS = ("_get", "_post", "_put", "_delete", "_patch")

# Respuestas que FastAPI añade solo por tener validación de parámetros. No
# implican que el endpoint declare su propio modelo.
RESPUESTAS_AUTOMATICAS = {"422"}


def cargar_app(nombre: str):
    """
    Importa la aplicación FastAPI del servicio.

    Hacen falta DOS rutas en `sys.path`, y olvidar la segunda rompió esta puerta:

    - la del servicio, para que resuelva su paquete `app`;
    - la raíz del repositorio, para que resuelva `shared`, que es lo que el
      contenedor da gratis porque `shared/Dockerfile.python` copia `shared/` a
      `/app/shared/` con el WORKDIR en `/app`.

    Sin la segunda, el script funcionaba hasta que `case-portal` empezó a importar
    `shared.tls` en el Bloque 6 — y a partir de ahí el contrato no se podía
    generar. Es la misma clase de fallo que el resto de la migración: algo que
    solo se rompe cuando se cruza una frontera nueva.
    """
    cfg = SERVICIOS[nombre]
    for ruta in (str(RAIZ), str(cfg["ruta"])):
        if ruta not in sys.path:
            sys.path.insert(0, ruta)
    modulo = importlib.import_module(cfg["modulo"])
    return modulo.app


def verificar(spec: dict, nombre: str) -> list[str]:
    """Devuelve la lista de incumplimientos del contrato. Vacía si todo está bien."""
    fallos: list[str] = []
    vistos: dict[str, str] = {}

    for ruta, metodos in spec.get("paths", {}).items():
        for metodo, op in metodos.items():
            if metodo.upper() not in {"GET", "POST", "PUT", "DELETE", "PATCH"}:
                continue
            donde = f"{metodo.upper()} {ruta}"

            op_id = op.get("operationId")
            if not op_id:
                fallos.append(f"{donde}: sin operation_id")
            elif op_id.endswith(SUFIJOS_AUTOGENERADOS):
                fallos.append(
                    f"{donde}: operation_id '{op_id}' parece autogenerado por FastAPI. "
                    f"Declaralo a mano: si se renombra la funcion Python, cambia el "
                    f"nombre de la funcion del cliente TypeScript sin avisar."
                )
            elif op_id in vistos:
                fallos.append(f"{donde}: operation_id '{op_id}' duplicado (ya en {vistos[op_id]})")
            else:
                vistos[op_id] = donde

            if not op.get("tags"):
                fallos.append(f"{donde}: sin tags")

            codigos = set(op.get("responses", {})) - RESPUESTAS_AUTOMATICAS
            exitosas = [c for c in codigos if c.startswith("2")]
            if not exitosas:
                fallos.append(f"{donde}: sin respuesta de exito declarada")
            for codigo in exitosas:
                contenido = op["responses"][codigo].get("content", {})
                esquema = contenido.get("application/json", {}).get("schema")
                # Sin response_model, FastAPI declara un esquema vacio: {}.
                if not esquema:
                    fallos.append(
                        f"{donde}: respuesta {codigo} sin response_model "
                        f"(el cliente generado quedaria en 'any')"
                    )

    return fallos


def exportar(nombre: str, comprobar: bool) -> int:
    app = cargar_app(nombre)
    spec = app.openapi()

    fallos = verificar(spec, nombre)
    if fallos:
        print(f"\n[OPENAPI] {nombre}: {len(fallos)} incumplimiento(s) del contrato\n")
        for f in fallos:
            print(f"  - {f}")
        print("")
        return 1

    SALIDA.mkdir(exist_ok=True)
    destino = SALIDA / f"{nombre}.openapi.json"

    # sort_keys + indent fijo: sin esto, dos ejecuciones producen diffs
    # espurios y el contrato deja de ser revisable en un pull request.
    texto = json.dumps(spec, indent=2, ensure_ascii=False, sort_keys=True) + "\n"

    if comprobar:
        if not destino.exists():
            print(f"[OPENAPI] {destino.relative_to(RAIZ)} no existe. Ejecuta: make openapi")
            return 1
        if destino.read_text(encoding="utf-8") != texto:
            print(
                f"[OPENAPI] {destino.relative_to(RAIZ)} esta desactualizado respecto al codigo.\n"
                f"          El contrato con {SERVICIOS[nombre]['consumidor']} no coincide "
                f"con la API real. Ejecuta: make openapi"
            )
            return 1
        print(f"[OPENAPI] {nombre}: contrato al dia.")
        return 0

    destino.write_text(texto, encoding="utf-8")
    rutas = len(spec.get("paths", {}))
    print(f"[OPENAPI] {destino.relative_to(RAIZ)} generado - {rutas} rutas, contrato verificado.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("servicio", nargs="?", choices=sorted(SERVICIOS), help="servicio a exportar")
    p.add_argument("--all", action="store_true", help="exporta todos los servicios con contrato")
    p.add_argument(
        "--check",
        action="store_true",
        help="no escribe: falla si el contrato guardado no coincide con el codigo (para CI)",
    )
    args = p.parse_args()

    objetivos = sorted(SERVICIOS) if args.all else ([args.servicio] if args.servicio else [])
    if not objetivos:
        p.error("indica un servicio o usa --all")

    return max(exportar(s, args.check) for s in objetivos)


if __name__ == "__main__":
    raise SystemExit(main())
