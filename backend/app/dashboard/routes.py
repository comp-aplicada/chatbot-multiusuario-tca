"""`GET /api/dashboard` (spec, seções 6.8 e 7.6).

Uma chamada só com o que a tela inicial precisa: perfil resumido, contadores
e os 5 documentos e 5 resumos mais recentes. Tudo filtrado pelo usuário do
cookie; nada de outro usuário entra em nenhuma das consultas.
"""

from collections import defaultdict
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import CurrentUser
from app.db.models import Document, Summary, SummarySource
from app.db.session import DbSession
from app.schemas import (
    DashboardOut,
    DashboardStats,
    DashboardUser,
    DocumentOut,
    ErrorOut,
    SummaryOut,
    avatar_url,
)

router = APIRouter(prefix="/api", tags=["dashboard"])

RECENT = 5


async def summary_counts(db: AsyncSession, ids: list[UUID]) -> dict[UUID, int]:
    """Quantos resumos usam cada documento (mesma conta da listagem, #67)."""
    if not ids:
        return {}
    rows = await db.execute(
        select(SummarySource.document_id, func.count(func.distinct(SummarySource.summary_id)))
        .where(SummarySource.document_id.in_(ids))
        .group_by(SummarySource.document_id)
    )
    return {document_id: count for document_id, count in rows.all()}


async def sources_of(db: AsyncSession, ids: list[UUID]) -> dict[UUID, list[SummarySource]]:
    """Fontes de cada resumo, numa consulta só."""
    sources: dict[UUID, list[SummarySource]] = defaultdict(list)
    if ids:
        rows = await db.scalars(
            select(SummarySource)
            .where(SummarySource.summary_id.in_(ids))
            .order_by(SummarySource.summary_id, SummarySource.position)
        )
        for source in rows:
            sources[source.summary_id].append(source)
    return sources


@router.get(
    "/dashboard",
    response_model=DashboardOut,
    summary="Dados da tela inicial",
    responses={401: {"model": ErrorOut, "description": "unauthenticated"}},
)
async def dashboard(request: Request, user: CurrentUser, db: DbSession) -> DashboardOut:
    documents_count, storage_used = (
        await db.execute(
            select(func.count(Document.id), func.coalesce(func.sum(Document.size_bytes), 0))
            .where(Document.user_id == user.id)
        )
    ).one()
    # Concluídos, filhos incluídos (6.8): cada filho de um consolidado vira um
    # resumo individual normal na lista do usuário.
    summaries_done = await db.scalar(
        select(func.count(Summary.id)).where(
            Summary.user_id == user.id, Summary.status == "done"
        )
    )

    recent_documents = (
        await db.scalars(
            select(Document)
            .where(Document.user_id == user.id)
            .order_by(Document.created_at.desc(), Document.id.desc())
            .limit(RECENT)
        )
    ).all()
    recent_summaries = (
        await db.scalars(
            select(Summary)
            .where(Summary.user_id == user.id)
            .order_by(Summary.created_at.desc(), Summary.id.desc())
            .limit(RECENT)
        )
    ).all()
    counts = await summary_counts(db, [d.id for d in recent_documents])
    sources = await sources_of(db, [s.id for s in recent_summaries])

    return DashboardOut(
        user=DashboardUser(
            full_name=user.full_name,
            username=user.username,
            avatar_url=avatar_url(user),
        ),
        stats=DashboardStats(
            documents=documents_count,
            summaries_done=summaries_done or 0,
            storage_used_bytes=int(storage_used),
            storage_quota_bytes=request.app.state.settings.user_quota_bytes,
        ),
        recent_documents=[
            DocumentOut.from_model(d, counts.get(d.id, 0)) for d in recent_documents
        ],
        recent_summaries=[SummaryOut.from_model(s, sources[s.id]) for s in recent_summaries],
    )
