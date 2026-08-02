"""
ATLAS Orchestrator — Director General del sistema cognitivo (Libro II de Perseo).
Atlas dirige, no analiza. Planifica, asigna, integra, controla y escala al humano.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

app = FastAPI(title="ATLAS Orchestrator", docs_url=None, redoc_url=None)
bearer = HTTPBearer()


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_DEPENDENCIES = "WAITING_DEPENDENCIES"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    ESCALATED_TO_HUMAN = "ESCALATED_TO_HUMAN"


class Task(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    objective: str
    agent_type: str
    depends_on: list[str] = Field(default_factory=list)
    inputs: dict[str, Any] = Field(default_factory=dict)
    expected_output: str
    requires_human_validation: bool = False
    status: TaskStatus = TaskStatus.PENDING
    result: dict | None = None
    trace: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CasePlan(BaseModel):
    plan_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    case_id: str
    objective: str
    questions: list[str]
    tasks: list[Task] = Field(default_factory=list)
    status: str = "PLANNING"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class AnalysisRequest(BaseModel):
    case_id: str
    objective: str
    evidence_ids: list[str]
    priority: str = "NORMAL"
    modules: list[str] = Field(
        default=["forensic_digital", "secop", "multi_case"],
        description="Módulos a activar"
    )


class EscalationEvent(BaseModel):
    plan_id: str
    reason: str
    task_id: str
    context: dict


# En producción: Redis o PostgreSQL para persistencia
_active_plans: dict[str, CasePlan] = {}
_escalations: list[EscalationEvent] = []


@app.get("/health")
async def health():
    return {"status": "ok", "service": "atlas-orchestrator", "active_plans": len(_active_plans)}


@app.post("/atlas/analyze", response_model=CasePlan)
async def initiate_analysis(request: AnalysisRequest):
    """
    Atlas comprende el caso, descompone en tareas y arma el plan de trabajo.
    Ciclo de dirección: Comprende → Planifica → Asigna → Integra → Controla → Rinde cuentas.
    """
    plan = CasePlan(
        case_id=request.case_id,
        objective=request.objective,
        questions=_formulate_questions(request.objective, request.modules),
        tasks=_decompose_into_tasks(request.case_id, request.evidence_ids, request.modules),
    )
    _active_plans[plan.plan_id] = plan

    # Ejecutar de forma asíncrona (en producción: Celery o Kafka)
    # await _execute_plan(plan)

    return plan


@app.get("/atlas/plans/{plan_id}", response_model=CasePlan)
async def get_plan(plan_id: str):
    plan = _active_plans.get(plan_id)
    if not plan:
        raise HTTPException(404, f"Plan {plan_id} no encontrado")
    return plan


@app.get("/atlas/escalations")
async def get_escalations():
    """Listado de items que requieren validación humana."""
    return {"escalations": _escalations, "count": len(_escalations)}


@app.post("/atlas/escalations/{plan_id}/resolve")
async def resolve_escalation(plan_id: str, decision: dict):
    """El perito resuelve un escalamiento. Atlas replanifica desde aquí."""
    plan = _active_plans.get(plan_id)
    if not plan:
        raise HTTPException(404, f"Plan {plan_id} no encontrado")
    # TODO: replanificar con la decisión del perito
    return {"status": "resolved", "plan_id": plan_id}


def _formulate_questions(objective: str, modules: list[str]) -> list[str]:
    """Atlas formula las preguntas que el caso debe responder."""
    questions = [
        "¿Quiénes son los actores principales y cómo se relacionan?",
        "¿Existe evidencia de coordinación entre ellos?",
        "¿Hay coincidencias con otros casos en el acervo?",
    ]
    if "secop" in modules:
        questions.extend([
            "¿Existen anomalías en contratos SECOP relacionados?",
            "¿Hay pliegos con estructura similar (pliegos gemelos)?",
        ])
    if "forensic_digital" in modules:
        questions.extend([
            "¿Qué revela el análisis de comunicaciones y ubicaciones?",
            "¿Hay metadatos EXIF que crucen entre evidencias?",
        ])
    return questions


def _decompose_into_tasks(case_id: str, evidence_ids: list[str], modules: list[str]) -> list[Task]:
    """Descompone el caso en tareas con dependencias explícitas."""
    tasks = []

    # Tarea base: ingesta y normalización (siempre primero)
    t_norm = Task(
        objective="Normalizar toda la evidencia del caso",
        agent_type="normalization-agent",
        inputs={"case_id": case_id, "evidence_ids": evidence_ids},
        expected_output="evidencia_normalizada_por_tipo",
        requires_human_validation=False,
    )
    tasks.append(t_norm)

    # Enriquecimiento (depende de normalización)
    t_enrich = Task(
        objective="Extraer entidades (NER) y resolver alias",
        agent_type="enrichment-agent",
        depends_on=[t_norm.id],
        inputs={"case_id": case_id},
        expected_output="entidades_enriquecidas_y_normalizadas",
    )
    tasks.append(t_enrich)

    # Módulos especializados (en paralelo tras enriquecimiento)
    if "forensic_digital" in modules:
        tasks.append(Task(
            objective="Correlacionar llamadas, ubicaciones, imágenes y metadatos EXIF",
            agent_type="forensic-digital-agent",
            depends_on=[t_enrich.id],
            inputs={"case_id": case_id},
            expected_output="correlaciones_forenses_digitales",
        ))

    if "secop" in modules:
        tasks.append(Task(
            objective="Detectar anomalías SECOP y redes de contratistas",
            agent_type="secop-agent",
            depends_on=[t_enrich.id],
            inputs={"case_id": case_id},
            expected_output="anomalias_secop_y_redes",
        ))

    if "multi_case" in modules:
        tasks.append(Task(
            objective="Cruzar evidencia con todos los casos del acervo",
            agent_type="multi-case-agent",
            depends_on=[t_enrich.id],
            inputs={"case_id": case_id},
            expected_output="conexiones_multicasos",
        ))

    # Generación de alertas (depende de todos los especializados)
    specialized_ids = [t.id for t in tasks if t.agent_type != "normalization-agent" and t.agent_type != "enrichment-agent"]
    tasks.append(Task(
        objective="Clasificar, priorizar y documentar todas las alertas",
        agent_type="alert-agent",
        depends_on=specialized_ids,
        inputs={"case_id": case_id},
        expected_output="alertas_clasificadas_con_score_y_fuentes",
        requires_human_validation=True,  # SIEMPRE requiere validación del perito
    ))

    return tasks
