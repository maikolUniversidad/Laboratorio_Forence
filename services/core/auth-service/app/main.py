"""
Auth Service — autenticación JWT + MFA (TOTP) para ambas zonas.
Zero Trust: cada solicitud se verifica; las sesiones tienen TTL corto.

Este servicio es el punto único de verificación de identidad del sistema: todos
los demás llaman a /auth/verify. Eso lo convierte en el sitio donde un fallo se
propaga a todo lo demás, así que aquí **se falla cerrado, siempre**. No hay una
sola ruta que acepte un token sin comprobar su firma.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated

import pyotp
import jwt
from fastapi import FastAPI, Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from starlette.responses import Response

logger = logging.getLogger("auth-service")

JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "RS256")
JWT_EXPIRATION_MINUTES = int(os.getenv("JWT_EXPIRATION_MINUTES", "60"))
ZONE = os.getenv("ZONE", "zona1")
MFA_REQUIRED = os.getenv("MFA_REQUIRED", "true").lower() == "true"
MAX_CONCURRENT_SESSIONS = int(os.getenv("MAX_CONCURRENT_SESSIONS", "3"))

# Solo firma asimétrica. Con un algoritmo simétrico (HS*) la clave que verifica
# es la misma que firma, así que cualquier servicio capaz de validar un token
# podría además emitirlo: se pierde la separación entre quien acredita identidad
# y quien la consume, que es lo que sostiene el modelo Zero Trust.
ALGORITMOS_PERMITIDOS = {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512",
                         "ES256", "ES384", "ES512"}

# Escotilla de desarrollo. Genera un par RSA efímero en memoria al arrancar, de
# forma que se pueda levantar el servicio sin PKI.
#
# La diferencia con lo que había antes es la que importa: aquí se sigue firmando
# y VERIFICANDO de verdad con RS256. Un token falsificado sigue siendo
# rechazado. Lo que se eliminó no fue el modo desarrollo, fue el camino que
# saltaba la verificación de firma.
DEV_EPHEMERAL_KEYS = os.getenv("AUTH_DEV_EPHEMERAL_KEYS", "false").lower() == "true"

_jwt_private_key: str | None = None
_jwt_public_key: str | None = None
_key_source: str = "none"


def _generar_par_efimero() -> tuple[str, str]:
    """Par RSA de un solo uso para desarrollo. Muere con el proceso."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    privada = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    publica = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return privada, publica


def _load_keys() -> None:
    """
    Carga el par RSA. Si no puede, el servicio NO ARRANCA.

    Antes, la ausencia del fichero de clave hacía que el servicio siguiera
    funcionando aceptando cualquier token sin verificar la firma. El disparador
    no era una bandera de configuración sino que un fichero no existiera: bastaba
    con que el sidecar de Vault no hubiera inyectado todavía, o que un volumen no
    montara, para desactivar la autenticación de TODO el sistema en silencio.

    Por eso ahora la ausencia de clave es un fallo de arranque y no un modo
    degradado. Un servicio de identidad que no puede verificar firmas no debe
    responder "válido" a nada: debe no responder.
    """
    global _jwt_private_key, _jwt_public_key, _key_source

    if JWT_ALGORITHM not in ALGORITMOS_PERMITIDOS:
        raise RuntimeError(
            f"JWT_ALGORITHM='{JWT_ALGORITHM}' no permitido. "
            f"Solo firma asimetrica: {sorted(ALGORITMOS_PERMITIDOS)}"
        )

    private_path = os.getenv("JWT_PRIVATE_KEY_PATH", "/tls/jwt_private.pem")
    public_path = os.getenv("JWT_PUBLIC_KEY_PATH", "/tls/jwt_public.pem")

    if os.path.exists(private_path) and os.path.exists(public_path):
        with open(private_path) as f:
            _jwt_private_key = f.read()
        with open(public_path) as f:
            _jwt_public_key = f.read()
        _key_source = "pki"
        logger.info("Claves JWT cargadas desde %s", private_path)
        return

    if DEV_EPHEMERAL_KEYS:
        _jwt_private_key, _jwt_public_key = _generar_par_efimero()
        _key_source = "ephemeral"
        logger.warning(
            "AUTH_DEV_EPHEMERAL_KEYS activo: par RSA efimero en memoria. "
            "Las sesiones mueren al reiniciar y esto NUNCA debe usarse fuera de "
            "desarrollo. /health lo declara como key_source=ephemeral."
        )
        return

    raise RuntimeError(
        f"No hay claves JWT en {private_path} / {public_path}. "
        f"El servicio de identidad no arranca sin ellas: sin clave no puede "
        f"verificar firmas, y un verificador que no verifica es peor que ninguno. "
        f"En desarrollo, usa AUTH_DEV_EPHEMERAL_KEYS=true."
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Si esto lanza, uvicorn aborta el arranque y el pod no pasa a Ready. Es el
    # comportamiento buscado: preferimos un despliegue que no levanta a uno que
    # levanta sin poder autenticar.
    _load_keys()
    yield


app = FastAPI(title="Auth Service", docs_url=None, redoc_url=None, lifespan=lifespan)

# ── SEGURIDAD: solo hosts internos del laboratorio ────────────────────────────
ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "auth-service,auth-zona3,localhost").split(",")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

