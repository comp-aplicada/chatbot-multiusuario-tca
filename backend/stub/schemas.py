"""Objetos de resposta e de requisição do contrato (seção 7).

Servem para o Swagger de `/api/docs` mostrar os campos exatos que o front
espera. A validação de conteúdo fica nas rotas, porque os erros precisam sair
no formato do contrato, com `fields`.
"""

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    fields: dict[str, str] | None = None


class ErrorOut(BaseModel):
    error: ErrorBody


class HealthOut(BaseModel):
    status: str
    database: str
    model: str


class UserOut(BaseModel):
    id: str
    full_name: str
    username: str
    email: str
    bio: str | None
    avatar_url: str | None
    created_at: str


class UserEnvelope(BaseModel):
    user: UserOut


class DocumentOut(BaseModel):
    id: str
    name: str
    size_bytes: int
    page_count: int
    has_text: bool
    created_at: str
    summary_count: int


class DocumentEnvelope(BaseModel):
    document: DocumentOut


class SummaryDocumentRef(BaseModel):
    id: str | None
    name: str


class SummaryErrorOut(BaseModel):
    code: str
    message: str


class SummaryOut(BaseModel):
    id: str
    kind: str
    status: str
    documents: list[SummaryDocumentRef]
    error: SummaryErrorOut | None
    strategy: str | None
    model: str
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    created_at: str
    finished_at: str | None
    duration_ms: int | None
    is_child: bool
    content: str | None = None


class SummaryEnvelope(BaseModel):
    summary: SummaryOut


class DocumentDetail(BaseModel):
    document: DocumentOut
    summaries: list[SummaryOut]


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    total: int


class SummaryPage(BaseModel):
    items: list[SummaryOut]
    total: int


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


class LoginIn(BaseModel):
    login: str = ""
    password: str = ""


class ProfileUpdateIn(BaseModel):
    """Só os campos enviados são alterados; `email` exige `current_password`."""

    full_name: str | None = None
    email: str | None = None
    bio: str | None = None
    current_password: str | None = None


class PasswordChangeIn(BaseModel):
    current_password: str = ""
    new_password: str = ""


class SummaryCreateIn(BaseModel):
    document_ids: list[str] = Field(default_factory=list)
