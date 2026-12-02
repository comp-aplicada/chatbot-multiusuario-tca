"""Rotas de `/api/documents` (spec, seções 6.5 e 7.4).

Toda consulta filtra por `user_id = current_user.id`: o documento de outro
usuário responde 404, igual a um ID que não existe (6.3, autorização).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Annotated, BinaryIO
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.deps import CurrentUser, now
from app.config import Settings
from app.db.models import Document, DocumentText, Summary, SummarySource, User
from app.db.session import DbSession
from app.documents.extraction import ExtractionError, PdfExtractor
from app.documents.storage import (
    DocumentStorage,
    TempUpload,
    UploadTooLarge,
    sanitize_name,
)
from app.errors import ERRORS, ApiError, invalid_request
from app.schemas import (
    DocumentDetail,
    DocumentEnvelope,
    DocumentOut,
    DocumentPage,
    ErrorOut,
    SummaryOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/documents", tags=["documentos"])

ACTIVE_STATUSES = ("pending", "processing")
LIKE_ESCAPE = "\\"


def _error(*codes: str) -> dict[int | str, dict[str, object]]:
    """Respostas de erro para o Swagger, agrupadas por status."""
    by_status: dict[int, list[str]] = {}
    for code in codes:
        by_status.setdefault(ERRORS[code][0], []).append(code)
    return {
        status: {"model": ErrorOut, "description": ", ".join(names)}
        for status, names in by_status.items()
    }


def short(value: UUID) -> str:
    """IDs nos logs só com os 8 primeiros caracteres (spec 6.9)."""
    return str(value)[:8]


async def save_upload_or_discard(
    storage: DocumentStorage, source: BinaryIO, max_bytes: int
) -> TempUpload:
    """Copia numa thread. Se a requisição for cancelada no meio, a thread
    continua até o fim; aqui ela é esperada e o temporário, apagado, para não
    sobrar arquivo até o próximo startup."""
    copy = asyncio.ensure_future(
        asyncio.to_thread(storage.save_upload, source, max_bytes)
    )
    try:
        return await asyncio.shield(copy)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            temp = await copy
            await asyncio.to_thread(storage.discard, temp.path)
        raise


def parse_document_id(document_id: str) -> UUID:
    """ID malformado responde 404 `document_not_found`, não 422 (T-SEC)."""
    try:
        return UUID(document_id)
    except ValueError:
        raise ApiError("document_not_found") from None


DocumentId = Annotated[UUID, Depends(parse_document_id)]


def escape_like(value: str) -> str:
    """Escapa `%`, `_` e a própria barra para o `ILIKE` buscar o texto literal."""
    return (
        value.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )


async def summary_counts(db: AsyncSession, ids: list[UUID]) -> dict[UUID, int]:
    """Quantos resumos usam cada documento."""
    if not ids:
        return {}
    rows = await db.execute(
        select(
            SummarySource.document_id,
            func.count(func.distinct(SummarySource.summary_id)),
        )
        .where(SummarySource.document_id.in_(ids))
        .group_by(SummarySource.document_id)
    )
    return {document_id: count for document_id, count in rows.all()}


async def get_owned_document(
    db: AsyncSession, user: User, document_id: UUID, *, for_update: bool = False
) -> Document:
    query = select(Document).where(
        Document.id == document_id, Document.user_id == user.id
    )
    if for_update:
        query = query.with_for_update()
    document = await db.scalar(query)
    if document is None:
        raise ApiError("document_not_found")
    return document


@router.post(
    "",
    status_code=201,
    response_model=DocumentEnvelope,
    summary="Enviar um PDF",
    responses=_error(
        "unauthenticated",
        "quota_exceeded",
        "file_too_large",
        "unsupported_file",
        "pdf_invalid",
        "pdf_encrypted",
        "invalid_request",
        "server_busy",
    ),
)
async def upload_document(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    file: Annotated[UploadFile, File(description="O PDF, até 50 MB")],
) -> DocumentEnvelope:
    """Fluxo da seção 6.5: cópia com tamanho e SHA-256, cota, formato,
    extração isolada, gravação do arquivo com `0600` e do banco."""
    settings: Settings = request.app.state.settings
    storage: DocumentStorage = request.app.state.document_storage
    extractor: PdfExtractor = request.app.state.pdf_extractor
    name = sanitize_name(file.filename)

    def reject(code: str, size: int | None = None) -> ApiError:
        # O Content-Type é do cliente: só entra no log (6.5, passo 4).
        logger.info(
            "document_rejected user=%s code=%s size=%s content_type=%s",
            short(user.id),
            code,
            size,
            file.content_type,
        )
        return ApiError(code)

    try:
        temp = await save_upload_or_discard(
            storage, file.file, settings.upload_max_bytes
        )
    except UploadTooLarge:
        raise reject("file_too_large") from None

    try:
        used = await db.scalar(
            select(func.coalesce(func.sum(Document.size_bytes), 0)).where(
                Document.user_id == user.id
            )
        )
        if used + temp.size_bytes > settings.user_quota_bytes:
            raise reject("quota_exceeded", temp.size_bytes)
        if not name.lower().endswith(".pdf") or not temp.starts_with_pdf_magic:
            raise reject("unsupported_file", temp.size_bytes)

        # Fecha a transação de leitura (current_user e cota) antes da fila e
        # da extração, que somam até 90 s: sem isso, cada upload lento segura
        # uma conexão do pool "idle in transaction".
        await db.commit()
        try:
            extracted = await extractor.extract(temp.path)
        except ExtractionError as exc:
            raise reject(exc.code, temp.size_bytes) from None

        document_id = uuid4()
        storage_path = storage.relative_path(user.id, document_id)
        final = await asyncio.to_thread(storage.install, temp.path, storage_path)
        try:
            document = Document(
                id=document_id,
                user_id=user.id,
                original_name=name,
                storage_path=storage_path,
                size_bytes=temp.size_bytes,
                sha256=temp.sha256,
                page_count=extracted.page_count,
                text_chars=extracted.text_chars,
                has_text=extracted.has_text,
                created_at=now(request),
            )
            db.add(document)
            await db.flush()  # documents antes de document_texts (chave estrangeira)
            db.add(DocumentText(document_id=document_id, pages=extracted.pages))
            await db.commit()
        except BaseException:
            # Banco falhou (ou a requisição foi cancelada): o arquivo não fica.
            await asyncio.to_thread(storage.discard, final)
            raise
    finally:
        await asyncio.to_thread(storage.discard, temp.path)

    logger.info(
        "document_uploaded user=%s doc=%s size=%d pages=%d chars=%d "
        "has_text=%s extract_ms=%d",
        short(user.id),
        short(document.id),
        document.size_bytes,
        document.page_count,
        document.text_chars,
        document.has_text,
        extracted.extract_ms,
    )
    return DocumentEnvelope(document=DocumentOut.from_model(document, 0))


@router.get(
    "",
    response_model=DocumentPage,
    summary="Listar os documentos",
    responses=_error("unauthenticated", "invalid_request"),
)
async def list_documents(
    user: CurrentUser,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=255)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentPage:
    """Do mais novo para o mais antigo. `q` busca no nome sem diferenciar
    maiúsculas, com `%` e `_` tratados como texto."""
    if q and "\x00" in q:
        raise invalid_request("q não pode conter o caractere NUL.")
    filters = [Document.user_id == user.id]
    if q and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        filters.append(Document.original_name.ilike(pattern, escape=LIKE_ESCAPE))

    total = await db.scalar(select(func.count()).select_from(Document).where(*filters))
    documents = (
        await db.scalars(
            select(Document)
            .where(*filters)
            .order_by(Document.created_at.desc(), Document.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    counts = await summary_counts(db, [d.id for d in documents])
    return DocumentPage(
        items=[DocumentOut.from_model(d, counts.get(d.id, 0)) for d in documents],
        total=total or 0,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentDetail,
    summary="Detalhe de um documento, com os resumos que o usam",
    responses=_error("unauthenticated", "document_not_found"),
)
async def get_document(
    user: CurrentUser, db: DbSession, document_id: DocumentId
) -> DocumentDetail:
    document = await get_owned_document(db, user, document_id)
    using = select(SummarySource.summary_id).where(
        SummarySource.document_id == document.id
    )
    summaries = (
        await db.scalars(
            select(Summary)
            .where(Summary.user_id == user.id, Summary.id.in_(using))
            .options(selectinload(Summary.sources))
            .order_by(Summary.created_at.desc(), Summary.id.desc())
        )
    ).all()
    return DocumentDetail(
        document=DocumentOut.from_model(document, len(summaries)),
        summaries=[SummaryOut.from_model(s, s.sources) for s in summaries],
    )


@router.get(
    "/{document_id}/file",
    response_class=FileResponse,
    summary="O PDF, para ver no navegador ou baixar",
    responses={
        200: {"content": {"application/pdf": {}}, "description": "O PDF"},
        **_error("unauthenticated", "document_not_found"),
    },
)
async def get_document_file(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    document_id: DocumentId,
    download: bool = False,
) -> FileResponse:
    """`inline` por padrão; com `?download=1`, `attachment`."""
    storage: DocumentStorage = request.app.state.document_storage
    document = await get_owned_document(db, user, document_id)
    path = storage.absolute(document.storage_path)
    if not await asyncio.to_thread(path.is_file):
        logger.error("document_file_missing doc=%s", short(document.id))
        raise ApiError("document_not_found")
    disposition = "attachment" if download else "inline"
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"{disposition}; filename*=UTF-8''{quote(document.original_name, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-cache",
        },
    )


@router.delete(
    "/{document_id}",
    status_code=204,
    summary="Excluir um documento",
    responses=_error("unauthenticated", "document_not_found", "document_in_use"),
)
async def delete_document(
    request: Request, user: CurrentUser, db: DbSession, document_id: DocumentId
) -> Response:
    """Trava a linha, recusa se um resumo ativo usa o documento e apaga o
    arquivo só depois do commit (6.2 e 6.5)."""
    storage: DocumentStorage = request.app.state.document_storage
    document = await get_owned_document(db, user, document_id, for_update=True)
    in_use = await db.scalar(
        select(
            exists().where(
                SummarySource.document_id == document.id,
                SummarySource.summary_id == Summary.id,
                Summary.status.in_(ACTIVE_STATUSES),
            )
        )
    )
    if in_use:
        raise ApiError("document_in_use")

    path = storage.absolute(document.storage_path)
    # O texto vai em cascata; as fontes dos resumos ficam com document_id NULL.
    await db.delete(document)
    await db.commit()
    try:
        await asyncio.to_thread(path.unlink)
    except FileNotFoundError:
        logger.error("document_file_orphan doc=%s reason=missing", short(document.id))
    except OSError as exc:
        logger.error(
            "document_file_orphan doc=%s error=%s",
            short(document.id),
            type(exc).__name__,
        )
    logger.info("document_deleted user=%s doc=%s", short(user.id), short(document.id))
    return Response(status_code=204)
