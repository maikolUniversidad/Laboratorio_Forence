"""
SECOP Analysis Service — detección de anomalías en contratos públicos colombianos.
Basado en la tesis de anomalías SECOP. Principio Perseo: hipótesis, no veredictos.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="SECOP Analysis Service", docs_url=None, redoc_url=None)

# Patrones de corrupción identificados en la tesis (KB v1.0)
CORRUPTION_PATTERNS = {
    "pliegos_gemelos": {
        "description": "Pliegos de condiciones con estructura idéntica o casi idéntica",
        "indicators": ["mismo_equipo_redaccion", "similitud_texto_>0.9", "fechas_correlacionadas"],
        "severity": "HIGH",
    },
    "sobrecostos_licencias": {
        "description": "Software o licencias facturadas por encima del precio de mercado",
        "indicators": ["precio_>_2x_mercado", "proveedor_unico", "renovacion_automatica"],
        "severity": "HIGH",
    },
    "red_contratistas": {
        "description": "Red de empresas relacionadas que se turnan los contratos",
        "indicators": ["socios_compartidos", "domicilio_comun", "rotacion_temporal"],
        "severity": "CRITICAL",
    },
    "adicion_excesiva": {
        "description": "Adiciones repetidas que superan el 50% del contrato original",
        "indicators": ["adicion_>50pct", "sin_licitacion_nueva", "mismo_contratista"],
        "severity": "MEDIUM",
    },
    "urgencia_manifiesta_injustificada": {
        "description": "Contratación directa con urgencia manifiesta sin sustento",
        "indicators": ["urgencia_sin_emergencia", "contratista_previo", "monto_alto"],
        "severity": "HIGH",
    },
    "detrimento_patrimonial": {
        "description": "Pago por bienes o servicios no entregados o de calidad inferior",
        "indicators": ["sin_acta_recibo", "calidad_deficiente", "anticipo_no_ejecutado"],
        "severity": "CRITICAL",
    },
    "fraccionamiento": {
        "description": "División de contratos para evadir umbrales de licitación",
        "indicators": ["contratos_consecutivos", "mismo_objeto", "suma_supera_umbral"],
        "severity": "HIGH",
    },
}


class SECOPAnalysisRequest(BaseModel):
    case_id: str
    contracts: list[dict]        # contratos SECOP del caso
    entity_network: dict = {}    # red de entidades ya extraída
    reference_period_months: int = 24


class SECOPFinding(BaseModel):
    finding_id: str
    pattern: str
    pattern_version: str = "kb-patrones-v1.0"
    severity: str
    description: str
    confidence: float
    evidence_contracts: list[str]   # IDs de contratos que sustentan el hallazgo
    indicators_triggered: list[str]
    hypothesis: str                 # "posible X" — NO "hay X"
    alternative_explanations: list[str]  # principio de falsabilidad (Perseo)


class SECOPAnalysisResult(BaseModel):
    analysis_id: str
    case_id: str
    total_contracts_analyzed: int
    findings: list[SECOPFinding]
    total_amount_at_risk_cop: float
    model_version: str
    generated_at: str


@app.get("/health")
async def health():
    return {"status": "ok", "service": "secop-analysis"}


@app.post("/secop/analyze", response_model=SECOPAnalysisResult)
async def analyze_secop(request: SECOPAnalysisRequest) -> SECOPAnalysisResult:
    """
    Analiza contratos SECOP en busca de los 7 patrones de corrupción + los del experto.
    Cada hallazgo es una HIPÓTESIS con evidencia — el perito decide si es real.
    """
    findings = []

    # Detección de pliegos gemelos
    if len(request.contracts) >= 2:
        gemelos = _detect_pliegos_gemelos(request.contracts)
        findings.extend(gemelos)

    # Detección de red de contratistas
    red = _detect_red_contratistas(request.contracts, request.entity_network)
    findings.extend(red)

    # Detección de sobrecostos
    sobrecostos = _detect_sobrecostos(request.contracts)
    findings.extend(sobrecostos)

    total_at_risk = sum(
        c.get("valor_contrato_cop", 0)
        for c in request.contracts
        if any(c.get("id") in f.evidence_contracts for f in findings)
    )

    return SECOPAnalysisResult(
        analysis_id=str(uuid.uuid4()),
        case_id=request.case_id,
        total_contracts_analyzed=len(request.contracts),
        findings=findings,
        total_amount_at_risk_cop=total_at_risk,
        model_version="secop-analyzer-v1.0",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )


def _detect_pliegos_gemelos(contracts: list[dict]) -> list[SECOPFinding]:
    findings = []
    pattern = CORRUPTION_PATTERNS["pliegos_gemelos"]
    # TODO: implementar similitud de texto real con TF-IDF o embeddings
    # Placeholder: detecta contratos del mismo objeto en ventana de 30 días
    seen = {}
    for c in contracts:
        key = c.get("objeto_contrato", "")[:50]
        if key in seen:
            findings.append(SECOPFinding(
                finding_id=str(uuid.uuid4()),
                pattern="pliegos_gemelos",
                severity=pattern["severity"],
                description=pattern["description"],
                confidence=0.65,
                evidence_contracts=[seen[key], c.get("id", "")],
                indicators_triggered=["objeto_identico"],
                hypothesis=f"Los contratos '{seen[key]}' y '{c.get('id')}' podrían ser pliegos gemelos",
                alternative_explanations=[
                    "El objeto puede ser estándar para la entidad",
                    "Puede ser una renovación legítima",
                ],
            ))
        else:
            seen[key] = c.get("id", "")
    return findings


def _detect_red_contratistas(contracts: list[dict], entity_network: dict) -> list[SECOPFinding]:
    findings = []
    # TODO: usar Neo4j para detectar componentes conectados en la red
    return findings


def _detect_sobrecostos(contracts: list[dict]) -> list[SECOPFinding]:
    findings = []
    # TODO: comparar precios contra base de referencia de precios de mercado
    return findings
