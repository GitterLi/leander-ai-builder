from pathlib import Path

from fastapi.responses import HTMLResponse

PAGES = (
    ("/", "聊天"),
    ("/docs", "API 文档"),
    ("/history", "调用记录"),
)
NAVIGATION_STYLES = '<link rel="stylesheet" href="/assets/navigation.css">'


def site_header(current: str) -> str:
    links = []
    for path, label in PAGES:
        active = ' aria-current="page"' if path == current else ""
        links.append(f'<a href="{path}"{active}>{label}</a>')
    return (
        '<header class="site-header">'
        '<a class="site-brand" href="/" aria-label="Leander’s AI Builder，返回聊天">'
        '<span class="site-brand-mark" aria-hidden="true">L</span>'
        '<span>Leander’s AI Builder</span></a>'
        '<nav class="site-nav" aria-label="站点导航">'
        + "".join(links) + "</nav></header>"
    )


def navigable_page(path: Path, current: str) -> HTMLResponse:
    html = path.read_text(encoding="utf-8")
    html = html.replace("</head>", NAVIGATION_STYLES + "\n</head>", 1)
    return HTMLResponse(html.replace("<!-- site-navigation -->", site_header(current), 1))
