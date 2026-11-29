"""Aplicação FastAPI do stub do projeto final (issue #57).

Sobe com 1 worker, porque todo o estado fica na memória do processo:

    uvicorn stub.main:app --port 8000

O front aponta para cá com `npm run dev` (o proxy do Vite manda `/api` para a
porta 8000). Swagger em http://localhost:8000/api/docs.
"""

import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from stub.errors import api_error, error_response, register_error_handlers
from stub.routes import auth, documents, summaries, users
from stub.schemas import HealthOut
from stub.state import MODEL, StubState

logger = logging.getLogger(__name__)

# Origens aceitas nos métodos que mudam dados, além da própria origem da
# requisição. O Vite serve o front na 5040 e repassa /api para a 8000.
ORIGENS_PADRAO = "http://localhost:5040,http://127.0.0.1:5040"
METODOS_PROTEGIDOS = ("POST", "PUT", "PATCH", "DELETE")

FASTAPI_ERROR_SCHEMAS = ("HTTPValidationError", "ValidationError")


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )


def use_contract_errors(app: FastAPI) -> None:
    """Tira do OpenAPI o 422 automático do FastAPI, no formato {"detail": ...}.

    Aqui todo erro sai como {"error": {"code", "message"}}; o 422 do contrato é
    declarado rota a rota.
    """
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = generate()
        for path in schema["paths"].values():
            for operation in path.values():
                responses = operation.get("responses", {})
                if "HTTPValidationError" in json.dumps(responses.get("422", {})):
                    del responses["422"]
        for name in FASTAPI_ERROR_SCHEMAS:
            schema["components"]["schemas"].pop(name, None)
        return schema

    app.openapi = openapi


def request_origin(request: Request) -> str | None:
    origin = request.headers.get("Origin")
    if origin:
        return origin
    referer = request.headers.get("Referer")
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


def create_app(
    *,
    seed: bool = True,
    processing_delay_s: float | None = None,
    completion_delay_s: float | None = None,
    allowed_origins: set[str] | None = None,
) -> FastAPI:
    atraso_processando = (
        processing_delay_s
        if processing_delay_s is not None
        else float(os.environ.get("STUB_PROCESSING_DELAY_S", "1.2"))
    )
    atraso_pronto = (
        completion_delay_s
        if completion_delay_s is not None
        else float(os.environ.get("STUB_COMPLETION_DELAY_S", "5"))
    )
    origens = allowed_origins or {
        origem.strip()
        for origem in os.environ.get("STUB_ALLOWED_ORIGINS", ORIGENS_PADRAO).split(",")
        if origem.strip()
    }

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        state = StubState(
            processing_delay_s=atraso_processando, completion_delay_s=atraso_pronto
        )
        if seed:
            state.seed()
        app.state.stub = state
        logger.warning(
            "stub_em_memoria: respostas simuladas, nada é gravado em disco "
            "(issue #57)"
        )
        try:
            yield
        finally:
            await state.cancel_tasks()

    app = FastAPI(
        title="Resumo de Documentos (TCA, Equipe B) — stub",
        description=(
            "Stub da API do projeto final, com estado em memória. "
            "Substituído rota a rota pelas issues #59, #67 e #68."
        ),
        version="0.1.0-stub",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def check_origin(request: Request, call_next):
        """403 `forbidden_origin` nos métodos que mudam dados, como na
        seção 6.3: o cookie é SameSite=Lax, e a origem é a segunda barreira."""
        if request.method in METODOS_PROTEGIDOS:
            propria = f"{request.url.scheme}://{request.url.netloc}"
            if request_origin(request) not in origens | {propria}:
                return error_response(api_error(403, "forbidden_origin"))
        return await call_next(request)

    @app.get(
        "/api/health",
        response_model=HealthOut,
        tags=["saúde"],
        summary="Estado da API",
    )
    async def health() -> JSONResponse:
        # "database" é fixo: o stub não tem banco. O SELECT 1 entra na #58.
        return JSONResponse({"status": "ok", "database": "ok", "model": MODEL})

    register_error_handlers(app)
    use_contract_errors(app)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(documents.router)
    app.include_router(summaries.router)
    return app


app = create_app()
