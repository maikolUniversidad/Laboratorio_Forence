"""
Utilidades de cifrado compartidas por todos los servicios del laboratorio.
AES-256-GCM para datos en reposo. Las claves se gestionan vía Vault.

Este módulo **nunca se había podido importar**. Tenía en su cabecera:

    from typing import tuple as Tuple

y `typing.tuple` no existe —sí `typing.Tuple`, con mayúscula—, así que cualquier
`import shared.crypto.encryption` moría con `ImportError`.

Nadie lo notó porque nadie lo importaba, y nadie lo importaba porque no se podía:
`ingestion-service` reimplementó `_compute_hashes` por su cuenta y `audit-service`
reimplementó `_chain_hash`. La duplicación de hashing que aparece en el inventario del
Bloque 4 **existe precisamente por esto**.

Se anotó al escribir las pruebas de custodia del Bloque 8, que fue la primera vez que
algo intentó importarlo.
"""
import os
import hashlib
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.backends import default_backend


NONCE_SIZE = 12     # 96 bits — estándar GCM
TAG_SIZE = 16       # 128 bits
SALT_SIZE = 32      # 256 bits para KDF


def encrypt(plaintext: bytes, key: bytes, associated_data: bytes | None = None) -> bytes:
    """
    Cifra con AES-256-GCM. Retorna nonce || ciphertext+tag.
    La clave debe ser de 32 bytes (256 bits), obtenida de Vault.
    """
    if len(key) != 32:
        raise ValueError("La clave debe ser de 32 bytes (AES-256)")
    nonce = secrets.token_bytes(NONCE_SIZE)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext, associated_data)
    return nonce + ciphertext


def decrypt(ciphertext_with_nonce: bytes, key: bytes, associated_data: bytes | None = None) -> bytes:
    """Descifra AES-256-GCM. El nonce va prepended al ciphertext."""
    if len(key) != 32:
        raise ValueError("La clave debe ser de 32 bytes (AES-256)")
    nonce = ciphertext_with_nonce[:NONCE_SIZE]
    ciphertext = ciphertext_with_nonce[NONCE_SIZE:]
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext, associated_data)


def hash_file(filepath: str) -> tuple[str, str]:
    """
    Calcula SHA-256 y SHA3-256 de un archivo.
    Retorna (sha256_hex, sha3_256_hex).
    Usado para verificación de integridad de evidencia forense.
    """
    sha256 = hashlib.sha256()
    sha3 = hashlib.sha3_256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
            sha3.update(chunk)
    return sha256.hexdigest(), sha3.hexdigest()


def hash_bytes(data: bytes) -> tuple[str, str]:
    """SHA-256 y SHA3-256 de datos en memoria."""
    return (
        hashlib.sha256(data).hexdigest(),
        hashlib.sha3_256(data).hexdigest(),
    )


def chain_hash(previous_hash: str, event_data: bytes) -> str:
    """
    Encadena hashes para el log de auditoría WORM.
    Cada entrada incluye el hash de la entrada anterior.
    """
    h = hashlib.sha3_256()
    h.update(previous_hash.encode())
    h.update(event_data)
    return h.hexdigest()


def constant_time_compare(a: str, b: str) -> bool:
    """Comparación de strings en tiempo constante para evitar timing attacks."""
    return secrets.compare_digest(a.encode(), b.encode())
