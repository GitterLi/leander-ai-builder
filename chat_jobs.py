import asyncio
import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel

from chat import ChatRequest, build_chat_response
from chat_history import (
    ConversationTurn, chat_visitor, history_db, insert_chat, read_turns,
    refund_chat, require_conversation_owner, reserve_chat,
)

router = APIRouter(tags=["chat jobs"])
logger = logging.getLogger("uvicorn.error")


class NewChatJob(ChatRequest):
    job_id: UUID
    conversation_id: UUID


class ChatJob(BaseModel):
    id: UUID
    conversation_id: UUID
    question: str
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None


class ConversationState(BaseModel):
    turns: list[ConversationTurn]
    job: ChatJob | None


def run_job(job_id: str) -> None:
    with history_db() as connection:
        claimed = connection.execute("""
            UPDATE chat_jobs SET status = 'running', runner_pid = ?
            WHERE id = ? AND status = 'queued'
        """, (os.getpid(), job_id))
        if claimed.rowcount != 1:
            return
        row = connection.execute("SELECT request_json FROM chat_jobs WHERE id = ?", (job_id,)).fetchone()

    try:
        request = ChatRequest.model_validate_json(row["request_json"])
        response = build_chat_response(request)
        with history_db() as connection:
            insert_chat(connection, request.question, response.model_dump_json(), request.conversation_id)
            connection.execute("""
                UPDATE chat_jobs SET status = 'succeeded', runner_pid = NULL WHERE id = ?
            """, (job_id,))
            settle_job_quota(connection, job_id)
    except HTTPException as error:
        detail = error.detail
        message = detail.get("message") if isinstance(detail, dict) else detail
        report_failure(job_id, message if isinstance(message, str) else "问答请求失败。")
    except Exception:
        logger.exception("Chat job %s failed", job_id)
        report_failure(job_id, "后台任务失败，可以重新发送。")


def settle_job_quota(connection: sqlite3.Connection, job_id: str, *, refund: bool = False) -> None:
    if refund:
        reservation = connection.execute(
            "SELECT visitor_id, day FROM pending_chat_quota WHERE job_id = ?", (job_id,),
        ).fetchone()
        if reservation:
            refund_chat(connection, reservation["visitor_id"], reservation["day"])
    connection.execute("DELETE FROM pending_chat_quota WHERE job_id = ?", (job_id,))


def report_failure(job_id: str, message: str) -> None:
    with history_db() as connection:
        connection.execute("""
            UPDATE chat_jobs SET status = 'failed', error = ?, runner_pid = NULL
            WHERE id = ?
        """, (message, job_id))
        settle_job_quota(connection, job_id, refund=True)


def recover_queued_jobs() -> list[str]:
    with history_db() as connection:
        running = connection.execute("SELECT id, runner_pid FROM chat_jobs WHERE status = 'running'").fetchall()
        for job in running:
            try:
                os.kill(job["runner_pid"], 0)
            except ProcessLookupError:
                stopped = connection.execute("""
                    UPDATE chat_jobs SET status = 'failed', error = ?, runner_pid = NULL
                    WHERE id = ? AND runner_pid = ?
                """, ("服务此前停止，任务未完成。可以重新发送。", job["id"], job["runner_pid"]))
                if stopped.rowcount:
                    settle_job_quota(connection, job["id"], refund=True)
            except PermissionError:
                continue
        queued = connection.execute("SELECT id FROM chat_jobs WHERE status = 'queued' ORDER BY created_at")
        return [row["id"] for row in queued]


@asynccontextmanager
async def chat_job_lifespan(app: FastAPI):
    executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="chat-job")
    app.state.chat_executor = executor
    try:
        for job_id in recover_queued_jobs():
            executor.submit(run_job, job_id)
        yield
    finally:
        await asyncio.to_thread(executor.shutdown, wait=True, cancel_futures=True)


@router.post("/chat/jobs", status_code=202, summary="提交后台问答")
def submit_job(payload: NewChatJob, request: Request, visitor: Annotated[str | None, Depends(chat_visitor)]) -> ChatJob:
    job_id, conversation_id = str(payload.job_id), str(payload.conversation_id)
    request_json = payload.model_dump_json(exclude={"job_id"})
    with history_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute("SELECT * FROM chat_jobs WHERE id = ?", (job_id,)).fetchone()
        if existing is not None:
            require_conversation_owner(connection, existing["conversation_id"], visitor)
            if existing["request_json"] != request_json:
                raise HTTPException(status_code=409, detail="此任务 ID 已用于另一条消息。")
            return ChatJob.model_validate(dict(existing))
        require_conversation_owner(connection, conversation_id, visitor, claim=True)
        active = connection.execute("""
            SELECT id FROM chat_jobs WHERE conversation_id = ? AND status IN ('queued', 'running')
        """, (conversation_id,)).fetchone()
        if active is not None:
            raise HTTPException(status_code=409, detail="这个会话已有任务在运行。")
        if visitor is not None:
            day = reserve_chat(connection, visitor, request)
            connection.execute(
                "INSERT INTO pending_chat_quota (job_id, visitor_id, day) VALUES (?, ?, ?)", (job_id, visitor, day),
            )
        connection.execute("""
            INSERT INTO chat_jobs (id, conversation_id, question, request_json, created_at, status)
            VALUES (?, ?, ?, ?, ?, 'queued')
        """, (job_id, conversation_id, payload.question, request_json, datetime.now(timezone.utc).isoformat()))
    request.app.state.chat_executor.submit(run_job, job_id)
    return ChatJob(
        id=payload.job_id, conversation_id=payload.conversation_id, question=payload.question,
        status="queued", error=None,
    )


@router.get("/chat/jobs/{job_id}", summary="查看后台问答状态")
def get_job(job_id: UUID, response: Response, visitor: Annotated[str | None, Depends(chat_visitor)]) -> ChatJob:
    response.headers["Cache-Control"] = "no-store"
    with history_db() as connection:
        row = connection.execute("SELECT * FROM chat_jobs WHERE id = ?", (str(job_id),)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="找不到这条后台任务。")
        require_conversation_owner(connection, row["conversation_id"], visitor)
    return ChatJob.model_validate(dict(row))


@router.get("/conversations/{conversation_id}/state", summary="恢复聊天消息和当前后台任务")
def conversation_state(
    conversation_id: UUID, response: Response, visitor: Annotated[str | None, Depends(chat_visitor)],
) -> ConversationState:
    response.headers["Cache-Control"] = "no-store"
    with history_db() as connection:
        connection.execute("BEGIN")
        require_conversation_owner(connection, str(conversation_id), visitor)
        turns = read_turns(connection, conversation_id)
        row = connection.execute("""
            SELECT * FROM chat_jobs WHERE conversation_id = ? ORDER BY created_at DESC LIMIT 1
        """, (str(conversation_id),)).fetchone()
    return ConversationState(turns=turns, job=ChatJob.model_validate(dict(row)) if row else None)
