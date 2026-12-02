"""Formato único de erro e catálogo de códigos do contrato (seção 7).

Todo erro sai como {"error": {"code", "message"}}, com "fields" nos 422 de
validação. As mensagens são as mesmas da simulação do front
(`frontend/mock-api/http.ts`), porque o front as mostra direto para o usuário.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

ERROR_MESSAGES: dict[str, str] = {
    "unauthenticated": "Faça login para continuar.",
    "invalid_credentials": "Usuário ou senha inválidos.",
    "forbidden_origin": "Origem da requisição não permitida.",
    "document_not_found": "Documento não encontrado.",
    "summary_not_found": "Resumo não encontrado.",
    "avatar_not_found": "Foto de perfil não encontrada.",
    "username_taken": "Este nome de usuário já está em uso.",
    "email_taken": "Este email já está cadastrado.",
    "quota_exceeded": (
        "Seu espaço de 500 MB está cheio. Exclua documentos para enviar outros."
    ),
    "document_in_use": (
        "Este documento está sendo resumido. "
        "Tente de novo quando o resumo terminar."
    ),
    "summary_in_progress": "Aguarde o resumo terminar para excluí-lo.",
    "file_too_large": "O arquivo passa do tamanho máximo de 50 MB.",
    "avatar_too_large": "O arquivo passa do tamanho máximo de 2 MB.",
    "unsupported_file": "Envie um arquivo PDF.",
    "unsupported_image": "Envie uma imagem PNG, JPEG ou WebP.",
    "wrong_password": "Senha atual incorreta.",
    "pdf_invalid": "Não foi possível ler este PDF.",
    "pdf_encrypted": "PDFs protegidos por senha não são aceitos.",
    "too_many_attempts": "Muitas tentativas. Tente de novo em alguns minutos.",
    "too_many_jobs": "Você já tem 3 resumos em andamento. Aguarde um terminar.",
    "daily_limit_reached": "Você atingiu o limite de 50 resumos por dia.",
    "internal_error": "Erro interno do servidor.",
}

# Códigos gravados no resumo que falhou (campo "error" da seção 7.5).
SUMMARY_ERROR_MESSAGES: dict[str, str] = {
    "llm_timeout": "O modelo demorou demais para responder. Tente gerar de novo.",
    "llm_unavailable": "O modelo está indisponível no momento. Tente gerar de novo.",
    "interrupted": "A geração foi interrompida. Tente gerar de novo.",
    "internal_error": "Erro interno ao gerar o resumo.",
}


class ApiError(Exception):
    """Erro já no formato do contrato, levantado de qualquer rota."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        fields: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields
        self.headers = headers or {}


def api_error(
    status: int, code: str, headers: dict[str, str] | None = None
) -> ApiError:
    """Erro do catálogo. `avatar_too_large` tem texto próprio, mas sai como
    `file_too_large`: o front trata os dois limites pelo mesmo código."""
    response_code = "file_too_large" if code == "avatar_too_large" else code
    return ApiError(status, response_code, ERROR_MESSAGES[code], headers=headers)


def validation_error(fields: dict[str, str]) -> ApiError:
    first = next(iter(fields.values()), "dados inválidos.")
    return ApiError(422, "invalid_request", f"Requisição inválida: {first}", fields)


def invalid_request(detail: str) -> ApiError:
    return ApiError(422, "invalid_request", f"Requisição inválida: {detail}")


def error_response(error: ApiError) -> JSONResponse:
    body: dict[str, dict[str, object]] = {
        "error": {"code": error.code, "message": error.message}
    }
    if error.fields:
        body["error"]["fields"] = error.fields
    return JSONResponse(status_code=error.status, content=body, headers=error.headers)


async def handle_api_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return error_response(exc)


async def handle_http_error(request: Request, exc: Exception) -> JSONResponse:
    """404 de rota inexistente e 405 de método, no formato do contrato."""
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code == 405:
        return error_response(
            ApiError(
                405,
                "invalid_request",
                "Requisição inválida: método não permitido.",
            )
        )
    if exc.status_code == 404:
        return error_response(ApiError(404, "not_found", "Rota não encontrada."))
    return error_response(
        ApiError(exc.status_code, "internal_error", str(exc.detail))
    )


async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    first = exc.errors()[0]
    if first["type"] == "json_invalid":
        return error_response(invalid_request("corpo JSON malformado."))
    loc = list(first.get("loc", ()))
    if loc and loc[0] == "query":
        campo = ".".join(str(part) for part in loc[1:])
        return error_response(invalid_request(f"{campo} inválido."))
    return error_response(invalid_request("o corpo da requisição é inválido."))


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    route = getattr(request.scope.get("route"), "path", "?")
    logger.error(
        "internal_error method=%s route=%s", request.method, route, exc_info=exc
    )
    return error_response(ApiError(500, "internal_error", ERROR_MESSAGES["internal_error"]))


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
