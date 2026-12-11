import os
from hashlib import sha256
from hmac import compare_digest, digest
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response

VISITOR_COOKIE = "__Host-ai-builder-visitor"


def configure_public_access(app: FastAPI) -> None:
    secret = os.environ.get("APP_VISITOR_SECRET", "") if os.getenv("APP_MODE") == "public" else ""
    if os.getenv("APP_MODE") == "public" and len(secret) < 32:
        raise RuntimeError("Public mode requires a random APP_VISITOR_SECRET of at least 32 characters.")
    app.state.visitor_secret = secret.encode()


def visitor_id(request: Request) -> str | None:
    secret = request.app.state.visitor_secret
    if not secret:
        return None
    token = request.cookies.get(VISITOR_COOKIE, "")
    visitor, _, signature = token.partition(".")
    if len(visitor) == 32 and len(signature) == 64 and token.isascii():
        expected = digest(secret, visitor.encode(), sha256).hex()
        if compare_digest(signature, expected):
            return visitor
    raise HTTPException(status_code=428, detail="请重新打开聊天页，启用 Cookie 后再试。")


def open_visitor_session(request: Request, response: Response) -> str | None:
    try:
        return visitor_id(request)
    except HTTPException:
        visitor = uuid4().hex
        signature = digest(request.app.state.visitor_secret, visitor.encode(), sha256).hex()
        response.set_cookie(
            VISITOR_COOKIE, f"{visitor}.{signature}", max_age=365 * 24 * 60 * 60,
            secure=True, httponly=True, samesite="lax",
        )
        return visitor
