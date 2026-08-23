"""
Núcleo de troceo — **stdlib puro, a propósito**.

Nada de lo que hay aquí importa numpy, torch, pdfplumber ni pydantic. Es la misma
disciplina que ya tenían el chunker y el índice léxico del G-Brain: el
laboratorio debe arrancar aunque Mongo, Neo4j y el modelo de embeddings estén
caídos. En air-gap no hay a quién llamar cuando algo no levanta.

**Dos estrategias, y no se unifican en una.** El brief hablaba de "dos
implementaciones que hacen lo mismo"; al leerlas resultó que no. Trocean
entradas distintas con criterios distintos, y forzar una sola función habría
empeorado las dos:

- `partir_por_parrafos` respeta los límites de párrafo. Es para la doctrina en
  Markdown, donde un chunk partido a mitad de una definición produce una cita
  sin sentido pericial.
- `partir_por_ventana` corta por tamaño fijo. Es para texto raspado sin
  estructura —campos JSON concatenados de SECOP— donde no hay párrafos que
  respetar y lo que importa es cobertura uniforme.
"""
from __future__ import annotations

import hashlib
import re

# Presupuestos por defecto de cada estrategia. Distintos porque las entradas lo
# son: la doctrina se lee en bloques largos, el registro raspado en trozos
# cortos que se recuperan por similitud.
MAX_CHARS_PARRAFO = 1400      # ~350 tokens; cabe holgado en el contexto de llama3.1
SOLAPE_PARRAFO = 180          # para no cortar una definición a la mitad
TAMANO_VENTANA = 512
SOLAPE_VENTANA = 64

_ESPACIOS = re.compile(r"\s+")


def _exigir_solape_valido(tamano: int, solape: int) -> None:
    """
    El avance debe ser positivo o el bucle no termina.

    Un solape mayor o igual que la ventana no es un caso a tolerar: sobre un corpus de
    millones de registros produce un cuelgue silencioso que nadie diagnostica.
    """
    if tamano - solape <= 0:
        raise ValueError(f"solape ({solape}) debe ser menor que tamano ({tamano})")


def sha256_texto(texto: str) -> str:
    """SHA-256 del texto en UTF-8. Toda cita de un chunk se ancla en este valor."""
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def estimar_tokens(texto: str) -> int:
    """Aproximación suficiente para presupuestar contexto (≈4 chars/token en es)."""
    return max(1, len(texto) // 4)


def normalizar_espacios(texto: str) -> str:
    """
    Colapsa espacios en blanco. **Y nada más.**

    El recolector traía aquí también un filtro de caracteres:

        texto = re.sub(r"[^\\w\\s.,;:()\\"'/%-]", "", texto)

    que borraba `$`, `#`, `&`, `[`, `]`, `*`, `°`, `=` y `@` antes de trocear y
    guardar. Sobre datos colombianos de contratación eso destruye información
    real: `Calle 100 # 15-20` pierde el `#`, `$5.000.000` pierde la moneda,
    `PEREZ & CIA` se queda en `PEREZ  CIA`, y `Resolución N° 1234` pierde el
    ordinal.

    El problema no es estético. El chunk guardado dejaba de coincidir con el
    texto de origen, así que una alerta que lo citara estaría citando algo que
    no existe tal cual en la fuente — y el hash de ese chunk certificaría el
    texto mutilado, no el original.

    Si hace falta limpieza agresiva para una consulta concreta, se aplica **en
    la consulta**, no antes de almacenar.
    """
    return _ESPACIOS.sub(" ", texto or "").strip()


def partir_por_parrafos(
    texto: str,
    max_chars: int = MAX_CHARS_PARRAFO,
    solape: int = SOLAPE_PARRAFO,
) -> list[str]:
    """
    Parte respetando los límites de párrafo (`\\n\\n`), con solape.

    Para texto con estructura: doctrina, informes, cualquier cosa donde partir a
    mitad de una idea rompe la cita.
    """
    _exigir_solape_valido(max_chars, solape)

    if len(texto) <= max_chars:
        # `.strip()` también en el camino corto. Sin él, un texto que cabe entero
        # se devolvía tal cual mientras el camino largo sí recortaba, así que el
        # mismo troceador producía trozos con y sin espacios al borde según el
        # tamaño de la entrada. Lo detectó una prueba de propiedades con un
        # espacio duro (U+00A0) al final; en una cita pericial ese espacio se ve.
        return [texto.strip()] if texto.strip() else []
    partes: list[str] = []
    buffer = ""
    for parrafo in texto.split("\n\n"):
        if len(buffer) + len(parrafo) + 2 > max_chars and buffer:
            partes.append(buffer.strip())
            buffer = buffer[-solape:] + "\n\n" + parrafo
        else:
            buffer = f"{buffer}\n\n{parrafo}" if buffer else parrafo
    if buffer.strip():
        partes.append(buffer.strip())
    return partes


def partir_por_ventana(
    texto: str,
    tamano: int = TAMANO_VENTANA,
    solape: int = SOLAPE_VENTANA,
) -> list[str]:
    """
    Parte en ventanas de tamaño fijo con solape.

    Para texto sin estructura: campos JSON concatenados, volcados de tablas.
    Normaliza espacios primero porque el raspado deja saltos y tabulaciones que
    solo gastan presupuesto de ventana.
    """
    # La validación va ANTES de mirar el texto, y esa posición es la corrección.
    # Estaba después del retorno rápido, así que un solape mal configurado no
    # daba error mientras los registros vinieran vacíos o cortos: el fallo
    # aparecía en el primer registro largo, a mitad de un lote de 14M. Es la
    # misma regla que ya rige en TLS y en las claves — configuración inválida
    # falla siempre, no según los datos que le toquen.
    _exigir_solape_valido(tamano, solape)

    texto = normalizar_espacios(texto)
    if not texto:
        return []
    if len(texto) <= tamano:
        return [texto]

    avance = tamano - solape

    partes: list[str] = []
    inicio = 0
    while inicio < len(texto):
        trozo = texto[inicio:inicio + tamano].strip()
        if trozo:
            partes.append(trozo)
        if inicio + tamano >= len(texto):
            break
        inicio += avance
    return partes
