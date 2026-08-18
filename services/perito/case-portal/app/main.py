"""
Case Portal API — Zona 3, interfaz del perito.

**API pura**: no sirve HTML. El frontend vive en su propio repositorio
(lab-forense-frontend) y el único contrato entre ambos es el openapi.json que
genera `make openapi` (ver docs/adr/0005-separacion-front-back.md).

NUNCA almacena evidencia original. Solo accede a resultados ya calculados.
MFA obligatorio. Sesiones auditadas. TLS requerido.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from typing import Annotated

from shared.tls import verificacion_tls

from .schemas import (
    AlertDecision,
    AlertValidation,
    CaseAlertsResponse,
    CaseGraphResponse,
    CaseSummary,
    HealthResponse,
    LoginRequest,
    SessionResponse,
    ValidationReceipt,
)

logger = logging.getLogger("case-portal")

app = FastAPI(
    title="Case Portal — Zona 3",
    description=(
        "API del portal del perito. Solo resultados: la evidencia nunca sale de Zona 1."
    ),
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
)

ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "case-portal-api,localhost").split(",")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

# CORS aparece al separar el frontend, pero solo hace falta si se sirve desde
# otro origen. En producción lo recomendable es lo contrario: que el nginx de
# Zona 3 sirva el bundle del frontend en el MISMO origen que proxea la API. Así
# no hay CORS, ni preflight, ni una segunda superficie que endurecer — en la
# única zona expuesta del sistema, cada origen de más es superficie de ataque.
#
# Vacío (el valor por defecto) significa exactamente eso: solo mismo origen.
# Se rellena en desarrollo, cuando el frontend corre en su propio puerto.
# NUNCA con comodín: un "*" permitiría a cualquier página abierta en el
# navegador del perito pedir resultados de casos con su sesión activa.
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
if ALLOWED_ORIGINS:
    logger.info("CORS habilitado para origenes externos: %s", ALLOWED_ORIGINS)
if "*" in ALLOWED_ORIGINS:
    # Preferible reventar al arrancar que servir resultados periciales a
    # cualquier origen porque alguien puso un comodin "temporalmente".
    raise RuntimeError("ALLOWED_ORIGINS no admite comodin en Zona 3: declara origenes exactos")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

# Cotas de espera. Un servicio de Zona 3 caído debe degradar rápido, no colgar
# la interfaz del perito mientras agota el timeout por defecto del cliente.
AUDIT_TIMEOUT = float(os.getenv("AUDIT_TIMEOUT_SECONDS", "2"))
AUTH_TIMEOUT = float(os.getenv("AUTH_TIMEOUT_SECONDS", "10"))

bearer = HTTPBearer()
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-zona3:9000")
AUDIT_SERVICE_URL = os.getenv("AUDIT_SERVICE_URL", "http://audit-zona3:9004")
RESULTS_STORE_PATH = os.getenv("RESULTS_STORE_PATH", "/mnt/results")

ALLOWED_ROLES = set(os.getenv("ALLOWED_ROLES", "perito_senior,perito_junior,supervisor,auditor").split(","))

# Roles con potestad de firmar. La validación es la única escritura del sistema.
VALIDATOR_ROLES = {"perito_senior", "supervisor"}


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    """
    Cabeceras de seguridad sobre las respuestas de la API.

    Al dejar de servir páginas, la CSP de documento ya no aplica — pero estas
    tres siguen valiendo para respuestas JSON: `nosniff` evita que un navegador
    interprete una respuesta como otra cosa, `no-referrer` impide que un
    identificador de caso viaje en la cabecera Referer hacia fuera, y `no-store`
    mantiene resultados periciales fuera de la caché del disco.
    """
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response


async def _verify_token(token: str) -> dict:
    """Consulta a auth-service y devuelve los claims. Lanza 401 si no vale."""
    try:
        async with httpx.AsyncClient(timeout=AUTH_TIMEOUT, verify=verificacion_tls(AUTH_SERVICE_URL)) as client:
            resp = await client.post(f"{AUTH_SERVICE_URL}/auth/verify", json={"token": token})
    except Exception as err:  # noqa: BLE001
        raise HTTPException(503, f"Servicio de autenticación no disponible: {err}") from err
    if resp.status_code != 200 or not resp.json().get("valid"):
        raise HTTPException(401, "No autorizado")
    return resp.json()["payload"]


async def _require_auth(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> dict:
    """Verifica token JWT contra auth-zona3. Zero Trust: cada request se verifica."""
    payload = await _verify_token(credentials.credentials)
    if payload.get("zone") != "zona3":
        raise HTTPException(403, "Token no válido para Zona 3")
    if payload.get("role") not in ALLOWED_ROLES:
        raise HTTPException(403, f"Rol '{payload.get('role')}' no tiene acceso")
    return payload


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["salud"],
    operation_id="consultarSalud",
    summary="Estado del portal",
)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", zone="zona3", service="case-portal")


@app.post(
    "/auth/session",
    response_model=SessionResponse,
    tags=["sesion"],
    operation_id="crearSesion",
    summary="Intercambia credenciales por un token de sesión",
)
async def create_session(body: LoginRequest, request: Request) -> SessionResponse:
    """
    El navegador nunca habla directo con auth-service: el portal es quien lo
    consulta y comprueba que el token emitido sea de Zona 3 y de un rol con
    acceso. Así un usuario válido de otra zona no entra por la puerta de atrás.

    La contraseña no se registra en el audit log — solo el intento y su
    resultado.
    """
    try:
        async with httpx.AsyncClient(timeout=AUTH_TIMEOUT, verify=verificacion_tls(AUTH_SERVICE_URL)) as client:
            resp = await client.post(
                f"{AUTH_SERVICE_URL}/auth/login",
                json=body.model_dump(),
            )
    except Exception as err:  # noqa: BLE001
        raise HTTPException(503, f"Servicio de autenticación no disponible: {err}") from err

    actor = {"sub": body.username, "role": "desconocido"}
    if resp.status_code != 200:
        await _audit("LOGIN_DENIED", actor, "session", body.username,
                     details={"status": resp.status_code, "ip": request.client.host if request.client else None})
        raise HTTPException(401, "Usuario, contraseña o código incorrectos")

    token = resp.json().get("access_token")
    if not token:
        raise HTTPException(502, "El servicio de autenticación no devolvió un token")

    # El token debe servir para esta zona y este rol; se comprueba aquí y no
    # solo en cada request posterior, para no dejar entrar a una sesión muerta.
    claims = await _verify_token(token)
    if claims.get("zone") != "zona3":
        await _audit("LOGIN_WRONG_ZONE", {**actor, "role": claims.get("role", "?")},
                     "session", body.username, details={"zone": claims.get("zone")})
        raise HTTPException(403, "Estas credenciales no dan acceso al portal del perito")
    if claims.get("role") not in ALLOWED_ROLES:
        await _audit("LOGIN_ROLE_DENIED", {**actor, "role": claims.get("role", "?")},
                     "session", body.username)
        raise HTTPException(403, f"El rol '{claims.get('role')}' no tiene acceso al portal")

    await _audit("LOGIN_OK", {"sub": claims.get("sub"), "role": claims.get("role")},
                 "session", str(claims.get("sub")),
                 details={"ip": request.client.host if request.client else None})
    return SessionResponse(
        access_token=token,
        token_type="bearer",
        expires_in=resp.json().get("expires_in"),
        role=claims.get("role"),
    )


@app.get(
    "/cases",
    response_model=list[CaseSummary],
    tags=["casos"],
    operation_id="listarCasos",
    summary="Casos asignados al perito autenticado",
)
async def list_cases(actor: dict = Depends(_require_auth)) -> list[CaseSummary]:
    await _audit("LIST_CASES", actor, "case", "all")
    # TODO: consultar la base de Zona 3 (solo metadatos, sin evidencia).
    # Bloque 6, cuando exista la capa de repositorios sobre MongoDB.
    return []


@app.get(
    "/cases/{case_id}/alerts",
    response_model=CaseAlertsResponse,
    tags=["alertas"],
    operation_id="listarAlertasDelCaso",
    summary="Alertas del caso pendientes de validación",
)
async def get_alerts(case_id: str, actor: dict = Depends(_require_auth)) -> CaseAlertsResponse:
    """
    Solo alertas — no evidencia original. La evidencia vive en Zona 1 y no cruza.
    """
    await _audit("VIEW_ALERTS", actor, "case", case_id)
    results_path = os.path.join(RESULTS_STORE_PATH, case_id, "alerts.json")
    if not os.path.exists(results_path):
        raise HTTPException(404, f"No hay resultados para caso {case_id}")
    # encoding explícito: sin él Python usa la codificación del sistema y en
    # Windows Server (cp1252) los nombres con tilde llegan corruptos al perito.
    with open(results_path, encoding="utf-8") as f:
        alerts = json.load(f)
    return CaseAlertsResponse(case_id=case_id, alerts=alerts)


@app.post(
    "/cases/{case_id}/alerts/{alert_id}/validate",
    response_model=ValidationReceipt,
    tags=["alertas"],
    operation_id="validarAlerta",
    summary="El perito valida o descarta una alerta",
)
async def validate_alert(
    case_id: str,
    alert_id: str,
    validation: AlertValidation,
    actor: dict = Depends(_require_auth),
) -> ValidationReceipt:
    """
    Esta es la acción más importante del sistema — el humano firma.

    Es también la única escritura que produce el laboratorio: la IA genera
    alertas, el perito las convierte en hallazgo. Solo peritos senior o
    supervisores pueden validar.
    """
    if actor.get("role") not in VALIDATOR_ROLES:
        raise HTTPException(403, "Solo peritos senior pueden validar alertas")

    # La decisión ya no se valida a mano: AlertDecision es un enum y pydantic
    # rechaza cualquier otro valor antes de llegar aquí.

    await _audit(
        "ALERT_VALIDATED",
        actor,
        "alert",
        alert_id,
        details={
            "case_id": case_id,
            "decision": validation.decision.value,
            "notes": validation.notes,
        },
    )

    # TODO: persistir el estado validado. Bloque 6.
    return ValidationReceipt(
        alert_id=alert_id,
        case_id=case_id,
        decision=validation.decision,
        validated_by=actor["sub"],
        validated_at=datetime.now(timezone.utc).isoformat(),
    )


@app.get(
    "/cases/{case_id}/graph",
    response_model=CaseGraphResponse,
    tags=["grafo"],
    operation_id="obtenerGrafoDelCaso",
    summary="Grafo de relaciones del caso",
)
async def get_case_graph(case_id: str, actor: dict = Depends(_require_auth)) -> CaseGraphResponse:
    """
    Grafo ya calculado en Zona 1; aquí solo se sirve. Es lo que consume el
    visualizador del frontend.

    El `response_model` actúa además como barrera: cualquier campo que el
    fichero de resultados traiga y no esté declarado en el contrato se queda
    fuera, y un grafo malformado falla en vez de servirse a medias. En un
    sistema probatorio fallar cerrado es la opción correcta.
    """
    await _audit("VIEW_GRAPH", actor, "case", case_id)
    graph_path = os.path.join(RESULTS_STORE_PATH, case_id, "graph.json")
    if not os.path.exists(graph_path):
        raise HTTPException(404, "Grafo no disponible")
    with open(graph_path, encoding="utf-8") as f:
        graph = json.load(f)
    graph["case_id"] = case_id
    return CaseGraphResponse(**graph)


async def _audit(
    action: str,
    actor: dict,
    resource_type: str,
    resource_id: str,
    details: dict | None = None,
) -> None:
    payload = {
        "event_type": f"PERITO_{action}",
        "actor_id": actor.get("sub", "unknown"),
        "actor_role": actor.get("role", "unknown"),
        "resource_type": resource_type,
        "resource_id": resource_id,
        "action": action,
        "zone": "zona3",
        "details": details or {},
    }
    # Timeout corto y explícito. Sin él, httpx espera su valor por defecto (5 s)
    # en CADA petición cuando audit-service no responde, y el portal entero se
    # arrastra: el ingreso tarda segundos y el grafo se queda en "Cargando…".
    try:
        async with httpx.AsyncClient(timeout=AUDIT_TIMEOUT, verify=verificacion_tls(AUDIT_SERVICE_URL)) as client:
            await client.post(f"{AUDIT_SERVICE_URL}/audit/log", json=payload)
    except Exception as err:  # noqa: BLE001
        # El log de auditoría es el registro que vale jurídicamente. Que el
        # portal siga sirviendo cuando está caído es una decisión deliberada,
        # pero no puede ser silenciosa: queda en el log del servicio para que
        # la conciliación posterior detecte el hueco.
        logger.error(
            "AUDITORIA PERDIDA action=%s actor=%s recurso=%s/%s motivo=%s",
            action, payload["actor_id"], resource_type, resource_id, err,
        )
