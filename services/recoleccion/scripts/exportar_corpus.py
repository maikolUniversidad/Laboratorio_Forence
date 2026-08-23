#!/usr/bin/env python3
"""
Frontera de exportación 0 → 2: empaqueta el corpus con manifiesto y hashes.

**Esto no es un `scp`.** Es un punto de custodia. Lo que sale de Zona 0 cruza a un
medio físico cifrado, pasa por cuarentena y solo entonces entra al laboratorio.
Un corpus que llegue sin manifiesto válido no entra.

El corpus de Zona 0 **no es evidencia** —la evidencia entra al laboratorio por
Cellebrite, con su propia cadena de custodia— pero sí es **la línea base contra
la que se compara**: registros de SECOP, hallazgos de la Contraloría, censo
electoral. Un dato alterado aquí produce una alerta que cita un contrato que no
existe, o silencia una que sí. Por eso se trata con el mismo rigor.

Qué garantiza el manifiesto, y qué no:

- **SHA-256 por archivo** demuestra que el paquete no cambió entre Zona 0 y
  Zona 1. Es integridad en tránsito.
- **NO demuestra procedencia.** Que un fichero venga de SECOP y no de alguien que
  interceptó la conexión lo garantiza la verificación TLS en el momento de
  recolectar (ver `app/red.py`), no el hash. Por eso el manifiesto declara
  explícitamente bajo qué condiciones de confianza se recolectó cada fuente: si
  alguna usó un almacén ampliado, consta.
- **Hash del propio manifiesto**, para que la lista de hashes tampoco pueda
  alterarse en silencio.

Uso:
    python scripts/exportar_corpus.py --destino /mnt/traslado
    python scripts/exportar_corpus.py --destino /mnt/traslado --fuente secop
    python scripts/exportar_corpus.py --verificar /mnt/traslado/corpus-20260817
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

BLOQUE = 1024 * 1024  # 1 MiB: los volcados de SECOP no caben en memoria

VERSION_MANIFIESTO = "1.0"
NOMBRE_MANIFIESTO = "manifiesto.json"
NOMBRE_HASH_MANIFIESTO = "manifiesto.sha256"


def sha256_fichero(ruta: Path) -> str:
    """SHA-256 leyendo por bloques: un solo dataset puede pesar decenas de GB."""
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        while bloque := f.read(BLOQUE):
            h.update(bloque)
    return h.hexdigest()


def _condiciones_de_confianza() -> dict:
    """
    Bajo qué condiciones TLS se recolectó.

    Se importa perezosamente para que el script pueda verificar un paquete sin
    tener el paquete `app` instalado — la verificación corre al otro lado de la
    frontera, donde solo hay el corpus.
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from app.red import CA_EXTRA, excepciones_tls

        return {
            "verificacion_tls": "activa",
            "almacen_ampliado": bool(CA_EXTRA),
            "fuentes_con_excepcion": dict(excepciones_tls),
        }
    except Exception as err:  # noqa: BLE001
        # No se silencia: si no podemos declarar en qué condiciones se recolectó,
        # el manifiesto lo dice en vez de omitirlo.
        return {"verificacion_tls": "indeterminada", "motivo": str(err)}


