"""Criação, listagem, detalhe e exclusão de resumos (seções 7.5 e 7.10).

O resumo não chama LLM nenhum: ele nasce `pending`, vira `processing` e
termina em `done` com um texto fixo. Quem faz isso de verdade é a #68.
"""

import logging

from fastapi import APIRouter, Depends, Query, Response

from stub.deps import current_user, get_state, paging
from stub.errors import ApiError, api_error, invalid_request
from stub.schemas import ErrorOut, SummaryCreateIn, SummaryEnvelope, SummaryPage
from stub.state import (
    DAILY_LIMIT,
    DAY_S,
    MAX_ACTIVE_PER_USER,
    MULTI_MAX_DOCS,
    SUMMARY_DOC_MAX_TOKENS,
    StoredSource,
    StoredUser,
    StubState,
    estimate_tokens,
)
from stub.validation import is_uuid

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/summaries", tags=["resumos"])


@router.post(
    "",
    status_code=202,
    response_model=SummaryEnvelope,
    summary="Pedir um resumo (responde 202 em pending)",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        404: {"model": ErrorOut, "description": "document_not_found"},
        422: {
            "model": ErrorOut,
            "description": (
                "invalid_request, document_without_text ou "
                "document_too_large_for_summary"
            ),
        },
        429: {
            "model": ErrorOut,
            "description": "too_many_jobs ou daily_limit_reached",
        },
    },
)
async def create_summary(
    body: SummaryCreateIn,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    ids = body.document_ids
    if not 1 <= len(ids) <= MULTI_MAX_DOCS:
        raise invalid_request(
            f"envie de 1 a {MULTI_MAX_DOCS} documentos em document_ids."
        )
    if any(not is_uuid(i) for i in ids) or len(set(ids)) != len(ids):
        raise invalid_request("document_ids precisa ter IDs válidos e sem repetição.")

    escolhidos = [state.owned_document(user, i) for i in ids]
    sem_texto = next((d for d in escolhidos if not d.has_text), None)
    if sem_texto is not None:
        raise ApiError(
            422,
            "document_without_text",
            f'O documento "{sem_texto.name}" não tem texto extraível para resumir.',
        )
    grande = next(
        (d for d in escolhidos if estimate_tokens(d.text_chars) > SUMMARY_DOC_MAX_TOKENS),
        None,
    )
    if grande is not None:
        raise ApiError(
            422,
            "document_too_large_for_summary",
            f'O documento "{grande.name}" é grande demais para resumir.',
        )

    # Resumos filhos de um resumo múltiplo não contam no limite.
    em_andamento = [
        s
        for s in state.summaries.values()
        if s.user_id == user.id and not s.is_child and state.is_active(s)
    ]
    if len(em_andamento) >= MAX_ACTIVE_PER_USER:
        raise api_error(429, "too_many_jobs")

    agora = state.now()
    recentes = [
        t for t in state.summary_requests.get(user.id, []) if agora - t < DAY_S
    ]
    if len(recentes) >= DAILY_LIMIT:
        raise api_error(429, "daily_limit_reached")
    state.summary_requests[user.id] = [*recentes, agora]

    fontes = [StoredSource(d.id, d.name) for d in escolhidos]
    kind = "single" if len(fontes) == 1 else "multi"
    summary = state.create_summary_record(user.id, kind, fontes, False)
    state.start_summary(summary)
    logger.info("summary_created user=%s kind=%s", user.username, kind)
    return {"summary": state.summary_json(summary, True)}


@router.get(
    "",
    response_model=SummaryPage,
    summary="Listar resumos",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        422: {"model": ErrorOut, "description": "invalid_request"},
    },
)
async def list_summaries(
    document_id: str | None = Query(None, description="Só os que usam o documento."),
    limite_offset: tuple[int, int] = Depends(paging),
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    limit, offset = limite_offset
    if document_id is not None and not is_uuid(document_id):
        raise invalid_request("document_id inválido.")
    encontrados = [
        summary
        for summary in state.user_summaries(user.id)
        if document_id is None
        or any(source.document_id == document_id for source in summary.sources)
    ]
    pagina = encontrados[offset : offset + limit]
    return {
        "items": [state.summary_json(s, False) for s in pagina],
        "total": len(encontrados),
    }


@router.get(
    "/{summary_id}",
    response_model=SummaryEnvelope,
    summary="Resumo com o conteúdo, quando pronto",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        404: {"model": ErrorOut, "description": "summary_not_found"},
    },
)
async def get_summary(
    summary_id: str,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> dict:
    return {"summary": state.summary_json(state.owned_summary(user, summary_id), True)}


@router.delete(
    "/{summary_id}",
    status_code=204,
    summary="Excluir o resumo",
    responses={
        401: {"model": ErrorOut, "description": "unauthenticated"},
        404: {"model": ErrorOut, "description": "summary_not_found"},
        409: {"model": ErrorOut, "description": "summary_in_progress"},
    },
)
async def delete_summary(
    summary_id: str,
    user: StoredUser = Depends(current_user),
    state: StubState = Depends(get_state),
) -> Response:
    summary = state.owned_summary(user, summary_id)
    if state.is_active(summary):
        raise api_error(409, "summary_in_progress")
    del state.summaries[summary.id]
    return Response(status_code=204)
