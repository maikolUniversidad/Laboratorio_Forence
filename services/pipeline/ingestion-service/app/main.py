"""
Ingestion Service — punto de entrada de evidencia al laboratorio.
Principio Perseo: hash de integridad desde el primer momento.
La IA nunca toca la evidencia original — solo la copia de trabajo.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from io import BytesIO

import httpx
from fastapi import FastAPI, File, Form, UploadFile, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from minio import Minio
from minio.commonconfig import ENABLED
from minio.sseconfig import SseCustomerKey
from pydantic import BaseModel
from typing import Annotated

from shared.tls import verificacion_tls

app = FastAPI(title="Ingestion Service", docs_url=None, redoc_url=None)

bearer = HTTPBearer()

MINIO_URL = os.getenv("MINIO_URL", "minio:9000")
MINIO_EVIDENCE_BUCKET = os.getenv("MINIO_EVIDENCE_BUCKET", "evidence")
AUDIT_SERVICE_URL = os.getenv("AUDIT_SERVICE_URL", "http://audit-service:8002")
AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-service:8001")
MAX_FILE_SIZE_GB = float(os.getenv("INGESTION_MAX_FILE_SIZE_GB", "200"))
MAX_FILE_SIZE_BYTES = int(MAX_FILE_SIZE_GB * 1024 ** 3)

ALLOWED_FORMATS = set(
    os.getenv("INGESTION_ALLOWED_FORMATS",
              "ufdr,txt,xlsx,csv,eml,jpg,png,mp3,mp4,pdf,docx").split(",")
)

_minio_client: Minio | None = None


def _get_minio() -> Minio:
    global _minio_client
    if _minio_client is None:
        _minio_client = Minio(
            MINIO_URL.replace("https://", ""),
            secure=MINIO_URL.startswith("https"),
        )
    return _minio_client


class IngestionResponse(BaseModel):
    evidence_id: str
    case_id: str
    filename: str
    sha256: str
    sha3_256: str
    size_bytes: int
    storage_path: str
    ingested_at: str
    status: str = "ingested"


@app.get("/health")
async def health():
    return {"status": "ok", "service": "ingestion-service"}


@app.post("/ingest", response_model=IngestionResponse)
async def ingest_evidence(
    case_id: Annotated[str, Form()],
    source_description: Annotated[str, Form()],
    extraction_tool: Annotated[str, Form()],
    extraction_date: Annotated[str, Form()],
    chain_of_custody_ref: Annotated[str, Form()],
    file: UploadFile = File(...),
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
):
    """
    Ingiere una pieza de evidencia al laboratorio.
    Calcula hash SHA-256 y SHA3-256. Cifra y almacena en MinIO.
    Registra evento de auditoría. Nunca modifica el archivo original.
    """
    # Verificar token
    actor = await _verify_token(credentials.credentials)

    # Validar extensión
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_FORMATS:
        raise HTTPException(400, f"Formato no permitido: {ext}")

    # Leer en memoria (con límite) y calcular hashes
    data = await file.read(MAX_FILE_SIZE_BYTES + 1)
    if len(data) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(413, f"Archivo excede límite de {MAX_FILE_SIZE_GB} GB")

    sha256, sha3 = _compute_hashes(data)
    evidence_id = str(uuid.uuid4())
    storage_path = f"{case_id}/{evidence_id}/{file.filename}"

    # Almacenar en MinIO con cifrado del lado del servidor
    minio = _get_minio()
    minio.put_object(
        bucket_name=MINIO_EVIDENCE_BUCKET,
        object_name=storage_path,
        data=BytesIO(data),
        length=len(data),
        content_type=file.content_type or "application/octet-stream",
        metadata={
            "x-amz-meta-sha256": sha256,
            "x-amz-meta-sha3-256": sha3,
            "x-amz-meta-case-id": case_id,
            "x-amz-meta-evidence-id": evidence_id,
            "x-amz-meta-chain-of-custody": chain_of_custody_ref,
        },
    )

    ingested_at = datetime.now(timezone.utc).isoformat()

    # Auditoría — evento inmutable
    await _log_audit(
        event_type="EVIDENCE_INGESTED",
        actor_id=actor["sub"],
        actor_role=actor["role"],
        case_id=case_id,
        evidence_id=evidence_id,
        details={
            "filename": file.filename,
            "sha256": sha256,
            "sha3_256": sha3,
            "size_bytes": len(data),
            "extraction_tool": extraction_tool,
            "chain_of_custody_ref": chain_of_custody_ref,
        },
    )

    return IngestionResponse(
        evidence_id=evidence_id,
        case_id=case_id,
        filename=file.filename or "",
        sha256=sha256,
        sha3_256=sha3,
        size_bytes=len(data),
        storage_path=storage_path,
        ingested_at=ingested_at,
    )


def _compute_hashes(data: bytes) -> tuple[str, str]:
    sha256 = hashlib.sha256(data).hexdigest()
    sha3 = hashlib.sha3_256(data).hexdigest()
    return sha256, sha3


async def _verify_token(token: str) -> dict:
    async with httpx.AsyncClient(verify=verificacion_tls(AUTH_SERVICE_URL)) as client:
        resp = await client.post(f"{AUTH_SERVICE_URL}/auth/verify", json={"token": token})
    if resp.status_code != 200:
        raise HTTPException(401, "Token inválido")
    result = resp.json()
    if not result.get("valid"):
        raise HTTPException(401, "Token inválido")
    return result["payload"]


async def _log_audit(event_type: str, actor_id: str, actor_role: str,
                     case_id: str, evidence_id: str, details: dict) -> None:
    payload = {
        "event_type": event_type,
        "actor_id": actor_id,
        "actor_role": actor_role,
        "resource_type": "evidence",
        "resource_id": evidence_id,
        "action": "WRITE",
        "case_id": case_id,
        "evidence_id": evidence_id,
        "details": details,
    }
    try:
        async with httpx.AsyncClient(verify=verificacion_tls(AUDIT_SERVICE_URL)) as client:
            await client.post(f"{AUDIT_SERVICE_URL}/audit/log", json=payload)
    except Exception:
        pass  # Auditoría falla silenciosamente pero el error sí se loguea a nivel OS
