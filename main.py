from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from chat import router as chat_router
from chat_history import conversation_router
from chat_history import router as history_router
from chat_jobs import chat_job_lifespan, router as jobs_router
from deployment import configure_public_access
from navigation import NAVIGATION_STYLES, navigable_page, site_header
from search_tool import router as search_tool_router

app = FastAPI(title="Leander's AI Builder API", docs_url=None, lifespan=chat_job_lifespan)
configure_public_access(app)
app.include_router(chat_router)
app.include_router(conversation_router)
app.include_router(history_router)
app.include_router(jobs_router)
app.include_router(search_tool_router)
homepage = Path(__file__).with_name("index.html")
frontend = homepage.with_name("frontend")
app.mount("/assets", StaticFiles(directory=frontend), name="frontend-assets")


@app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def index() -> HTMLResponse:
    return navigable_page(frontend / "chat.html", "/", show_history=not app.state.visitor_secret)


@app.get("/docs", include_in_schema=False)
def docs(request: Request) -> HTMLResponse:
    prefix = request.scope.get("root_path", "").rstrip("/")
    page = get_swagger_ui_html(
        openapi_url=prefix + "/openapi.json",
        title=f"{app.title} - Swagger UI",
        oauth2_redirect_url=prefix + "/docs/oauth2-redirect",
    )
    html = page.body.decode("utf-8").replace("</head>", NAVIGATION_STYLES + "\n</head>", 1)
    header = site_header("/docs", show_history=not app.state.visitor_secret)
    return HTMLResponse(html.replace("<body>", '<body class="docs-page">\n' + header, 1))


@app.get("/docs/oauth2-redirect", include_in_schema=False)
def docs_oauth_redirect() -> HTMLResponse:
    return get_swagger_ui_oauth2_redirect_html()


@app.get("/greeting", include_in_schema=False)
def greeting() -> FileResponse:
    return FileResponse(homepage, media_type="text/html; charset=utf-8")


@app.get("/hello", response_class=PlainTextResponse)
def hello(name: Annotated[str, Query(min_length=1)]) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="请输入名字")
    return f"hello, {name}"
