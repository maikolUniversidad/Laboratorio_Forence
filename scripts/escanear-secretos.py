#!/usr/bin/env python3
"""
Escanea secretos en **todo el histórico**, no solo en HEAD.

Mirar solo el estado actual no sirve: un secreto commiteado y borrado después sigue en
los objetos de git, y sigue siendo recuperable por cualquiera que clone. En un sistema
donde las credenciales abren el acceso a evidencia de casos de corrupción, "ya lo
borramos en el commit siguiente" no es una respuesta.

**Este script no purga nada.** Reescribir el histórico es destructivo e irreversible, y
además invalida las firmas de todos los commits posteriores — que en un repositorio cuya
trazabilidad puede acabar citada en un peritaje no es un efecto secundario menor. Si
encuentra algo, lo reporta y se decide qué hacer.

Uso:
    python scripts/escanear-secretos.py                # todo el historico
    python scripts/escanear-secretos.py --solo-head    # rapido, para el hook local
    python scripts/escanear-secretos.py --json         # salida para CI
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from collections import defaultdict

# Partes del patrón de asignación sospechosa, nombradas para no pasar de 100
# columnas. Un patrón partido a ciegas se vuelve ilegible, y estos hay que poder
# auditarlos: son la definición de qué cuenta como secreto en este repositorio.
_CLAVES = rb"(?i)\b(?:password|passwd|secret|api[_-]?key|token|private[_-]?key)"
_VALOR = rb"\s*[:=]\s*['\"][^'\"\n]{8,}['\"]"
_JWT = rb"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
_PRIVADA = rb"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"

# (nombre, patrón, ¿es hallazgo firme o requiere revisión humana?)
PATRONES: list[tuple[str, re.Pattern, bool]] = [
    ("clave privada", re.compile(_PRIVADA), True),
    ("clave AWS", re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), True),
    ("token GitHub", re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), True),
    ("token Slack", re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), True),
    ("token Vault", re.compile(rb"\b[shb]\.[A-Za-z0-9]{24,}\b"), False),
    ("contrasena en URL", re.compile(rb"[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s/@]{4,}@"), True),
    ("clave privada PKCS8 cifrada", re.compile(rb"-----BEGIN ENCRYPTED PRIVATE KEY-----"), True),
    ("JWT firmado", re.compile(_JWT), False),
    ("asignacion sospechosa", re.compile(_CLAVES + _VALOR), False),
]

# Valores que aparecen a propósito y no son secretos: placeholders, ejemplos y el
# literal que este mismo repositorio documenta como defecto ya corregido.
BENIGNOS = re.compile(
    rb"(?i)(CAMBIAR|CHANGE[_-]?ME|EJEMPLO|EXAMPLE|PLACEHOLDER|TU[_-]|YOUR[_-]|"
    rb"xxx+|\*{4,}|<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|"
    rb"dev-secret-change-in-production)"
)

# Rutas que no se escanean: binarios y dependencias de terceros.
#
# Este mismo fichero va en la lista: contiene los patrones que busca, así que se
# detecta a sí mismo. Es el caso clásico del detector que denuncia su propia
# definición, y excluirlo es la solución estándar — la alternativa sería ofuscar
# los patrones, que los volvería ilegibles justo donde hay que poder auditarlos.
IGNORAR_RUTA = re.compile(
    r"(?:^|/)(?:\.git/|node_modules/|__pycache__/|\.venv/|dist/|build/)|"
    r"(?:^|/)escanear-secretos\.py$|"
    r"\.(?:png|jpg|jpeg|gif|pdf|zip|gz|whl|so|dll|pyc|woff2?|ico|lock)$"
)


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, errors="replace",
    ).stdout


def entropia(dato: bytes) -> float:
    """Shannon. Un secreto real suele pasar de 4.5; una frase en español no."""
    if not dato:
        return 0.0
    cuentas = defaultdict(int)
    for b in dato:
        cuentas[b] += 1
    n = len(dato)
    return -sum((c / n) * math.log2(c / n) for c in cuentas.values())


def revisar(contenido: bytes, ruta: str) -> list[tuple[str, str, bool]]:
    hallazgos = []
    for nombre, patron, firme in PATRONES:
        for m in patron.finditer(contenido):
            fragmento = m.group(0)
            if BENIGNOS.search(fragmento):
                continue
            # Un fichero de ejemplo con una asignacion vacia no es un secreto.
            if ruta.endswith((".example", ".sample", ".template")) and not firme:
                continue
            recorte = fragmento[:60].decode("utf-8", "replace")
            hallazgos.append((nombre, recorte, firme))
    return hallazgos


def blobs_del_historico():
    """Cada (sha, ruta) que ha existido alguna vez en el repositorio."""
    salida = _git("rev-list", "--objects", "--all")
    for linea in salida.splitlines():
        partes = linea.split(" ", 1)
        if len(partes) == 2 and partes[1].strip():
            yield partes[0], partes[1].strip()


def blobs_de_head():
    for ruta in _git("ls-files").splitlines():
        if ruta.strip():
            yield None, ruta.strip()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--solo-head", action="store_true", help="solo el estado actual (rapido)")
    p.add_argument("--json", action="store_true", help="salida estructurada para CI")
    args = p.parse_args()

    fuente = blobs_de_head() if args.solo_head else blobs_del_historico()
    ambito = "HEAD" if args.solo_head else "todo el historico"

    firmes: list[dict] = []
    revisar_a_mano: list[dict] = []
    revisados = 0

    for sha, ruta in fuente:
        if IGNORAR_RUTA.search(ruta):
            continue
        contenido = subprocess.run(
            ["git", "cat-file", "-p", sha or f"HEAD:{ruta}"],
            capture_output=True,
        ).stdout
        if not contenido or b"\0" in contenido[:8000]:
            continue
        revisados += 1

        for nombre, recorte, firme in revisar(contenido, ruta):
            entrada = {"tipo": nombre, "ruta": ruta, "objeto": sha, "recorte": recorte}
            (firmes if firme else revisar_a_mano).append(entrada)

    # ── Ficheros que nunca debieron entrar, por nombre ───────────────────────
    peligrosos = re.compile(r"(?:^|/)(?:\.env$|\.env\.(?!.*example)|secrets?/|"
                            r"[^/]*\.(?:key|pem|p12|pfx|jks)$|vault-init-output\.json$)")
    rutas_vistas = set()
    for sha, ruta in (blobs_de_head() if args.solo_head else blobs_del_historico()):
        if peligrosos.search(ruta) and ruta not in rutas_vistas:
            rutas_vistas.add(ruta)
            firmes.append({"tipo": "fichero que no debe versionarse",
                           "ruta": ruta, "objeto": sha, "recorte": ""})

    if args.json:
        print(json.dumps({"ambito": ambito, "revisados": revisados,
                          "firmes": firmes, "revisar": revisar_a_mano}, indent=2))
        return 1 if firmes else 0

    print(f"[SECRETOS] Ambito: {ambito}. {revisados} objetos de texto revisados.\n")

    if firmes:
        print(f"HALLAZGOS FIRMES ({len(firmes)}):")
        for h in firmes:
            print(f"  ! {h['tipo']:<32} {h['ruta']}")
            if h["recorte"]:
                print(f"      {h['recorte']}")
        print()
    if revisar_a_mano:
        print(f"REQUIEREN REVISION HUMANA ({len(revisar_a_mano)}):")
        for h in revisar_a_mano[:40]:
            print(f"  ? {h['tipo']:<32} {h['ruta']}")
            print(f"      {h['recorte']}")
        if len(revisar_a_mano) > 40:
            print(f"  ... y {len(revisar_a_mano) - 40} mas")
        print()

    if not firmes and not revisar_a_mano:
        print("Sin hallazgos.")
        return 0

    print("Este script NO purga nada. Reescribir el historico es irreversible e")
    print("invalida las firmas de todos los commits posteriores. Decidir antes de actuar.")
    return 1 if firmes else 0


if __name__ == "__main__":
    sys.exit(main())
