"""Formato de erro e catálogo de códigos (spec, seções 7.8 a 7.10)."""

import json
import logging

import httpx
import pytest
from fastapi import FastAPI, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.errors import (
    ERRORS,
    SUMMARY_ERRORS,
    ApiError,
    avatar_too_large,
    document_too_large_for_summary,
    document_without_text,
    invalid_request,
    register_error_handlers,
    validation_error,
)
from app.main import create_app
from app.openapi import use_contract_errors

from .conftest import http_client, make_settings

# Tabela 7.9 da spec, copiada à mão: o catálogo precisa bater com ela.
SPEC_7_9 = {
    "unauthenticated": (401, "Faça login para continuar."),
    "invalid_credentials": (401, "Usuário ou senha inválidos."),
    "forbidden_origin": (403, "Origem da requisição não permitida."),
    "document_not_found": (404, "Documento não encontrado."),
    "summary_not_found": (404, "Resumo não encontrado."),
    "avatar_not_found": (404, "Foto de perfil não encontrada."),
    "username_taken": (409, "Este nome de usuário já está em uso."),
    "email_taken": (409, "Este email já está cadastrado."),
    "quota_exceeded": (409, "Seu espaço de 500 MB está cheio. Exclua documentos para enviar outros."),
    "document_in_use": (409, "Este documento está sendo resumido. Tente de novo quando o resumo terminar."),
    "summary_in_progress": (409, "Aguarde o resumo terminar para excluí-lo."),
    "file_too_large": (413, "O arquivo passa do tamanho máximo de 50 MB."),
    "unsupported_file": (415, "Envie um arquivo PDF."),
    "unsupported_image": (415, "Envie uma imagem PNG, JPEG ou WebP."),
    "invalid_request": (422, "Requisição inválida."),
    "wrong_password": (422, "Senha atual incorreta."),
    "pdf_invalid": (422, "Não foi possível ler este PDF."),
    "pdf_encrypted": (422, "PDFs protegidos por senha não são aceitos."),
    "document_without_text": (422, "O documento não tem texto extraível para resumir."),
    "document_too_large_for_summary": (422, "O documento é grande demais para resumir."),
    "too_many_attempts": (429, "Muitas tentativas. Tente de novo em alguns minutos."),
    "too_many_jobs": (429, "Você já tem 3 resumos em andamento. Aguarde um terminar."),
    "daily_limit_reached": (429, "Você atingiu o limite de 50 resumos por dia."),
    "service_budget_reached": (429, "O limite diário de uso do modelo foi atingido. Tente de novo amanhã."),
    "internal_error": (500, "Erro interno do servidor."),
    "service_unavailable": (503, "Serviço indisponível. Tente novamente."),
    "server_busy": (503, "Muitos envios ao mesmo tempo. Tente de novo em instantes."),
}

SPEC_7_10 = {
    "llm_timeout": "O modelo demorou demais para responder. Tente gerar de novo.",
    "llm_unavailable": "O modelo está indisponível no momento. Tente gerar de novo.",
    "interrupted": "A geração foi interrompida. Tente gerar de novo.",
    "internal_error": "Erro interno ao gerar o resumo.",
}


def test_catalogo_e_o_da_tabela_7_9():
    assert ERRORS == SPEC_7_9


def test_codigos_de_resumo_sao_os_da_tabela_7_10():
    assert SUMMARY_ERRORS == SPEC_7_10


def test_codigo_desconhecido_nao_existe():
    with pytest.raises(KeyError):
        ApiError("codigo_inventado")


def test_mensagens_com_o_nome_do_documento():
    sem_texto = document_without_text("ata.pdf")
    grande = document_too_large_for_summary("eca.pdf")

    assert (sem_texto.status, sem_texto.code) == (422, "document_without_text")
    assert sem_texto.message == 'O documento "ata.pdf" não tem texto extraível para resumir.'
    assert (grande.status, grande.code) == (422, "document_too_large_for_summary")
    assert grande.message == 'O documento "eca.pdf" é grande demais para resumir.'


def test_foto_grande_sai_como_file_too_large_com_o_limite_de_2_mb():
    error = avatar_too_large()

    assert (error.status, error.code) == (413, "file_too_large")
    assert error.message == "O arquivo passa do tamanho máximo de 2 MB."


def test_validation_error_descreve_o_primeiro_campo_e_lista_todos():
    error = validation_error({"username": "Campo obrigatório.", "email": "Informe um email válido."})

    assert (error.status, error.code) == (422, "invalid_request")
    assert error.message == "Requisição inválida: username: Campo obrigatório."
    assert error.fields == {"username": "Campo obrigatório.", "email": "Informe um email válido."}


