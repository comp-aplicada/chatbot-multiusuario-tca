"""Formato único de erro e catálogo de códigos (spec, seções 7.8 a 7.10).

Todo erro sai como {"error": {"code", "message"}}. Nos 422 de validação de
campo, `error.fields` traz {campo: mensagem} com todos os campos inválidos, e a
`message` descreve o primeiro. O front mostra as mensagens direto ao usuário,
então os textos são os das tabelas da spec.

As rotas levantam `ApiError("codigo")`; o status e a mensagem vêm do catálogo.
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

# code -> (status HTTP, message), na ordem da tabela 7.9.
ERRORS: dict[str, tuple[int, str]] = {
    "unauthenticated": (401, "Faça login para continuar."),
    "invalid_credentials": (401, "Usuário ou senha inválidos."),
    "forbidden_origin": (403, "Origem da requisição não permitida."),
    "document_not_found": (404, "Documento não encontrado."),
    "summary_not_found": (404, "Resumo não encontrado."),
    "avatar_not_found": (404, "Foto de perfil não encontrada."),
    "username_taken": (409, "Este nome de usuário já está em uso."),
    "email_taken": (409, "Este email já está cadastrado."),
    "quota_exceeded": (
        409,
        "Seu espaço de 500 MB está cheio. Exclua documentos para enviar outros.",
    ),
    "document_in_use": (
        409,
        "Este documento está sendo resumido. Tente de novo quando o resumo terminar.",
    ),
    "summary_in_progress": (409, "Aguarde o resumo terminar para excluí-lo."),
    "file_too_large": (413, "O arquivo passa do tamanho máximo de 50 MB."),
    "unsupported_file": (415, "Envie um arquivo PDF."),
    "unsupported_image": (415, "Envie uma imagem PNG, JPEG ou WebP."),
    "invalid_request": (422, "Requisição inválida."),
    "wrong_password": (422, "Senha atual incorreta."),
    "pdf_invalid": (422, "Não foi possível ler este PDF."),
    "pdf_encrypted": (422, "PDFs protegidos por senha não são aceitos."),
    "document_without_text": (
        422,
        "O documento não tem texto extraível para resumir.",
    ),
    "document_too_large_for_summary": (
        422,
        "O documento é grande demais para resumir.",
    ),
    "too_many_attempts": (429, "Muitas tentativas. Tente de novo em alguns minutos."),
    "too_many_jobs": (429, "Você já tem 3 resumos em andamento. Aguarde um terminar."),
    "daily_limit_reached": (429, "Você atingiu o limite de 50 resumos por dia."),
    "service_budget_reached": (
        429,
        "O limite diário de uso do modelo foi atingido. Tente de novo amanhã.",
    ),
    "internal_error": (500, "Erro interno do servidor."),
    "service_unavailable": (503, "Serviço indisponível. Tente novamente."),
    "server_busy": (503, "Muitos envios ao mesmo tempo. Tente de novo em instantes."),
}

# A foto tem limite próprio (2 MB) mas sai com o mesmo código do PDF (7.9).
AVATAR_TOO_LARGE_MESSAGE = "O arquivo passa do tamanho máximo de 2 MB."

# Códigos gravados num resumo `failed` (seção 7.10).
SUMMARY_ERRORS: dict[str, str] = {
    "llm_timeout": "O modelo demorou demais para responder. Tente gerar de novo.",
    "llm_unavailable": "O modelo está indisponível no momento. Tente gerar de novo.",
    "interrupted": "A geração foi interrompida. Tente gerar de novo.",
    "internal_error": "Erro interno ao gerar o resumo.",
}


class ApiError(Exception):
    """Erro de uma rota, já com o código do contrato.

    `message` substitui a do catálogo quando ela leva dados (o nome do
    documento, por exemplo); `fields` e `headers` vão na resposta.
    """

    def __init__(
        self,
        code: str,
        *,
        message: str | None = None,
        fields: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        status, default_message = ERRORS[code]
        self.status = status
        self.code = code
        self.message = message or default_message
        self.fields = fields
        self.headers = headers
        super().__init__(f"{code}: {self.message}")


def avatar_too_large() -> ApiError:
    return ApiError("file_too_large", message=AVATAR_TOO_LARGE_MESSAGE)


def document_without_text(name: str) -> ApiError:
    return ApiError(
        "document_without_text",
        message=f'O documento "{name}" não tem texto extraível para resumir.',
    )


def document_too_large_for_summary(name: str) -> ApiError:
    return ApiError(
        "document_too_large_for_summary",
        message=f'O documento "{name}" é grande demais para resumir.',
    )


def invalid_request(detail: str) -> ApiError:
    """422 sem campo específico, ex.: `limit` fora da faixa."""
    return ApiError("invalid_request", message=f"Requisição inválida: {detail}")


def validation_error(fields: dict[str, str]) -> ApiError:
    """422 com um erro por campo; a `message` descreve o primeiro."""
    first_field, first_message = next(iter(fields.items()))
    return ApiError(
        "invalid_request",
        message=f"Requisição inválida: {first_field}: {first_message}",
        fields=fields,
    )


class LLMTimeout(Exception):
    """Uma tentativa passou de LLM_TIMEOUT_S (vira `llm_timeout` no resumo)."""

    code = "llm_timeout"


class LLMUnavailable(Exception):
    """O provedor falhou, recusou a chamada ou devolveu resposta vazia
    (vira `llm_unavailable` no resumo)."""

    code = "llm_unavailable"


def error_response(error: ApiError) -> JSONResponse:
    body: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.fields:
        body["fields"] = error.fields
    return JSONResponse(
        status_code=error.status, content={"error": body}, headers=error.headers
    )


# Validação automática do FastAPI (corpo, formulário e query)


def _field_name(loc: tuple[Any, ...]) -> str:
    parts = list(loc)
    if parts and parts[0] in ("body", "query", "path", "header", "cookie"):
        parts = parts[1:]
    return ".".join(str(part) for part in parts)


def field_message(error: dict[str, Any]) -> str:
    """Mensagem curta para mostrar embaixo do campo."""
    kind = error["type"]
    ctx = error.get("ctx") or {}
    if kind == "missing":
        return "Campo obrigatório."
    if kind == "string_type":
        return "Informe um texto."
    if kind == "string_too_short":
        return f"Use pelo menos {ctx['min_length']} caracteres."
    if kind == "string_too_long":
        return f"Use no máximo {ctx['max_length']} caracteres."
    if kind in ("int_parsing", "int_type"):
        return "Informe um número inteiro."
    if kind in ("uuid_parsing", "uuid_type"):
        return "Informe um ID válido."
    if kind == "list_type":
        return "Informe uma lista."
    if kind in ("too_short", "too_long"):
        return "Quantidade de itens fora do permitido."
    if kind == "literal_error":
        return f"Use {ctx['expected'].replace(' or ', ' ou ')}."
    if kind == "greater_than_equal":
        return f"Use um valor maior ou igual a {ctx['ge']}."
    if kind == "less_than_equal":
        return f"Use um valor menor ou igual a {ctx['le']}."
    return "Valor inválido."


async def handle_api_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return error_response(exc)


async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = exc.errors()
    if any(error["type"] == "json_invalid" for error in errors):
        return error_response(invalid_request("o corpo não é um JSON válido."))
    fields: dict[str, str] = {}
    for error in errors:
        name = _field_name(error.get("loc", ())) or "corpo"
        fields.setdefault(name, field_message(error))
    return error_response(validation_error(fields))


async def handle_http_error(request: Request, exc: Exception) -> JSONResponse:
    """404 de rota inexistente e 405 de método, no formato do contrato."""
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code == 404:
        body = {"code": "not_found", "message": "Rota não encontrada."}
    elif exc.status_code == 405:
        body = {
            "code": "invalid_request",
            "message": "Requisição inválida: método não permitido.",
        }
    else:
        body = {"code": "internal_error", "message": ERRORS["internal_error"][1]}
    return JSONResponse(status_code=exc.status_code, content={"error": body})


_DATABASE_MODULES = ("asyncpg", "sqlalchemy")


def _raised_inside_database_driver(exc: BaseException) -> bool:
    tb = exc.__traceback__
    while tb is not None:
        module = tb.tb_frame.f_globals.get("__name__", "")
        if module.split(".", 1)[0] in _DATABASE_MODULES:
            return True
        tb = tb.tb_next
    return False


def is_database_unavailable(exc: BaseException) -> bool:
    """Erro de conexão com o Postgres (banco fora do ar, porta fechada).

    Ao abrir a conexão, o asyncpg levanta o `OSError` do socket sem embrulho
    do SQLAlchemy (`ConnectionRefusedError`, ou `OSError` quando o `localhost`
    resolve para IPv4 e IPv6). Por isso o `OSError` só conta se saiu de dentro
    do driver: um erro de disco no upload continua sendo 500.
    """
    if isinstance(exc, (OperationalError, InterfaceError)):
        return True
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    return isinstance(exc, OSError) and _raised_inside_database_driver(exc)


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    # Loga o modelo da rota, nunca o caminho real: IDs não vão inteiros para o log.
    route = getattr(request.scope.get("route"), "path", "?")
    if is_database_unavailable(exc):
        logger.error(
            "database_unavailable method=%s route=%s error=%s",
            request.method,
            route,
            type(exc).__name__,
        )
        return error_response(ApiError("service_unavailable"))
    logger.error(
        "internal_error method=%s route=%s", request.method, route, exc_info=exc
    )
    return error_response(ApiError("internal_error"))


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    # O handler de `Exception` roda no ServerErrorMiddleware do Starlette, que
    # responde e depois devolve a exceção ao Uvicorn: cada requisição com o
    # banco fora do ar imprimiria um traceback inteiro. Registrado também para
    # as classes de erro do banco, ele roda antes, no ExceptionMiddleware, que
    # não devolve a exceção; o log fica só com a linha `database_unavailable`.
    for exc_class in (OSError, OperationalError, InterfaceError, DBAPIError):
        app.add_exception_handler(exc_class, handle_unexpected_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
