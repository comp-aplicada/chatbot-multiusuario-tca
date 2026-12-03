"""Aplicação FastAPI do resumo de documentos (spec do projeto final, seção 6).

Sobe com 1 worker (seção 3.1): as tarefas de resumo rodam dentro do processo.
Antes de subir, o esquema do banco precisa estar na versão atual:

    alembic upgrade head
    uvicorn app.main:app --port 8000
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.auth.routes import router as auth_router
from app.config import Settings, get_settings
from app.dashboard.routes import router as dashboard_router
from app.db.models import AuthSession, utcnow
from app.db.session import create_engine, create_session_factory
from app.documents.extraction import ExtractLimits, PdfExtractor
from app.documents.routes import router as documents_router
from app.documents.storage import DocumentStorage
from app.errors import is_database_unavailable, register_error_handlers
from app.llm.client import create_llm
from app.openapi import use_contract_errors
from app.schemas import HealthOut
from app.security import LoginThrottle, make_origin_middleware
from app.summaries.pipeline import PipelineConfig, SummaryPipeline
from app.summaries.routes import router as summaries_router
from app.summaries.runner import SummaryRunner
from app.users.routes import router as users_router

logger = logging.getLogger(__name__)

CLEANUP_INTERVAL_S = 3600  # limpeza horária (6.3, item 7)


def configure_logging() -> None:
    """Logs da aplicação em INFO, no formato do chatbot (seção 6.9)."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # O httpx loga uma linha por chamada ao provedor; fica só o que é nosso.
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def _with_database(step: Callable[[], Awaitable[object]], when: str) -> None:
    """Com o banco fora do ar, a API sobe (e desce) mesmo assim: o health
    responde 503 e os resumos presos são marcados no próximo startup."""
    try:
        await step()
    except Exception as exc:
        if not is_database_unavailable(exc):
            raise
        logger.error(
            "summaries_recover_skipped when=%s error=%s", when, type(exc).__name__
        )


def pipeline_config(settings: Settings) -> PipelineConfig:
    return PipelineConfig(
        direct_max_tokens=settings.summary_direct_max_tokens,
        chunk_tokens=settings.summary_chunk_tokens,
        max_concurrency=settings.llm_max_concurrency,
    )


async def cleanup(
    db_sessions: async_sessionmaker[AsyncSession],
    throttle: LoginThrottle,
    clock: Callable[[], datetime],
) -> int:
    """Apaga as sessões de login expiradas e as chaves de bloqueio sem falhas
    na janela. Devolve quantas sessões saíram."""
    async with db_sessions() as session, session.begin():
        result = await session.execute(
            delete(AuthSession).where(AuthSession.expires_at <= clock())
        )
    pruned = throttle.prune()
    logger.info("cleanup auth_sessions=%d login_keys=%d", result.rowcount, pruned)
    return result.rowcount


async def cleanup_loop(app: FastAPI, interval_s: float) -> None:
    while True:
        await asyncio.sleep(interval_s)
        try:
            await cleanup(app.state.db_sessions, app.state.login_throttle, app.state.clock)
        except Exception:
            # Um banco fora do ar não pode matar a tarefa: tenta na próxima hora.
            logger.exception("cleanup_failed")


def extract_limits(settings: Settings) -> ExtractLimits:
    return ExtractLimits(
        timeout_s=settings.pdf_extract_timeout_s,
        memory_mb=settings.pdf_extract_memory_mb,
        max_concurrency=settings.pdf_extract_max_concurrency,
        queue_timeout_s=settings.pdf_extract_queue_timeout_s,
        text_max_chars=settings.pdf_text_max_chars,
        min_text_chars=settings.pdf_min_text_chars,
    )


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    clock: Callable[[], datetime] = utcnow,
    cleanup_interval_s: float = CLEANUP_INTERVAL_S,
) -> FastAPI:
    """Monta a aplicação.

    `engine`, `clock` e `cleanup_interval_s` existem para os testes: um banco
    de teste, um relógio controlado e a limpeza rodando mais vezes. Sem eles, o
    lifespan cria a engine a partir da DATABASE_URL.
    """
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        own_engine = engine is None
        db_engine = engine or create_engine(settings.database_url)
        # Instâncias únicas do processo, lidas pelas dependências.
        app.state.settings = settings
        app.state.clock = clock
        app.state.engine = db_engine
        app.state.db_sessions = create_session_factory(db_engine)
        app.state.login_throttle = LoginThrottle(
            max_failures=settings.login_max_failures,
            lockout=timedelta(minutes=settings.login_lockout_min),
            clock=clock,
        )
        cleanup_task = asyncio.create_task(cleanup_loop(app, cleanup_interval_s))
        storage = DocumentStorage(settings.upload_dir)
        removed = storage.prepare()
        if removed:
            logger.info("upload_tmp_cleaned files=%d", removed)
        app.state.document_storage = storage
        app.state.pdf_extractor = PdfExtractor(extract_limits(settings))
        runner = SummaryRunner(
            app.state.db_sessions,
            SummaryPipeline(create_llm(settings), pipeline_config(settings)),
            job_timeout_s=settings.summary_job_timeout_s,
            clock=clock,
        )
        app.state.summary_runner = runner
        # Antes de aceitar requisições: nada que estava rodando sobreviveu.
        await _with_database(runner.recover_interrupted, "startup")
        try:
            yield
        finally:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
            try:
                await _with_database(runner.shutdown, "shutdown")
            finally:
                if own_engine:
                    await db_engine.dispose()

    app = FastAPI(
        title="Resumo de Documentos (TCA, Equipe B)",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.get(
        "/api/health",
        response_model=HealthOut,
        tags=["saúde"],
        summary="Estado da API e do banco",
        responses={503: {"model": HealthOut, "description": "Banco fora do ar"}},
    )
    async def health(request: Request) -> JSONResponse:
        """Faz um `SELECT 1`. Com o banco fora do ar, responde 503 (seção 7.7)."""
        database = "ok"
        try:
            async with request.app.state.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except Exception as exc:
            if not is_database_unavailable(exc):
                raise
            logger.error("health_database_error error=%s", type(exc).__name__)
            database = "error"
        ok = database == "ok"
        body = HealthOut(
            status="ok" if ok else "error", database=database, model=settings.llm_model
        )
        return JSONResponse(body.model_dump(), status_code=200 if ok else 503)

    app.middleware("http")(make_origin_middleware(settings.app_origin))
    register_error_handlers(app)
    use_contract_errors(app)
    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(dashboard_router)
    app.include_router(documents_router)
    app.include_router(summaries_router)
    return app


app = create_app()