def _inventario_base(db: Path) -> dict:
    """Conteos de la base, para que el otro lado pueda cuadrar lo que recibe."""
    if not db.exists():
        return {"presente": False}
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        tablas = ["fuentes", "datasets", "registros_detalle", "archivos_adjuntos",
                  "chunks_vectores", "logs_extraccion", "programaciones"]
        conteos = {}
        for t in tablas:
            try:
                conteos[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.Error:
                conteos[t] = None
        return {"presente": True, "conteos": conteos}
    finally:
        conn.close()


def exportar(origen: Path, destino: Path, etiqueta: str, fuente: str | None) -> int:
    paquete = destino / etiqueta
    if paquete.exists():
        print(f"[EXPORT] {paquete} ya existe. Un paquete de custodia no se sobrescribe.")
        return 1
    paquete.mkdir(parents=True)

    ficheros: list[dict] = []
    total_bytes = 0

    for ruta in sorted(origen.rglob("*")):
        if not ruta.is_file():
            continue
        rel = ruta.relative_to(origen)
        if fuente and fuente not in rel.parts:
            continue

        destino_fichero = paquete / rel
        destino_fichero.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ruta, destino_fichero)

        # El hash se calcula sobre la COPIA ya escrita en destino, no sobre el
        # origen: así cubre también un fallo de copia, que es justo lo que la
        # verificación al otro lado tiene que poder detectar.
        digest = sha256_fichero(destino_fichero)
        tam = destino_fichero.stat().st_size
        total_bytes += tam
        ficheros.append({
            "ruta": rel.as_posix(),
            "sha256": digest,
            "bytes": tam,
        })
        print(f"  + {rel.as_posix()}  {digest[:16]}…  {tam:,} B")

    manifiesto = {
        "version_manifiesto": VERSION_MANIFIESTO,
        "etiqueta": etiqueta,
        "zona_origen": 0,
        "zona_destino": 2,
        "naturaleza": "corpus-publico",
        # Explícito para que nadie lo confunda río abajo: esto es base de
        # conocimiento, no evidencia. La evidencia llega por Cellebrite.
        "es_evidencia": False,
        "filtro_fuente": fuente,
        "condiciones_recoleccion": _condiciones_de_confianza(),
        "inventario_base": _inventario_base(origen / "extraccion_lab.db"),
        "total_ficheros": len(ficheros),
        "total_bytes": total_bytes,
        "ficheros": ficheros,
    }

    ruta_manifiesto = paquete / NOMBRE_MANIFIESTO
    # sort_keys y separadores fijos: el hash del manifiesto tiene que ser
    # reproducible byte a byte, o la verificación del otro lado no vale nada.
    ruta_manifiesto.write_text(
        json.dumps(manifiesto, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    hash_manifiesto = sha256_fichero(ruta_manifiesto)
    (paquete / NOMBRE_HASH_MANIFIESTO).write_text(
        f"{hash_manifiesto}  {NOMBRE_MANIFIESTO}\n", encoding="utf-8"
    )

    print(f"\n[EXPORT] {len(ficheros)} ficheros, {total_bytes:,} bytes")
    print(f"[EXPORT] Paquete:    {paquete}")
    print(f"[EXPORT] Manifiesto: {hash_manifiesto}")
    print("\n[EXPORT] Anota ese hash del manifiesto POR FUERA del medio de traslado.")
    print("[EXPORT] Si viaja solo dentro del disco, quien pueda alterar el corpus")
    print("[EXPORT] puede alterar tambien el manifiesto y su hash.")
    return 0


def verificar(paquete: Path) -> int:
    """Se ejecuta en Zona 2, antes de que el corpus salga de cuarentena."""
    ruta_manifiesto = paquete / NOMBRE_MANIFIESTO
    ruta_hash = paquete / NOMBRE_HASH_MANIFIESTO

    if not ruta_manifiesto.exists() or not ruta_hash.exists():
        print(f"[VERIFY] FALLO: falta {NOMBRE_MANIFIESTO} o {NOMBRE_HASH_MANIFIESTO}.")
        print("[VERIFY] Un corpus sin manifiesto valido no entra al laboratorio.")
        return 1

    esperado = ruta_hash.read_text(encoding="utf-8").split()[0]
    real = sha256_fichero(ruta_manifiesto)
    if esperado != real:
        print(f"[VERIFY] FALLO: el manifiesto fue alterado.\n  esperado {esperado}\n  real     {real}")
        return 1
    print(f"[VERIFY] Manifiesto integro: {real}")

    manifiesto = json.loads(ruta_manifiesto.read_text(encoding="utf-8"))

    condiciones = manifiesto.get("condiciones_recoleccion", {})
    if condiciones.get("verificacion_tls") != "activa":
        print(f"[VERIFY] AVISO: condiciones de recoleccion = {condiciones}")
    if condiciones.get("fuentes_con_excepcion"):
        print(f"[VERIFY] AVISO: recolectado con almacen ampliado en "
              f"{list(condiciones['fuentes_con_excepcion'])}")

    fallos, faltantes = [], []
    for entrada in manifiesto["ficheros"]:
        ruta = paquete / entrada["ruta"]
        if not ruta.exists():
            faltantes.append(entrada["ruta"])
            continue
        if sha256_fichero(ruta) != entrada["sha256"]:
            fallos.append(entrada["ruta"])

    # Un fichero de más es tan sospechoso como uno de menos: alguien metió algo
    # en el paquete después de sellarlo.
    declarados = {e["ruta"] for e in manifiesto["ficheros"]}
    reservados = {NOMBRE_MANIFIESTO, NOMBRE_HASH_MANIFIESTO}
    presentes = {
        p.relative_to(paquete).as_posix()
        for p in paquete.rglob("*") if p.is_file()
    } - reservados
    intrusos = sorted(presentes - declarados)

    total = len(manifiesto["ficheros"])
    if fallos or faltantes or intrusos:
        print(f"\n[VERIFY] FALLO sobre {total} ficheros declarados:")
        for f in faltantes:
            print(f"  FALTA     {f}")
        for f in fallos:
            print(f"  ALTERADO  {f}")
        for f in intrusos:
            print(f"  NO DECLARADO  {f}")
        print("\n[VERIFY] El corpus NO entra al laboratorio.")
        return 1

    print(f"[VERIFY] {total} ficheros verificados. Integridad correcta.")
    print("[VERIFY] El corpus puede salir de cuarentena.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--origen", default=os.getenv("CORPUS_DIR", "data"),
                   help="directorio del corpus recolectado (por defecto: data/)")
    p.add_argument("--destino", help="donde escribir el paquete de traslado")
    p.add_argument("--etiqueta", help="nombre del paquete (por defecto: corpus-<marca>)")
    p.add_argument("--fuente", help="exportar solo una fuente (secop, contraloria...)")
    p.add_argument("--verificar", metavar="PAQUETE",
                   help="verifica un paquete ya exportado; se ejecuta en Zona 2")
    args = p.parse_args()

    if args.verificar:
        return verificar(Path(args.verificar))

    if not args.destino:
        p.error("indica --destino, o --verificar para comprobar un paquete existente")

    origen = Path(args.origen)
    if not origen.is_dir():
        print(f"[EXPORT] El origen {origen} no existe.")
        return 1

    # La etiqueta se pide por parámetro y no se deriva del reloj: el nombre del
    # paquete acaba citado en el registro de custodia, y quien exporta debe
    # decidirlo, no un `datetime.now()` escondido aquí dentro.
    etiqueta = args.etiqueta or os.getenv("CORPUS_ETIQUETA", "")
    if not etiqueta:
        p.error("indica --etiqueta (o CORPUS_ETIQUETA): identifica el paquete en el registro de custodia")

    return exportar(origen, Path(args.destino), etiqueta, args.fuente)


if __name__ == "__main__":
    raise SystemExit(main())
