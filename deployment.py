import base64
import os
from hmac import compare_digest

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse


def configure_public_access(app: FastAPI) -> None:
    if os.getenv("APP_MODE") != "public":
        return

    password = os.getenv("APP_PUBLIC_PASSWORD", "")
    if len(password) < 16 or not password.isascii() or not password.isprintable():
        raise RuntimeError("Public mode requires a printable ASCII APP_PUBLIC_PASSWORD of at least 16 characters.")
    expected = base64.b64encode(f"builder:{password}".encode("ascii"))

    @app.middleware("http")
    async def protect_site(request: Request, call_next):
        if request.url.path == "/healthz" and request.method in {"GET", "HEAD"}:
            return await call_next(request)
        scheme, _, credentials = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic" or not compare_digest(credentials.strip().encode("latin-1"), expected):
            return PlainTextResponse(
                "Sign in to open Leander’s AI Builder.",
                status_code=401,
                headers={
                    "WWW-Authenticate": 'Basic realm="Leander AI Builder", charset="UTF-8"',
                    "Cache-Control": "no-store",
                },
            )

        request.state.public_site_authenticated = True
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        return response
