"""Tabelas do banco (spec, seção 5).

Todas as chaves primárias são UUID v4 geradas pela aplicação, e as datas são
`timestamptz` em UTC. Qualquer mudança aqui depois da migração inicial vira uma
migração nova do Alembic (`migrations/versions/`), nunca edição da inicial.
"""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CHAR, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Nomes fixos para índices e restrições: a migração inicial e as próximas
# geradas pelo Alembic usam os mesmos nomes, o que permite alterar ou remover
# uma restrição depois.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

SUMMARY_KINDS = ("single", "multi")
SUMMARY_STATUSES = ("pending", "processing", "done", "failed")
SUMMARY_STRATEGIES = ("direct", "map_reduce", "consolidated")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _in(column: str, values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # Unicidade sem diferenciar maiúsculas: a API grava em minúsculas, e o
        # banco recusa o que escapar disso.
        CheckConstraint("username = lower(username)", name="username_lowercase"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    full_name: Mapped[str] = mapped_column(String(120))
    username: Mapped[str] = mapped_column(String(30), unique=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)  # Argon2id (#59)
    bio: Mapped[str | None] = mapped_column(String(500))
    avatar_path: Mapped[str | None] = mapped_column(Text)  # relativo ao UPLOAD_DIR
    created_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now()
    )


class AuthSession(Base):
    """Sessão de login. O cookie leva o token; aqui fica só o SHA-256 dele."""

    __tablename__ = "auth_sessions"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]

    user: Mapped[User] = relationship(lazy="raise")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_user_id_created_at", "user_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    original_name: Mapped[str] = mapped_column(String(255))  # só para exibir
    storage_path: Mapped[str] = mapped_column(Text)  # "<user_id>/<id>.pdf"
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    page_count: Mapped[int] = mapped_column(Integer)
    text_chars: Mapped[int] = mapped_column(Integer)
    has_text: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentText(Base):
    """Texto por página, separado para a listagem não carregar o texto."""

    __tablename__ = "document_texts"

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    pages: Mapped[list[str]] = mapped_column(JSONB)


class Summary(Base):
    __tablename__ = "summaries"
    __table_args__ = (
        CheckConstraint(_in("kind", SUMMARY_KINDS), name="kind"),
        CheckConstraint(_in("status", SUMMARY_STATUSES), name="status"),
        CheckConstraint(
            f"strategy IS NULL OR {_in('strategy', SUMMARY_STRATEGIES)}",
            name="strategy",
        ),
        Index("ix_summaries_user_id_created_at", "user_id", text("created_at DESC")),
        Index("ix_summaries_user_id_status", "user_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(10))
    content: Mapped[str | None] = mapped_column(Text)  # Markdown, só quando done
    error_code: Mapped[str | None] = mapped_column(String(40))  # só quando failed
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(10))
    strategy: Mapped[str | None] = mapped_column(String(12))
    llm_calls: Mapped[int] = mapped_column(default=0, server_default="0")
    prompt_tokens: Mapped[int] = mapped_column(default=0, server_default="0")
    completion_tokens: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None]  # finished_at - created_at, com a fila
    # true só nos single gerados dentro de um multi (6.6.2)
    is_child: Mapped[bool] = mapped_column(default=False, server_default="false")

    sources: Mapped[list["SummarySource"]] = relationship(
        order_by="SummarySource.position", lazy="raise"
    )


class SummarySource(Base):
    """Documento de um resumo, na ordem da seleção. O nome sobrevive à
    exclusão do documento (`document_id` vira NULL)."""

    __tablename__ = "summary_sources"

    summary_id: Mapped[UUID] = mapped_column(
        ForeignKey("summaries.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    document_name: Mapped[str] = mapped_column(String(255))


class SummaryRequest(Base):
    """Só inserção: conta o limite diário mesmo se o resumo for excluído."""

    __tablename__ = "summary_requests"
    __table_args__ = (
        Index("ix_summary_requests_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LLMCall(Base):
    """Só inserção: uma linha por chamada ao LLM concluída, para o teto global
    de tokens (LLM_DAILY_TOKEN_BUDGET)."""

    __tablename__ = "llm_calls"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    prompt_tokens: Mapped[int] = mapped_column(Integer)
    completion_tokens: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
