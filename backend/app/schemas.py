"""Objetos do contrato da API (spec, seção 7).

As rotas de todos os módulos montam as respostas com estes modelos, para que
usuário, documento e resumo saiam sempre com os mesmos campos (o front valida
cada resposta com o zod de `frontend/src/api/types.ts`). Os construtores
`from_model` recebem as linhas do banco já carregadas.
"""

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, PlainSerializer, WithJsonSchema

from app.db.models import Document, Summary, SummarySource, User
from app.errors import SUMMARY_ERRORS


def to_iso_utc(value: datetime) -> str:
    """ISO 8601 em UTC com Z e sem fração, ex.: 2026-12-01T14:00:00Z."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


UtcDatetime = Annotated[
    datetime,
    PlainSerializer(to_iso_utc, return_type=str),
    WithJsonSchema(
        {"type": "string", "format": "date-time", "examples": ["2026-12-01T14:00:00Z"]},
        mode="serialization",
    ),
]

SummaryKind = Literal["single", "multi"]
SummaryStatus = Literal["pending", "processing", "done", "failed"]
SummaryStrategy = Literal["direct", "map_reduce", "consolidated"]


def avatar_url(user: User) -> str | None:
    """URL da foto com o `updated_at` em epoch, para o navegador não mostrar
    a foto antiga do cache depois de uma troca (seção 6.4)."""
    if user.avatar_path is None:
        return None
    return f"/api/users/me/avatar?v={int(user.updated_at.timestamp())}"


# Erro


class ErrorBody(BaseModel):
    code: str
    message: str
    fields: dict[str, str] | None = None


class ErrorOut(BaseModel):
    error: ErrorBody


# Health (7.7)


class HealthOut(BaseModel):
    status: Literal["ok", "error"]
    database: Literal["ok", "error"]
    model: str


# Usuário (7.2 e 7.3)


class UserOut(BaseModel):
    id: UUID
    full_name: str
    username: str
    email: str
    bio: str | None
    avatar_url: str | None
    created_at: UtcDatetime

    @classmethod
    def from_model(cls, user: User) -> "UserOut":
        return cls(
            id=user.id,
            full_name=user.full_name,
            username=user.username,
            email=user.email,
            bio=user.bio,
            avatar_url=avatar_url(user),
            created_at=user.created_at,
        )


class UserEnvelope(BaseModel):
    user: UserOut


# Documento (7.4)


class DocumentOut(BaseModel):
    id: UUID
    name: str
    size_bytes: int
    page_count: int
    has_text: bool
    created_at: UtcDatetime
    summary_count: int

    @classmethod
    def from_model(cls, document: Document, summary_count: int) -> "DocumentOut":
        """`summary_count` é o número de resumos que usam o documento."""
        return cls(
            id=document.id,
            name=document.original_name,
            size_bytes=document.size_bytes,
            page_count=document.page_count,
            has_text=document.has_text,
            created_at=document.created_at,
            summary_count=summary_count,
        )


class DocumentEnvelope(BaseModel):
    document: DocumentOut


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int


# Resumo (7.5)


class SummaryDocumentRef(BaseModel):
    id: UUID | None  # null quando o documento foi excluído
    name: str


class SummaryError(BaseModel):
    code: str
    message: str


class SummaryOut(BaseModel):
    """Resumo sem `content`, como nas listagens e no dashboard."""

    id: UUID
    kind: SummaryKind
    status: SummaryStatus
    documents: list[SummaryDocumentRef]
    error: SummaryError | None
    strategy: SummaryStrategy | None
    model: str
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    created_at: UtcDatetime
    finished_at: UtcDatetime | None
    duration_ms: int | None
    # true nos resumos individuais gerados dentro de um consolidado (6.6.2)
    is_child: bool

    @classmethod
    def _fields(
        cls, summary: Summary, sources: Sequence[SummarySource]
    ) -> dict[str, object]:
        error = None
        if summary.status == "failed":
            code = summary.error_code or "internal_error"
            error = SummaryError(
                code=code,
                message=SUMMARY_ERRORS.get(code, SUMMARY_ERRORS["internal_error"]),
            )
        return {
            "id": summary.id,
            "kind": summary.kind,
            "status": summary.status,
            "documents": [
                SummaryDocumentRef(id=source.document_id, name=source.document_name)
                for source in sorted(sources, key=lambda s: s.position)
            ],
            "error": error,
            "strategy": summary.strategy,
            "model": summary.model,
            "llm_calls": summary.llm_calls,
            "prompt_tokens": summary.prompt_tokens,
            "completion_tokens": summary.completion_tokens,
            "created_at": summary.created_at,
            "finished_at": summary.finished_at,
            "duration_ms": summary.duration_ms,
            "is_child": summary.is_child,
        }

    @classmethod
    def from_model(
        cls, summary: Summary, sources: Sequence[SummarySource]
    ) -> "SummaryOut":
        return cls(**cls._fields(summary, sources))


class SummaryDetailOut(SummaryOut):
    """Resumo com `content`, que só vem preenchido quando `status = done`."""

    content: str | None

    @classmethod
    def from_model(
        cls, summary: Summary, sources: Sequence[SummarySource]
    ) -> "SummaryDetailOut":
        content = summary.content if summary.status == "done" else None
        return cls(**cls._fields(summary, sources), content=content)


class SummaryEnvelope(BaseModel):
    summary: SummaryDetailOut


class SummaryPage(BaseModel):
    items: list[SummaryOut]
    total: int


class DocumentDetail(BaseModel):
    document: DocumentOut
    summaries: list[SummaryOut]


# Dashboard (7.6)


class DashboardUser(BaseModel):
    full_name: str
    username: str
    avatar_url: str | None


class DashboardStats(BaseModel):
    documents: int
    summaries_done: int
    storage_used_bytes: int
    storage_quota_bytes: int


class DashboardOut(BaseModel):
    user: DashboardUser
    stats: DashboardStats
    recent_documents: list[DocumentOut]
    recent_summaries: list[SummaryOut]
