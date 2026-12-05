"""
main.py — 앱 진입점

FastAPI 백엔드 실행:
    uvicorn main:app --reload --port 8001

React 프론트엔드 실행:
    cd frontend
    npm run dev
"""
import logging
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.database import close_pool, get_pool
from app.routers import auth, chat, upload, calculator, law, tax_schedule, users, conversations, health, consultation_cases, law_explorer
from app.services.embedding_service import close_http_client
from app.services.llm_client import close_llm_client
from app.services.search.bm25_search_service import warm_bm25_index, close_bm25_index
import config
from config import (
    CHAT_MODEL, LLM_PROVIDER, EMBEDDING_PROVIDER, EMBEDDING_MODEL,
    LLM_TASK_SETTINGS,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
# The official law API key travels in request URLs that httpx logs; no log line may carry it.
from app.core.log_redaction import install as _redact_logs  # noqa: E402
_redact_logs()


async def _warm_search_index():
    try:
        await warm_bm25_index()
    except Exception as error:
        logging.getLogger(__name__).warning('BM25 startup warmup unavailable (%s)',
                                             type(error).__name__)


async def _expire_guest_accounts(interval_sec: float = 3600):
    from app.services.auth_service import delete_expired_guests
    while True:
        try:
            await delete_expired_guests()
        except Exception as error:   # the next hour tries again
            logging.getLogger(__name__).warning('trial account cleanup unavailable (%s)', type(error).__name__)
        await asyncio.sleep(interval_sec)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup
    await get_pool()
    print("✅ PostgreSQL 커넥션 풀 생성 완료")
    print(f"🤖 LLM: {LLM_PROVIDER} / {CHAT_MODEL}")
    for task, settings in LLM_TASK_SETTINGS.items():
        print(f"🧭 {task}: {settings.provider} / {settings.model} / {settings.reasoning_effort or 'default'}")
    print(f"🔢 임베딩: {EMBEDDING_PROVIDER} / {EMBEDDING_MODEL}")
    warmup = None
    if config.SEARCH_LEXICAL_BACKEND == 'bm25':
        # Build the read-only lexical index in the background; health stays available.
        warmup = asyncio.create_task(_warm_search_index())
    cleanup = asyncio.create_task(_expire_guest_accounts()) if config.GUEST_ENABLED else None
    yield
    # shutdown
    if cleanup:
        cleanup.cancel()
        await asyncio.gather(cleanup, return_exceptions=True)
    await close_bm25_index()
    if warmup:
        await asyncio.gather(warmup, return_exceptions=True)
    await close_pool()
    await close_http_client()
    await close_llm_client()
    from app.services.graph.store import close_graph_reader
    await close_graph_reader()
    print("🔌 종료 완료")


app = FastAPI(
    title="세무 자동화 어시스턴트 API",
    version="6.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",   # Vite dev server
        "http://localhost:4173",   # Vite preview
        "http://localhost:3001",   # Docker nginx
        "http://127.0.0.1:3001",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(conversations.router)
app.include_router(upload.router)
app.include_router(health.router)
app.include_router(chat.router)
app.include_router(calculator.router)
app.include_router(law.router)
app.include_router(tax_schedule.router)
app.include_router(consultation_cases.router)
app.include_router(law_explorer.router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True)
