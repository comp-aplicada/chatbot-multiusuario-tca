"""Rotas de `/api/summaries` (spec, seções 6.6.1 e 7.5).

Toda consulta filtra por `user_id = current_user.id`: o resumo de outro
usuário responde 404, igual a um ID que não existe (6.3, autorização).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.deps import CurrentUser, now
from app.config import Settings
from app.db.models import (
    Document,
    LLMCall,
    Summary,
    SummaryRequest,
    SummarySource,
    User,
)
from app.db.session import DbSession
from app.errors import (
    ERRORS,
    ApiError,
    document_too_large_for_summary,
    document_without_text,
    invalid_request,
)
from app.llm.prompts import PROMPT_VERSION
from app.schemas import (
    ErrorOut,
    SummaryDetailOut,
    SummaryEnvelope,
    SummaryOut,
    SummaryPage,
)
from app.summaries.pipeline import estimate_tokens
from app.summaries.runner import ACTIVE_STATUSES, SummaryRunner, short

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/summaries", tags=["resumos"])

DAY = timedelta(hours=24)


def _error(*codes: str) -> dict[int | str, dict[str, object]]:
    """Respostas de erro para o Swagger, agrupadas por status."""
    by_status: dict[int, list[str]] = {}
    for code in codes:
        by_status.setdefault(ERRORS[code][0], []).append(code)
    return {
        status: {"model": ErrorOut, "description": ", ".join(names)}
        for status, names in by_status.items()
    }


class SummaryCreate(BaseModel):
    document_ids: list[str]


def parse_summary_id(summary_id: str) -> UUID:
    """ID malformado responde 404 `summary_not_found`, não 422."""
    try:
        return UUID(summary_id)
    except ValueError:
        raise ApiError("summary_not_found") from None


SummaryId = Annotated[UUID, Depends(parse_summary_id)]


def parse_document_ids(raw: list[str], max_docs: int) -> list[UUID]:
    """1 a `max_docs` UUIDs distintos, na ordem da seleção (6.6.1, passo 1)."""
    if not 1 <= len(raw) <= max_docs:
        raise invalid_request(f"envie de 1 a {max_docs} documentos em document_ids.")
    try:
        ids = [UUID(value) for value in raw]
    except ValueError:
        raise invalid_request(
            "document_ids precisa ter IDs válidos e sem repetição."
        ) from None
    if len(set(ids)) != len(ids):
        raise invalid_request("document_ids precisa ter IDs válidos e sem repetição.")
    return ids


async def get_owned_summary(
    db: AsyncSession, user: User, summary_id: UUID, *, for_update: bool = False
) -> Summary:
    query = (
        select(Summary)
        .where(Summary.id == summary_id, Summary.user_id == user.id)
        .options(selectinload(Summary.sources))
    )
    if for_update:
        query = query.with_for_update()
    summary = await db.scalar(query)
    if summary is None:
        raise ApiError("summary_not_found")
    return summary


@router.post(
    "",
    status_code=202,
    response_model=SummaryEnvelope,
    summary="Pedir um resumo",
    responses=_error(
        "unauthenticated",
        "document_not_found",
        "invalid_request",
        "document_without_text",
        "document_too_large_for_summary",
        "too_many_jobs",
        "daily_limit_reached",
        "service_budget_reached",
    ),
)
async def create_summary(
    request: Request, user: CurrentUser, db: DbSession, body: SummaryCreate
) -> SummaryEnvelope:
    """Valida na ordem da seção 6.6.1, grava o resumo `pending` com as fontes
    e a linha de `summary_requests`, faz commit e agenda a tarefa."""
    settings: Settings = request.app.state.settings
    runner: SummaryRunner = request.app.state.summary_runner
    ids = parse_document_ids(body.document_ids, settings.summary_multi_max_docs)
    if len(ids) > 1:
        # O consolidado entra na #69; até lá o pedido é recusado sem gravar nada.
        raise invalid_request("o resumo consolidado ainda não está disponível.")

    # Trava a linha do usuário: dois POSTs dele ao mesmo tempo passam um de
    # cada vez pelas contagens de ativos e do limite diário (sem isso, 10
    # pedidos em paralelo passavam todos). NO KEY UPDATE não briga com o
    # KEY SHARE que o INSERT de um documento faz na mesma linha.
    await db.execute(
        select(User.id).where(User.id == user.id).with_for_update(key_share=True)
    )

    # FOR SHARE: uma exclusão simultânea espera este commit e então vê o
    # resumo pending (409 document_in_use).
    found = {
        document.id: document
        for document in await db.scalars(
            select(Document)
            .where(Document.id.in_(ids), Document.user_id == user.id)
            .with_for_update(read=True)
        )
    }
    if len(found) != len(ids):
        raise ApiError("document_not_found")
    documents = [found[i] for i in ids]
    for document in documents:
        if not document.has_text:
            raise document_without_text(document.original_name)
    chars_per_token = runner.pipeline.config.chars_per_token
    for document in documents:
        tokens = estimate_tokens(document.text_chars, chars_per_token)
        if tokens > settings.summary_doc_max_tokens:
            raise document_too_large_for_summary(document.original_name)

    current = now(request)
    active = await db.scalar(
        select(func.count())
        .select_from(Summary)
        .where(
            Summary.user_id == user.id,
            Summary.status.in_(ACTIVE_STATUSES),
            Summary.is_child.is_(False),
        )
    )
    if active >= settings.summary_max_active_per_user:
        raise ApiError("too_many_jobs")
    requested = await db.scalar(
        select(func.count())
        .select_from(SummaryRequest)
        .where(
            SummaryRequest.user_id == user.id,
            SummaryRequest.created_at > current - DAY,
        )
    )
    if requested >= settings.summary_daily_limit:
        raise ApiError("daily_limit_reached")
    used = await db.scalar(
        select(
            func.coalesce(
                func.sum(LLMCall.prompt_tokens + LLMCall.completion_tokens), 0
            )
        ).where(LLMCall.created_at > current - DAY)
    )
    if used > settings.llm_daily_token_budget:
        raise ApiError("service_budget_reached")

    summary = Summary(
        user_id=user.id,
        kind="single",
        status="pending",
        model=settings.llm_model,
        prompt_version=PROMPT_VERSION,
        created_at=current,
    )
    db.add(summary)
    await db.flush()
    sources = [
        SummarySource(
            summary_id=summary.id,
            position=position,
            document_id=document.id,
            document_name=document.original_name,
        )
        for position, document in enumerate(documents)
    ]
    db.add_all(sources)
    db.add(SummaryRequest(user_id=user.id, created_at=current))
    await db.commit()

    runner.schedule(summary.id)
    logger.info(
        "summary_created sum=%s kind=%s docs=%d",
        short(summary.id),
        summary.kind,
        len(documents),
    )
    return SummaryEnvelope(summary=SummaryDetailOut.from_model(summary, sources))


@router.get(
    "",
    response_model=SummaryPage,
    summary="Listar os resumos",
    responses=_error("unauthenticated", "invalid_request"),
)
async def list_summaries(
    user: CurrentUser,
    db: DbSession,
    document_id: Annotated[
        str | None, Query(description="Só os resumos que usam o documento.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SummaryPage:
    """Do mais novo para o mais antigo, sem `content`."""
    filters = [Summary.user_id == user.id]
    if document_id is not None:
        try:
            doc_uuid = UUID(document_id)
        except ValueError:
            raise invalid_request("document_id inválido.") from None
        filters.append(
            Summary.id.in_(
                select(SummarySource.summary_id).where(
                    SummarySource.document_id == doc_uuid
                )
            )
        )

    total = await db.scalar(select(func.count()).select_from(Summary).where(*filters))
    summaries = (
        await db.scalars(
            select(Summary)
            .where(*filters)
            .options(selectinload(Summary.sources))
            .order_by(Summary.created_at.desc(), Summary.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return SummaryPage(
        items=[SummaryOut.from_model(s, s.sources) for s in summaries],
        total=total or 0,
    )


@router.get(
    "/{summary_id}",
    response_model=SummaryEnvelope,
    summary="Um resumo, com o conteúdo quando pronto",
    responses=_error("unauthenticated", "summary_not_found"),
)
async def get_summary(
    user: CurrentUser, db: DbSession, summary_id: SummaryId
) -> SummaryEnvelope:
    summary = await get_owned_summary(db, user, summary_id)
    return SummaryEnvelope(
        summary=SummaryDetailOut.from_model(summary, summary.sources)
    )


@router.delete(
    "/{summary_id}",
    status_code=204,
    summary="Excluir um resumo",
    responses=_error("unauthenticated", "summary_not_found", "summary_in_progress"),
)
async def delete_summary(
    user: CurrentUser, db: DbSession, summary_id: SummaryId
) -> Response:
    """Resumo `pending` ou `processing` não pode ser excluído (409). Excluir
    não devolve o pedido ao limite diário: `summary_requests` fica."""
    summary = await get_owned_summary(db, user, summary_id, for_update=True)
    if summary.status in ACTIVE_STATUSES:
        raise ApiError("summary_in_progress")
    # DELETE direto: as fontes saem pelo ON DELETE CASCADE do banco.
    await db.execute(delete(Summary).where(Summary.id == summary.id))
    await db.commit()
    logger.info("summary_deleted sum=%s", short(summary.id))
    return Response(status_code=204)
