"""Aplicação FastAPI do resumo de documentos (spec do projeto final, seção 6).

Sobe com 1 worker (seção 3.1): as tarefas de resumo rodam dentro do processo.
Antes de subir, o esquema do banco precisa estar na versão atual:

    alembic upgrade head
    uvicorn app.main:app --port 8000
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings, get_settings
from app.db.models import utcnow
from app.db.session import create_engine, create_session_factory
from app.documents.extraction import ExtractLimits, PdfExtractor
from app.documents.routes import router as documents_router
from app.documents.storage import DocumentStorage
from app.errors import is_database_unavailable, register_error_handlers
from app.llm.client import LLMClient
from app.openapi import use_contract_errors
from app.schemas import HealthOut
from app.security import make_origin_middleware
from app.summaries.pipeline import PipelineConfig, SummaryPipeline
from app.summaries.routes import router as summaries_router
from app.summaries.runner import SummaryRunner
from app.users.routes import router as users_router

logger = logging.getLogger(__name__)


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
) -> FastAPI:
    """Monta a aplicação.

    `engine` e `clock` existem para os testes: um banco de teste e um relógio
    controlado. Sem eles, o lifespan cria a engine a partir da DATABASE_URL.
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
        storage = DocumentStorage(settings.upload_dir)
        removed = storage.prepare()
        if removed:
            logger.info("upload_tmp_cleaned files=%d", removed)
        app.state.document_storage = storage
        app.state.pdf_extractor = PdfExtractor(extract_limits(settings))
        runner = SummaryRunner(
            app.state.db_sessions,
            SummaryPipeline(LLMClient(settings), pipeline_config(settings)),
            job_timeout_s=settings.summary_job_timeout_s,
            clock=clock,
        )
        app.state.summary_runner = runner
        # Antes de aceitar requisições: nada que estava rodando sobreviveu.
        await _with_database(runner.recover_interrupted, "startup")
        try:
            yield
        finally:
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
    app.include_router(users_router)
    app.include_router(documents_router)
    app.include_router(summaries_router)
    return app


app = create_app()
