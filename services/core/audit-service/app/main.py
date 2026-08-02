"""
Audit Service — log de auditoría WORM con hash chain.
Cada evento es inmutable. La cadena de hashes detecta cualquier manipulación.
Principio Perseo: trazabilidad total, cadena de custodia completa.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST
from starlette.responses import Response

app = FastAPI(title="Audit Service", docs_url=None, redoc_url=None)

audit_events_total = Counter("audit_events_total", "Total audit events written", ["event_type", "zone"])

ZONE = os.getenv("ZONE", "zona1")
AUDIT_HASH_CHAIN = os.getenv("AUDIT_HASH_CHAIN", "true").lower() == "true"
WORM_LOG_PATH = os.getenv("WORM_AUDIT_PATH", "/var/lib/audit/worm")

_last_hash: str = "GENESIS"  # hash inicial de la cadena


class AuditEvent(BaseModel):
    event_type: str
    actor_id: str
    actor_role: str
    resource_type: str
    resource_id: str
    action: str
    details: dict = {}
    case_id: str | None = None
    evidence_id: str | None = None
    ip_address: str | None = None
    zone: str | None = None


class AuditRecord(BaseModel):
    id: str
    event: AuditEvent
    timestamp: str
    zone: str
    previous_hash: str
    event_hash: str


@app.get("/health")
async def health():
    return {"status": "ok", "zone": ZONE}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/audit/log", response_model=AuditRecord)
async def log_event(event: AuditEvent) -> AuditRecord:
    """
    Registra un evento de auditoría. Inmutable una vez escrito.
    El hash encadena este evento con el anterior (WORM chain).
    """
    global _last_hash

    record_id = str(uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()
    zone = event.zone or ZONE

    event_data = {
        "id": record_id,
        "timestamp": timestamp,
        "zone": zone,
        "event": event.model_dump(),
        "previous_hash": _last_hash,
    }

    event_bytes = json.dumps(event_data, sort_keys=True, default=str).encode()
    event_hash = _chain_hash(_last_hash, event_bytes)
    event_data["event_hash"] = event_hash

    record = AuditRecord(
        id=record_id,
        event=event,
        timestamp=timestamp,
        zone=zone,
        previous_hash=_last_hash,
        event_hash=event_hash,
    )

    # Escritura WORM
    await _write_worm(event_data)

    _last_hash = event_hash
    audit_events_total.labels(event_type=event.event_type, zone=zone).inc()
    return record


@app.get("/audit/verify")
async def verify_chain():
    """Verifica la integridad de la cadena de hashes del log."""
    is_valid = await _verify_worm_chain()
    return {"chain_valid": is_valid, "last_hash": _last_hash}


def _chain_hash(previous_hash: str, event_data: bytes) -> str:
    h = hashlib.sha3_256()
    h.update(previous_hash.encode())
    h.update(event_data)
    return h.hexdigest()


async def _write_worm(record: dict) -> None:
    """Escribe al log WORM. En producción: append-only a volumen WORM."""
    os.makedirs(WORM_LOG_PATH, exist_ok=True)
    log_file = os.path.join(WORM_LOG_PATH, f"audit-{datetime.now().strftime('%Y%m%d')}.jsonl")
    with open(log_file, "a") as f:
        f.write(json.dumps(record, default=str) + "\n")


async def _verify_worm_chain() -> bool:
    """Lee el log y re-verifica cada hash de la cadena."""
    try:
        import glob
        log_files = sorted(glob.glob(os.path.join(WORM_LOG_PATH, "audit-*.jsonl")))
        current_hash = "GENESIS"
        for log_file in log_files:
            with open(log_file) as f:
                for line in f:
                    record = json.loads(line)
                    event_bytes = json.dumps(
                        {k: v for k, v in record.items() if k != "event_hash"},
                        sort_keys=True, default=str
                    ).encode()
                    expected = _chain_hash(current_hash, event_bytes)
                    if expected != record.get("event_hash"):
                        return False
                    current_hash = record["event_hash"]
        return True
    except Exception:
        return False
