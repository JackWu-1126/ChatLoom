import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR, PRODUCT_NAME, check_production_settings
from . import journeys
from .db import prepare_database
from .routers import accounts, admin, ai_admin, campaign_admin, campaign_public, growth, public, service

STATIC_DIR = Path(__file__).resolve().parent / "static"
FRONTEND_DIST = BASE_DIR.parent / "frontend" / "dist"

check_production_settings()
# Multi-process deployments run `alembic upgrade head` once before starting and set CHATLOOM_AUTO_MIGRATE=0.
if os.environ.get("CHATLOOM_AUTO_MIGRATE", "1") != "0":
    prepare_database()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    journeys.start_scheduler()
    yield
    journeys.stop_scheduler()


app = FastAPI(title=f"{PRODUCT_NAME} API", lifespan=lifespan)
# The WebChat widget is embedded on other sites, so its public endpoints accept any origin.
# Admin endpoints are protected by the X-Admin-Token header, not by cookies.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(accounts.public)
app.include_router(accounts.admin)
app.include_router(admin.router)
app.include_router(ai_admin.router)
app.include_router(campaign_admin.router)
app.include_router(campaign_public.router)
app.include_router(growth.admin)
app.include_router(service.router)
app.include_router(growth.public)
app.include_router(public.router)


@app.get("/api/health")
def health():
    return {"ok": True, "product": PRODUCT_NAME}


@app.get("/widget.js")
def widget_js():
    return FileResponse(STATIC_DIR / "widget.js", media_type="application/javascript")


@app.get("/webchat/demo/{bot_id}", response_class=HTMLResponse)
def webchat_demo(bot_id: int):
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>WebChat 測試頁</title>
<style>body{{font-family:system-ui,sans-serif;background:#f6f5f2;color:#222;margin:0;padding:40px 16px}}
main{{max-width:640px;margin:auto}}</style></head>
<body><main><h1>WebChat 測試頁</h1><p>右下角就是嵌入網站後的聊天視窗。</p></main>
<script src="/widget.js" data-bot-id="{int(bot_id)}" defer></script></body></html>"""


if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        # Unknown API paths must fail loudly; serving the dashboard HTML there hides the error from the frontend.
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        return FileResponse(FRONTEND_DIST / "index.html")
