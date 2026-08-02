"""
Persistencia de corridas, mensajes y broadcasts.

SQLite local por defecto (el pod tiene rootfs de solo lectura, así que la ruta
por defecto cae en /tmp, que es emptyDir). En producción se apunta a PostgreSQL
con `RUNTIME_DSN`; el contrato de esta capa no cambia — es la misma idea de
repositorio del demo: cambiar la fuente no obliga a reescribir los agentes.

Nota: esto NO es el audit log. El audit log vive en audit-service con cadena de
hash y es el registro que vale jurídicamente. Esto es el tablero operativo.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path

from app.schemas import AgentMessage, AgentRun, Broadcast, BroadcastReply, ToolCall

DB_PATH = Path(os.getenv("RUNTIME_DB_PATH", "/tmp/agent-runtime.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    case_id TEXT,
    plan_id TEXT,
    task_id TEXT,
    trigger TEXT,
    actor_id TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    ok INTEGER NOT NULL,
    summary TEXT,
    citations TEXT,
    tool_calls TEXT,
    model_version TEXT,
    kb_version TEXT,
    degraded INTEGER DEFAULT 0,
    degraded_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_agent ON agent_runs(agent_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_case ON agent_runs(case_id, started_at DESC);

CREATE TABLE IF NOT EXISTS agent_messages (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    case_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    tool_calls TEXT,
    actor_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msgs ON agent_messages(agent_id, case_id, created_at);

CREATE TABLE IF NOT EXISTS broadcasts (
    id TEXT PRIMARY KEY,
    message TEXT NOT NULL,
    case_id TEXT,
    actor_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS broadcast_replies (
    id TEXT PRIMARY KEY,
    broadcast_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    ok INTEGER NOT NULL,
    reply TEXT,
    citations TEXT,
    finished_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_replies ON broadcast_replies(broadcast_id);
"""


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _tool_calls(raw: str | None) -> list[ToolCall]:
    if not raw:
        return []
    return [ToolCall(**item) for item in json.loads(raw)]


class RuntimeStore:
    """Acceso serializado a SQLite. Una sola conexión, lock explícito."""

    def __init__(self, path: Path = DB_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # --- Corridas ------------------------------------------------------------

    def insert_run(self, run: AgentRun) -> AgentRun:
        with self._lock:
            self._conn.execute(
                """INSERT INTO agent_runs
                   (id, agent_id, case_id, plan_id, task_id, trigger, actor_id,
                    started_at, finished_at, ok, summary, citations, tool_calls,
                    model_version, kb_version, degraded, degraded_reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run.id, run.agent_id, run.case_id, run.plan_id, run.task_id,
                    run.trigger, run.actor_id, run.started_at, run.finished_at,
                    int(run.ok), run.summary, _dumps(run.citations),
                    _dumps([tc.model_dump() for tc in run.tool_calls]),
                    run.model_version, run.kb_version,
                    int(run.degraded), run.degraded_reason,
                ),
            )
            self._conn.commit()
        return run

    def runs(self, agent_id: str | None = None, case_id: str | None = None, limit: int = 50) -> list[AgentRun]:
        clauses, params = [], []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if case_id:
            clauses.append("case_id = ?")
            params.append(case_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM agent_runs {where} ORDER BY started_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [
            AgentRun(
                id=r["id"], agent_id=r["agent_id"], case_id=r["case_id"],
                plan_id=r["plan_id"], task_id=r["task_id"], trigger=r["trigger"] or "manual",
                actor_id=r["actor_id"], started_at=r["started_at"], finished_at=r["finished_at"],
                ok=bool(r["ok"]), summary=r["summary"] or "",
                citations=json.loads(r["citations"] or "[]"),
                tool_calls=_tool_calls(r["tool_calls"]),
                model_version=r["model_version"] or "", kb_version=r["kb_version"] or "",
                degraded=bool(r["degraded"]), degraded_reason=r["degraded_reason"],
            )
            for r in rows
        ]

    def last_run(self, agent_id: str) -> AgentRun | None:
        runs = self.runs(agent_id=agent_id, limit=1)
        return runs[0] if runs else None

    # --- Mensajes ------------------------------------------------------------

    def insert_message(self, message: AgentMessage) -> AgentMessage:
        with self._lock:
            self._conn.execute(
                """INSERT INTO agent_messages
                   (id, agent_id, case_id, role, content, tool_calls, actor_id, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    message.id, message.agent_id, message.case_id, message.role,
                    message.content, _dumps([tc.model_dump() for tc in message.tool_calls]),
                    message.actor_id, message.created_at,
                ),
            )
            self._conn.commit()
        return message

    def messages(self, agent_id: str, case_id: str | None = None, limit: int = 60) -> list[AgentMessage]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM agent_messages
                   WHERE agent_id = ? AND (case_id IS ? OR ? IS NULL)
                   ORDER BY created_at ASC LIMIT ?""",
                (agent_id, case_id, case_id, limit),
            ).fetchall()
        return [
            AgentMessage(
                id=r["id"], agent_id=r["agent_id"], case_id=r["case_id"], role=r["role"],
                content=r["content"], tool_calls=_tool_calls(r["tool_calls"]),
                actor_id=r["actor_id"], created_at=r["created_at"],
            )
            for r in rows
        ]

    # --- Broadcasts ----------------------------------------------------------

    def insert_broadcast(self, broadcast: Broadcast) -> Broadcast:
        with self._lock:
            self._conn.execute(
                "INSERT INTO broadcasts (id, message, case_id, actor_id, created_at) VALUES (?,?,?,?,?)",
                (broadcast.id, broadcast.message, broadcast.case_id, broadcast.actor_id, broadcast.created_at),
            )
            self._conn.commit()
        return broadcast

    def insert_reply(self, reply: BroadcastReply) -> BroadcastReply:
        with self._lock:
            self._conn.execute(
                """INSERT INTO broadcast_replies
                   (id, broadcast_id, agent_id, ok, reply, citations, finished_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    reply.id, reply.broadcast_id, reply.agent_id, int(reply.ok),
                    reply.reply, _dumps(reply.citations), reply.finished_at,
                ),
            )
            self._conn.commit()
        return reply

    def activity(self, case_id: str | None = None, limit: int = 40) -> list[dict]:
        """Feed unificado de corridas y turnos — es lo que se pinta en el tablero."""
        runs = self.runs(case_id=case_id, limit=limit)
        return [
            {
                "kind": "run",
                "at": run.started_at,
                "agent_id": run.agent_id,
                "ok": run.ok,
                "summary": run.summary,
                "case_id": run.case_id,
                "degraded": run.degraded,
                "citations": run.citations,
            }
            for run in runs
        ]
