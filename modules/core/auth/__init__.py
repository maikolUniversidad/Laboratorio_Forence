"""
Identidad — modulo `auth`.

Verifica credenciales, emite y valida tokens, y aplica MFA con WebAuthn.

Estado: **implementacion parcial**.

Hay codigo en services/core/auth-service. Pendiente: la base de usuarios
(_authenticate_user devuelve None), la revocacion por blocklist y el paso de
TOTP a WebAuthn (ADR 0009).
"""
from __future__ import annotations

from modules.contratos import ModuloNoImplementado


class Modulo(ModuloNoImplementado):
    nombre = "auth"
    proposito = "verifica credenciales, emite y valida tokens, y aplica MFA con WebAuthn"


#: Instancia que resuelve el registro. Un objeto y no una clase: el modulo es un
#: singleton dentro del proceso y su estado -conexiones, cache- se comparte.
modulo = Modulo()
