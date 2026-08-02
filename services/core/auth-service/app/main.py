"""
Auth Service — autenticación JWT + MFA (TOTP) para ambas zonas.
Zero Trust: cada solicitud se verifica; las sesiones tienen TTL corto.
"""
from __future__ import annotations

import os
import time
import secrets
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

app = FastAPI(title="Auth Service", docs_url=None, redoc_url=None)

# ── SEGURIDAD: solo hosts internos del laboratorio ────────────────────────────
ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "auth-service,auth-zona3,localhost").split(",")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

# ── MÉTRICAS ──────────────────────────────────────────────────────────────────
auth_attempts = Counter("auth_attempts_total", "Total auth attempts", ["result", "zone"])
auth_latency = Histogram("auth_latency_seconds", "Auth request latency")

bearer = HTTPBearer()

JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "RS256")
JWT_EXPIRATION_MINUTES = int(os.getenv("JWT_EXPIRATION_MINUTES", "60"))
ZONE = os.getenv("ZONE", "zona1")
MFA_REQUIRED = os.getenv("MFA_REQUIRED", "true").lower() == "true"
MAX_CONCURRENT_SESSIONS = int(os.getenv("MAX_CONCURRENT_SESSIONS", "3"))

# Las claves RSA se obtienen de Vault en producción
_jwt_private_key: str | None = None
_jwt_public_key: str | None = None


def _load_keys() -> None:
    global _jwt_private_key, _jwt_public_key
    private_path = os.getenv("JWT_PRIVATE_KEY_PATH", "/tls/jwt_private.pem")
    public_path = os.getenv("JWT_PUBLIC_KEY_PATH", "/tls/jwt_public.pem")
    if os.path.exists(private_path):
        with open(private_path) as f:
            _jwt_private_key = f.read()
    if os.path.exists(public_path):
        with open(public_path) as f:
            _jwt_public_key = f.read()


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


@app.on_event("startup")
async def startup():
    _load_keys()


@app.get("/health")
async def health():
    return {"status": "ok", "zone": ZONE, "timestamp": datetime.utcnow().isoformat()}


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
            # Delay constante para evitar timing attacks
            time.sleep(0.5)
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
    """Verifica y decodifica un JWT. Usado por otros servicios (Zero Trust)."""
    try:
        if _jwt_public_key:
            payload = jwt.decode(body.token, _jwt_public_key, algorithms=[JWT_ALGORITHM])
        else:
            # Modo desarrollo sin clave RSA
            payload = jwt.decode(body.token, options={"verify_signature": False})
        return {"valid": True, "payload": payload}
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expirado")
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail=f"Token inválido: {e}")


@app.post("/auth/logout")
async def logout(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
    """Invalida el token (agrega a blocklist en Redis)."""
    # TODO: agregar token a blocklist en Redis con TTL = tiempo restante del token
    return {"status": "logged_out"}


def _create_token(user: dict, zone: str) -> str:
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
    if _jwt_private_key:
        return jwt.encode(payload, _jwt_private_key, algorithm=JWT_ALGORITHM)
    # Modo desarrollo
    return jwt.encode(payload, "dev-secret-change-in-production", algorithm="HS256")


def _verify_totp(secret: str, code: str) -> bool:
    totp = pyotp.TOTP(secret)
    return totp.verify(code, valid_window=1)


async def _authenticate_user(username: str, password: str, zone: str) -> dict | None:
    # TODO: verificar contra PostgreSQL con bcrypt
    # En producción: query + bcrypt.checkpw(password, hash_from_db)
    return None  # placeholder