def test_invalid_request_sem_campo():
    error = invalid_request("limit deve estar entre 1 e 100.")

    assert error.message == "Requisição inválida: limit deve estar entre 1 e 100."
    assert error.fields is None


# Handlers, numa aplicação de teste


class Cadastro(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    email: str
    bio: str | None = Field(default=None, max_length=500)


def _app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    use_contract_errors(app)

    @app.get("/api-error")
    async def api_error():
        raise ApiError("too_many_attempts", headers={"Retry-After": "42"})

    @app.post("/cadastro")
    async def cadastro(body: Cadastro):
        return body

    @app.get("/lista")
    async def lista(limit: int = Query(50)):
        return {"limit": limit}

    @app.get("/quebra")
    async def quebra():
        raise RuntimeError("detalhe interno que não pode vazar")

    @app.get("/disco")
    async def disco():
        raise OSError(28, "No space left on device")

    @app.get("/banco")
    async def banco():
        engine = create_async_engine(
            "postgresql+asyncpg://app:app@127.0.0.1:1/app", poolclass=NullPool
        )
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return app


@pytest.fixture
async def api():
    async with http_client(_app()) as client:
        yield client


async def test_api_error_sai_no_formato_do_contrato_com_headers(api):
    response = await api.get("/api-error")

    assert response.status_code == 429
    assert response.json() == {
        "error": {
            "code": "too_many_attempts",
            "message": "Muitas tentativas. Tente de novo em alguns minutos.",
        }
    }
    assert response.headers["retry-after"] == "42"


async def test_422_traz_fields_com_todos_os_campos_invalidos(api):
    response = await api.post("/cadastro", json={"username": "ab", "bio": "x" * 501})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["fields"] == {
        "username": "Use pelo menos 3 caracteres.",
        "email": "Campo obrigatório.",
        "bio": "Use no máximo 500 caracteres.",
    }
    assert error["message"] == "Requisição inválida: username: Use pelo menos 3 caracteres."


async def test_json_malformado_responde_422_sem_fields(api):
    response = await api.post(
        "/cadastro", content=b"{nao e json", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "invalid_request",
            "message": "Requisição inválida: o corpo não é um JSON válido.",
        }
    }


async def test_parametro_de_query_invalido_responde_422(api):
    response = await api.get("/lista", params={"limit": "muitos"})

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {"limit": "Informe um número inteiro."}


async def test_rota_inexistente_responde_404_no_formato_do_contrato(api):
    response = await api.get("/nao-existe")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Rota não encontrada."}}


async def test_metodo_nao_permitido_responde_405(api):
    response = await api.delete("/lista")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "invalid_request"


async def test_erro_inesperado_responde_500_sem_vazar_detalhe(api, caplog):
    with caplog.at_level(logging.ERROR):
        response = await api.get("/quebra")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Erro interno do servidor."}
    }
    assert "detalhe interno" not in response.text
    assert "internal_error method=GET route=/quebra" in caplog.text


async def test_banco_fora_do_ar_responde_503(api):
    response = await api.get("/banco")

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "service_unavailable",
            "message": "Serviço indisponível. Tente novamente.",
        }
    }


async def test_oserror_fora_do_banco_continua_500(api):
    """Um disco cheio no upload não é "banco fora do ar"."""
    response = await api.get("/disco")

    assert response.status_code == 500


def test_swagger_nao_mostra_o_422_do_fastapi():
    schema = create_app(make_settings()).openapi()

    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert set(schema["paths"]) == {
        "/api/health",
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/users/me",
        "/api/users/me/password",
        "/api/users/me/avatar",
        "/api/documents",
        "/api/documents/{document_id}",
        "/api/documents/{document_id}/file",
        "/api/summaries",
        "/api/summaries/{summary_id}",
        "/api/dashboard",
    }

    # Nenhuma rota ficou com o 422 no formato do FastAPI.
    assert "HTTPValidationError" not in json.dumps(schema["paths"])

@pytest.mark.parametrize(("path", "status"), [("/banco", 503), ("/disco", 500)])
async def test_erro_de_banco_ou_disco_nao_chega_ao_servidor(path, status):
    """Sem isso, cada requisição com o banco fora do ar faria o Uvicorn
    imprimir um traceback inteiro, além da nossa linha de log."""
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=True)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
        response = await api.get(path)  # levantaria se a exceção subisse

    assert response.status_code == status