# ── MÉTRICAS ──────────────────────────────────────────────────────────────────
auth_attempts = Counter("auth_attempts_total", "Total auth attempts", ["result", "zone"])
auth_latency = Histogram("auth_latency_seconds", "Auth request latency")

bearer = HTTPBearer()


class LoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str | None = None
    zone: str = "zona1"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    zone: str


class VerifyRequest(BaseModel):
    token: str


@app.get("/health")
async def health():
    # key_source se expone a propósito: la misma disciplina de "estado honesto"
    # del resto del sistema. Si alguien desplegó con claves efímeras, se ve.
    return {
        "status": "ok",
        "zone": ZONE,
        "key_source": _key_source,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/auth/login", response_model=TokenResponse)
async def login(request: Request, body: LoginRequest):
    start = time.time()
    try:
        # Validar usuario/contraseña contra base de datos (aquí se conecta con DB)
        user = await _authenticate_user(body.username, body.password, body.zone)
        if not user:
            auth_attempts.labels(result="invalid_credentials", zone=body.zone).inc()
            # `time.sleep` aquí bloqueaba el bucle de eventos entero: cien
            # intentos fallidos concurrentes congelaban el servicio de identidad
            # cincuenta segundos, que es una denegación de servicio trivial de
            # provocar contra el componente del que cuelga todo lo demás.
            await asyncio.sleep(0.5)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Credenciales inválidas",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # MFA obligatorio en producción
        if MFA_REQUIRED:
            if not body.totp_code:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Se requiere código MFA",
                )
            if not _verify_totp(user["totp_secret"], body.totp_code):
                auth_attempts.labels(result="invalid_mfa", zone=body.zone).inc()
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Código MFA inválido",
                )

        token = _create_token(user, body.zone)
        auth_attempts.labels(result="success", zone=body.zone).inc()
        return TokenResponse(
            access_token=token,
            expires_in=JWT_EXPIRATION_MINUTES * 60,
            zone=body.zone,
        )
    finally:
        auth_latency.observe(time.time() - start)


@app.post("/auth/verify")
async def verify_token(body: VerifyRequest):
    """
    Verifica y decodifica un JWT. Usado por otros servicios (Zero Trust).

    Una sola ruta, sin alternativas: se comprueba la firma con la clave pública
    y el algoritmo declarado, o se rechaza. `_load_keys` garantiza que la clave
    existe —si no, el servicio no habría arrancado—, así que aquí no hace falta
    ningún camino de respaldo. Ese camino de respaldo era el defecto.
    """
    try:
        payload = jwt.decode(
            body.token,
            _jwt_public_key,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub"]},
        )
        return {"valid": True, "payload": payload}
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expirado")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"Token inválido: {e}")


@app.post("/auth/logout")
async def logout(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
    """
    Invalida el token.

    PENDIENTE — hoy no revoca nada: devuelve 200 y el token sigue siendo válido
    hasta que expire (JWT_EXPIRATION_MINUTES). Un token robado no se puede
    matar, y "cerrar sesión" es decorativo.

    Se resuelve con blocklist por `jti` en Redis con TTL igual al tiempo
    restante del token, y consulta a esa blocklist en /auth/verify. Requiere el
    ciclo de vida de la conexión a Redis, que llega con el Bloque 7.
    """
    return {"status": "logged_out", "revoked": False}


def _create_token(user: dict, zone: str) -> str:
    """
    Emite el token. Siempre con la clave privada cargada y firma asimétrica.

    Antes existía un respaldo que firmaba en HS256 con el literal
    "dev-secret-change-in-production" cuando faltaba la clave privada. Ese
    secreto está en el repositorio, así que cualquiera que leyera el fuente
    podía acuñar tokens válidos. Se elimina: sin clave no hay emisión, porque
    sin clave el servicio no arranca.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user["id"],
        "username": user["username"],
        "role": user["role"],
        "zone": zone,
        "jti": secrets.token_hex(16),
        "iat": now,
        "exp": now + timedelta(minutes=JWT_EXPIRATION_MINUTES),
    }
    return jwt.encode(payload, _jwt_private_key, algorithm=JWT_ALGORITHM)


def _verify_totp(secret: str, code: str) -> bool:
    """
    Verifica el código TOTP.

    PENDIENTE — no hay protección contra reutilización: con `valid_window=1` el
    mismo código sirve durante ~90 segundos, así que quien lo intercepte puede
    reusarlo. Se cierra guardando el último contador consumido por usuario.

    Y una limitación de fondo que ninguna corrección aquí arregla: **TOTP es
    phishable**. Quien ponga un proxy delante del ingreso captura el código y lo
    usa dentro de la ventana. WebAuthn/FIDO2 ata la credencial al origen y hace
    que el phishing no funcione por construcción — que es lo que corresponde a
    un sistema donde entrar habilita a firmar conclusiones periciales.
    """
    totp = pyotp.TOTP(secret)
    return totp.verify(code, valid_window=1)


async def _authenticate_user(username: str, password: str, zone: str) -> dict | None:
    # TODO: verificar contra la base de Zona 3 con bcrypt (Bloque 6).
    # En producción: query + bcrypt.checkpw(password, hash_from_db)
    #
    # Que esto devuelva None es la razón de que el bypass de firma descrito en
    # _load_keys no se hubiera explotado todavía: hoy no entra nadie. El agujero
    # se habría abierto el día que se conectara la base de usuarios.
    return None  # placeholder
