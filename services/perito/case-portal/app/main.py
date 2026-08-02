"""
Case Portal API — Zona 3, interfaz del perito.
NUNCA almacena evidencia original. Solo accede a resultados ya calculados.
MFA obligatorio. Sesiones auditadas. TLS requerido.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pathlib import Path
from typing import Annotated

app = FastAPI(title="Case Portal — Zona 3", docs_url=None, redoc_url=None)

ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "case-portal-api,localhost").split(",")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

bearer = HTTPBearer()
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-zona3:9000")
AUDIT_SERVICE_URL = os.getenv("AUDIT_SERVICE_URL", "http://audit-zona3:9004")
RESULTS_STORE_PATH = os.getenv("RESULTS_STORE_PATH", "/mnt/results")

ALLOWED_ROLES = set(os.getenv("ALLOWED_ROLES", "perito_senior,perito_junior,supervisor,auditor").split(","))


class CaseSummary(BaseModel):
    case_id: str
    case_number: str
    case_name: str
    status: str
    alert_count: int
    pending_validations: int
    last_updated: str


class AlertValidation(BaseModel):
    alert_id: str
    decision: str       # "VALIDATED" | "FALSE_POSITIVE"
    notes: str
    perito_id: str


async def _require_auth(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> dict:
    """Verifica token JWT contra auth-zona3. Zero Trust: cada request se verifica."""
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{AUTH_SERVICE_URL}/auth/verify",
            json={"token": credentials.credentials},
        )
    if resp.status_code != 200 or not resp.json().get("valid"):
        raise HTTPException(401, "No autorizado")
    payload = resp.json()["payload"]
    if payload.get("zone") != "zona3":
        raise HTTPException(403, "Token no válido para Zona 3")
    if payload.get("role") not in ALLOWED_ROLES:
        raise HTTPException(403, f"Rol '{payload.get('role')}' no tiene acceso")
    return payload


@app.get("/health")
async def health():
    return {"status": "ok", "zone": "zona3", "service": "case-portal"}


@app.get("/cases", response_model=list[CaseSummary])
async def list_cases(actor: dict = Depends(_require_auth)):
    """Lista los casos asignados al perito autenticado."""
    await _audit("LIST_CASES", actor, "case", "all")
    # TODO: consultar PostgreSQL de Zona 3 (solo metadatos, sin evidencia)
    return []


@app.get("/cases/{case_id}/alerts")
async def get_alerts(case_id: str, actor: dict = Depends(_require_auth)):
    """
    Retorna alertas del caso para validación del perito.
    Solo alertas — no evidencia original. La evidencia vive en Zona 1.
    """
    await _audit("VIEW_ALERTS", actor, "case", case_id)
    results_path = os.path.join(RESULTS_STORE_PATH, case_id, "alerts.json")
    if not os.path.exists(results_path):
        raise HTTPException(404, f"No hay resultados para caso {case_id}")
    import json
    with open(results_path) as f:
        alerts = json.load(f)
    return {"case_id": case_id, "alerts": alerts}


@app.post("/cases/{case_id}/alerts/{alert_id}/validate")
async def validate_alert(
    case_id: str,
    alert_id: str,
    validation: AlertValidation,
    actor: dict = Depends(_require_auth),
):
    """
    El perito valida o descarta una alerta.
    Esta es la acción más importante — el humano firma.
    Solo peritos senior o supervisores pueden validar.
    """
    if actor.get("role") not in {"perito_senior", "supervisor"}:
        raise HTTPException(403, "Solo peritos senior pueden validar alertas")

    if validation.decision not in {"VALIDATED", "FALSE_POSITIVE"}:
        raise HTTPException(400, "Decisión inválida")

    await _audit(
        "ALERT_VALIDATED",
        actor,
        "alert",
        alert_id,
        details={
            "case_id": case_id,
            "decision": validation.decision,
            "notes": validation.notes,
        }
    )

    # TODO: actualizar estado en PostgreSQL Zona 3
    return {
        "alert_id": alert_id,
        "case_id": case_id,
        "decision": validation.decision,
        "validated_by": actor["sub"],
        "validated_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/cases/{case_id}/graph")
async def get_case_graph(case_id: str, actor: dict = Depends(_require_auth)):
    """
    Grafo de relaciones del caso (ya calculado en Zona 1, solo se sirve aquí).
    Formato: GraphResponse del knowledge-service — nodes, edges, source,
    degraded, kb_version. Es lo que consume el visualizador.
    """
    await _audit("VIEW_GRAPH", actor, "case", case_id)
    graph_path = os.path.join(RESULTS_STORE_PATH, case_id, "graph.json")
    if not os.path.exists(graph_path):
        raise HTTPException(404, "Grafo no disponible")
    import json
    with open(graph_path) as f:
        graph = json.load(f)
    graph["case_id"] = case_id
    return graph


@app.get("/cases/{case_id}/graph/view", response_class=HTMLResponse)
async def get_case_graph_view(case_id: str):
    """
    Visualizador del grafo. Sirve solo el armazón HTML — no lleva datos del
    caso — porque una navegación de navegador no puede portar el bearer token.
    La página pide `/cases/{id}/graph` con el token de sesión, y ese endpoint sí
    exige autenticación y queda auditado.

    El visualizador no tiene dependencias externas: en air-gap no hay CDN del
    que traer una librería de grafos.
    """
    viewer = STATIC_DIR / "graph.html"
    if not viewer.exists():
        raise HTTPException(500, "Visualizador no desplegado")
    html = viewer.read_text(encoding="utf-8")
    return HTMLResponse(
        html.replace("<body>", f'<body data-endpoint="/cases/{case_id}/graph">'),
        headers={
            # El visualizador es autocontenido: sin orígenes externos permitidos.
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"
            ),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


async def _audit(action: str, actor: dict, resource_type: str, resource_id: str, details: dict = {}) -> None:
    payload = {
        "event_type": f"PERITO_{action}",
        "actor_id": actor.get("sub", "unknown"),
        "actor_role": actor.get("role", "unknown"),
        "resource_type": resource_type,
        "resource_id": resource_id,
        "action": action,
        "zone": "zona3",
        "details": details,
    }
    try:
        async with httpx.AsyncClient() as client:
            await client.post(f"{AUDIT_SERVICE_URL}/audit/log", json=payload)
    except Exception:
        pass
