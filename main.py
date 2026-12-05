"""Точка входа для Bothost: FastAPI (Mini App + API), PostgreSQL и MAX-бот."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import db
from bot import run_bot_polling

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.init_db()
    bot_task = asyncio.create_task(run_bot_polling())
    try:
        yield
    finally:
        bot_task.cancel()
        try:
            await bot_task
        except asyncio.CancelledError:
            pass
        await db.close_db()


app = FastAPI(title="Лесная заводь — MAX Mini App", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "db": "connected" if db.is_connected() else "fallback",
    }


@app.get("/api/catalog")
async def get_catalog():
    items = await db.list_places()
    return {
        "bot_username": os.getenv("BOT_USERNAME", "your_bot_username").lstrip("@"),
        "db_connected": db.is_connected(),
        "items": items,
    }


if __name__ == "__main__":
    port = int(os.getenv("PORT", "3000"))
    logger.info("Старт сервера на 0.0.0.0:%s", port)
    uvicorn.run(app, host="0.0.0.0", port=port)
