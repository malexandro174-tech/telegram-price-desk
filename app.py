"""Локальная веб-витрина. Запуск: python app.py --port 8712"""

import argparse
import os
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from catalog import MAX_FILE
from store import ROOT, Store
import voice


class ChatInput(BaseModel):
    session: str = Field(min_length=8, max_length=80, pattern="^[A-Za-z0-9-]+$")
    scope: str = "wholesale"
    text: str = Field(default="", max_length=2000)
    action: str = Field(default="", max_length=180)
    via: str = "text"
    reset: bool = False
    event: str = Field(default="", max_length=80, pattern="^[A-Za-z0-9-]*$")


def create_app(data_dir=None):
    store = Store(
        Path(data_dir or os.environ.get("PRICEBOT_DATA", ROOT / "runtime"))
        / "bot.sqlite3"
    )
    app = FastAPI(title="Прайсбюро", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        origin = request.headers.get("origin")
        if (
            request.method == "POST"
            and origin
            and urlsplit(origin).netloc != request.headers.get("host")
        ):
            return JSONResponse(
                {"detail": "Этот источник запроса не разрешён."}, status_code=403
            )
        result = await call_next(request)
        result.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            result.headers["Cache-Control"] = "no-store"
        return result

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/")
    def index():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/api/catalog")
    def catalog():
        return store.catalog()

    @app.post("/api/catalog")
    async def update_catalog(file: UploadFile):
        return store.import_catalog(
            await file.read(MAX_FILE + 1), file.filename or "file"
        )

    @app.post("/api/chat")
    def chat(msg: ChatInput):
        key = f"web:{msg.session}:{msg.scope}"
        return store.chat(
            key,
            msg.scope,
            text=msg.text,
            action=msg.action,
            via=msg.via if msg.via in ("voice", "transcript") else "text",
            event=key + ":" + msg.event if msg.event else "",
            reset=msg.reset,
        )

    @app.post("/api/transcribe")
    async def asr(file: UploadFile):
        return {"text": voice.transcribe(await file.read(MAX_FILE + 1))}

    @app.get("/api/status")
    def status():
        return {
            "mode": "sandbox",
            "voice": voice.available(),
            "external_delivery": False,
            "voice_example": (ROOT / "examples" / "voice_request.ogg").is_file(),
        }

    @app.get("/api/tickets")
    def tickets():
        return store.tickets()

    @app.get("/api/tickets.csv")
    def export():
        return Response(
            store.export(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="tickets.csv"'},
        )

    @app.get("/api/tickets/{ref}/positions.csv")
    def positions(ref: str):
        if not any(t["ref"] == ref for t in store.tickets()):
            raise HTTPException(404)
        return Response(
            store.export(ref),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="order.csv"'},
        )

    @app.get("/examples/{filename}")
    def example(filename: str):
        if (
            filename
            not in (
                "price.xlsx",
                "price.pdf",
                "price_updated.xlsx",
                "voice_request.ogg",
            )
            or not (ROOT / "examples" / filename).is_file()
        ):
            raise HTTPException(404)
        return FileResponse(ROOT / "examples" / filename, filename=filename)

    app.mount("/assets", StaticFiles(directory=ROOT / "static"), name="assets")
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Демонстрационная витрина Прайсбюро")
    parser.add_argument("--port", type=int, default=8712)
    parser.add_argument("--data-dir")
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(
        create_app(args.data_dir),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
        log_level="warning",
    )
