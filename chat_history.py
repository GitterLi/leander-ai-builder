import ipaddress
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from billing import BillingEstimate
from navigation import navigable_page

HISTORY_DIRECTORY = Path(os.environ.get("CHAT_HISTORY_DIR") or Path(__file__).with_name(".history"))
PAGE_SIZE = 30


def require_local_request(request: Request) -> None:
    if getattr(request.state, "public_site_authenticated", False):
        return
    try:
        client_is_local = request.client and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        client_is_local = False
    if not client_is_local or request.url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="问答历史仅在本机可查看")


router = APIRouter(dependencies=[Depends(require_local_request)], include_in_schema=False)
conversation_router = APIRouter(dependencies=[Depends(require_local_request)], tags=["conversations"])


class Source(BaseModel):
    title: str
    url: str


class ConversationSummary(BaseModel):
    id: UUID
    title: str
    updated_at: datetime
    active: bool


class ConversationTurn(BaseModel):
    question: str
    answer: str
    created_at: datetime
    sources: list[Source]
    model: str | None = None
    usage: dict | None = None
    billing: BillingEstimate | None = None


@contextmanager
def history_db():
    HISTORY_DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(HISTORY_DIRECTORY / "chats.sqlite3")) as connection:
        connection.row_factory = sqlite3.Row
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS chats (
                    id INTEGER PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    question TEXT NOT NULL,
                    response_json TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    chat_id INTEGER PRIMARY KEY REFERENCES chats(id),
                    conversation_id TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS conversation_turns_by_conversation
                ON conversation_turns (conversation_id, chat_id)
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS chat_jobs (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    runner_pid INTEGER,
                    error TEXT
                )
            """)
            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_job_per_conversation
                ON chat_jobs (conversation_id) WHERE status IN ('queued', 'running')
            """)
            yield connection


def insert_chat(connection: sqlite3.Connection, question: str, response_json: str,
                conversation_id: UUID | None = None) -> None:
    insert = connection.execute(
        "INSERT INTO chats (created_at, question, response_json) VALUES (?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), question, response_json),
    )
    if conversation_id is not None:
        connection.execute(
            "INSERT INTO conversation_turns (chat_id, conversation_id) VALUES (?, ?)",
            (insert.lastrowid, str(conversation_id)),
        )


def save_chat(question: str, response_json: str, conversation_id: UUID | None = None) -> None:
    with history_db() as connection:
        insert_chat(connection, question, response_json, conversation_id)


def conversation_context(conversation_id: UUID) -> list[dict[str, str]]:
    with history_db() as connection:
        rows = connection.execute("""
            SELECT chats.question, json_extract(chats.response_json, '$.answer') AS answer
            FROM conversation_turns JOIN chats ON chats.id = conversation_turns.chat_id
            WHERE conversation_turns.conversation_id = ?
            ORDER BY chats.id DESC LIMIT 12
        """, (str(conversation_id),)).fetchall()
    return [
        message for row in reversed(rows) for message in (
            {"role": "user", "content": row["question"]},
            {"role": "assistant", "content": row["answer"]},
        )
    ]


@conversation_router.get("/conversations", summary="列出本机聊天会话")
def list_conversations(response: Response) -> list[ConversationSummary]:
    response.headers["Cache-Control"] = "no-store"
    with history_db() as connection:
        rows = connection.execute("""
            WITH entries AS (
                SELECT turns.conversation_id, chats.question, chats.created_at, 0 AS active
                FROM conversation_turns AS turns JOIN chats ON chats.id = turns.chat_id
                UNION ALL
                SELECT conversation_id, question, created_at, status IN ('queued', 'running')
                FROM chat_jobs WHERE status != 'succeeded'
            ), summaries AS (
                SELECT conversation_id AS id, question AS title,
                    MAX(created_at) OVER (PARTITION BY conversation_id) AS updated_at,
                    MAX(active) OVER (PARTITION BY conversation_id) AS active,
                    ROW_NUMBER() OVER (PARTITION BY conversation_id ORDER BY created_at) AS position
                FROM entries
            )
            SELECT id, title, updated_at, active FROM summaries WHERE position = 1
            ORDER BY updated_at DESC
        """).fetchall()
    return [ConversationSummary.model_validate(dict(row)) for row in rows]


@conversation_router.get("/conversations/{conversation_id}", summary="读取本机聊天消息")
def get_conversation(conversation_id: UUID, response: Response) -> list[ConversationTurn]:
    response.headers["Cache-Control"] = "no-store"
    with history_db() as connection:
        return read_turns(connection, conversation_id)


def read_turns(connection: sqlite3.Connection, conversation_id: UUID) -> list[ConversationTurn]:
    rows = connection.execute("""
        SELECT chats.question, chats.created_at,
            json_extract(chats.response_json, '$.answer') AS answer,
            json_extract(chats.response_json, '$.sources') AS sources,
            json_extract(chats.response_json, '$.model') AS model,
            json_extract(chats.response_json, '$.usage') AS usage,
            json_extract(chats.response_json, '$.billing') AS billing
        FROM conversation_turns JOIN chats ON chats.id = conversation_turns.chat_id
        WHERE conversation_turns.conversation_id = ? ORDER BY chats.id
    """, (str(conversation_id),)).fetchall()
    return [
        ConversationTurn(
            question=row["question"], answer=row["answer"], created_at=row["created_at"],
            sources=json.loads(row["sources"] or "[]"),
            model=row["model"],
            usage=json.loads(row["usage"]) if row["usage"] else None,
            billing=json.loads(row["billing"]) if row["billing"] else None,
        )
        for row in rows
    ]


@router.get("/history")
def history_page() -> HTMLResponse:
    return navigable_page(Path(__file__).with_name("history.html"), "/history")


@router.get("/history/records")
def list_history(response: Response, before: Annotated[int | None, Query(gt=0)] = None) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with history_db() as connection:
        if before is None:
            rows = connection.execute(
                "SELECT id, created_at, question FROM chats ORDER BY id DESC LIMIT ?",
                (PAGE_SIZE + 1,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, created_at, question FROM chats WHERE id < ? ORDER BY id DESC LIMIT ?",
                (before, PAGE_SIZE + 1),
            ).fetchall()
    return {
        "records": [dict(row) for row in rows[:PAGE_SIZE]],
        "next_before": rows[PAGE_SIZE - 1]["id"] if len(rows) > PAGE_SIZE else None,
    }


@router.get("/history/records/{record_id}")
def get_history(record_id: int, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with history_db() as connection:
        row = connection.execute(
            "SELECT id, created_at, question, response_json FROM chats WHERE id = ?", (record_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="找不到这条问答记录")
    return {
        "id": row["id"], "created_at": row["created_at"], "question": row["question"],
        "response": json.loads(row["response_json"]),
    }
