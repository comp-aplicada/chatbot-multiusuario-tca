"""Estado do stub, guardado na memória do processo (issue #57).

Um dicionário por entidade, como a simulação do front faz. Nada é gravado em
disco: ao reiniciar o servidor, tudo volta aos dados de exemplo. O banco de
verdade entra na #58.
"""

import asyncio
import hashlib
import math
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from stub.content import (
    SCANNED_DOCUMENT_NAME,
    SEED_DOCUMENTS,
    consolidated_summary_markdown,
    single_summary_markdown,
)
from stub.errors import SUMMARY_ERROR_MESSAGES, api_error
from stub.pdf import build_pdf

MODEL = "Qwen/Qwen3.8-27B"
MIB = 1024 * 1024
COOKIE_NAME = "tca_session"
SESSION_TTL_S = 12 * 60 * 60
UPLOAD_MAX_BYTES = 50 * MIB
USER_QUOTA_BYTES = 500 * MIB
AVATAR_MAX_BYTES = 2 * MIB
MULTI_MAX_DOCS = 10
MAX_ACTIVE_PER_USER = 3
DAILY_LIMIT = 50
LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_S = 15 * 60
DAY_S = 24 * 60 * 60
# Sem extrator de verdade, um PDF enviado conta 1.800 caracteres por página.
CHARS_PER_PAGE = 1800
# Estratégia pelos tokens estimados, como a API real (spec 6.1 e 6.6.2).
CHARS_PER_TOKEN = 3
SUMMARY_DIRECT_MAX_TOKENS = 60_000
SUMMARY_CHUNK_TOKENS = 30_000
SUMMARY_DOC_MAX_TOKENS = 240_000

DEMO_USERNAME = "demo"
DEMO_PASSWORD = "demo12345"
DEMO_EMAIL = "demo@tca.local"


def iso_date(seconds: float) -> str:
    """ISO 8601 em UTC e sem milissegundos, como no contrato (seção 7)."""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def estimate_tokens(chars: int) -> int:
    """`ceil(caracteres / 3)`, a estimativa da spec 6.1."""
    return math.ceil(chars / CHARS_PER_TOKEN)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class StoredUser:
    id: str
    full_name: str
    username: str
    email: str
    password: str
    bio: str | None
    created_at: float
    updated_at: float
    avatar: tuple[bytes, str] | None = None


@dataclass
class StoredDocument:
    id: str
    user_id: str
    name: str
    data: bytes
    page_count: int
    text_chars: int
    has_text: bool
    created_at: float


@dataclass
class StoredSource:
    document_id: str | None
    name: str


@dataclass
class StoredSummary:
    id: str
    user_id: str
    kind: str
    status: str
    sources: list[StoredSource]
    created_at: float
    is_child: bool
    content: str | None = None
    error_code: str | None = None
    strategy: str | None = None
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finished_at: float | None = None


@dataclass
class LoginFailures:
    attempts: list[float] = field(default_factory=list)
    locked_until: float = 0


class StubState:
    """Usuários, sessões, documentos e resumos do processo."""

    def __init__(
        self,
        *,
        processing_delay_s: float = 1.2,
        completion_delay_s: float = 5.0,
        now=time.time,
    ) -> None:
        self.now = now
        self.processing_delay_s = processing_delay_s
        self.completion_delay_s = completion_delay_s
        self.users: dict[str, StoredUser] = {}
        self.sessions: dict[str, tuple[str, float]] = {}
        self.documents: dict[str, StoredDocument] = {}
        self.summaries: dict[str, StoredSummary] = {}
        self.summary_requests: dict[str, list[float]] = {}
        self.login_failures: dict[str, LoginFailures] = {}
        # Guarda as tarefas em andamento para elas não serem coletadas.
        self._tasks: set[asyncio.Task] = set()

    # Sessões

    def open_session(self, user_id: str) -> str:
        token = secrets.token_hex(32)
        self.sessions[hash_token(token)] = (user_id, self.now() + SESSION_TTL_S)
        return token

    def user_by_token(self, token: str | None) -> StoredUser:
        """Usuário da sessão do cookie, ou 401 `unauthenticated`."""
        if not token:
            raise api_error(401, "unauthenticated")
        digest = hash_token(token)
        session = self.sessions.get(digest)
        if session is None or session[1] <= self.now():
            self.sessions.pop(digest, None)
            raise api_error(401, "unauthenticated")
        user = self.users.get(session[0])
        if user is None:
            raise api_error(401, "unauthenticated")
        return user

    def close_session(self, token: str | None) -> None:
        if token:
            self.sessions.pop(hash_token(token), None)

    def close_other_sessions(self, user_id: str, keep_token: str | None) -> None:
        keep = hash_token(keep_token) if keep_token else None
        for digest, (owner, _) in list(self.sessions.items()):
            if owner == user_id and digest != keep:
                del self.sessions[digest]

    # Usuários

    def user_by_login(self, login: str) -> StoredUser | None:
        lowered = login.strip().lower()
        for user in self.users.values():
            if lowered in (user.username, user.email):
                return user
        return None

    def username_taken(self, username: str, except_id: str | None = None) -> bool:
        return any(
            user.username == username and user.id != except_id
            for user in self.users.values()
        )

    def email_taken(self, email: str, except_id: str | None = None) -> bool:
        return any(
            user.email == email and user.id != except_id
            for user in self.users.values()
        )

    # Bloqueio de login (seção 6.9)

    def locked_seconds(self, key: str) -> int:
        state = self.login_failures.get(key)
        if state is None or state.locked_until <= self.now():
            return 0
        return math.ceil(state.locked_until - self.now())

    def register_failure(self, key: str) -> None:
        current = self.now()
        state = self.login_failures.setdefault(key, LoginFailures())
        state.attempts = [t for t in state.attempts if current - t < LOGIN_LOCKOUT_S]
        state.attempts.append(current)
        if len(state.attempts) >= LOGIN_MAX_FAILURES:
            state.locked_until = current + LOGIN_LOCKOUT_S

    # Documentos

    def owned_document(self, user: StoredUser, document_id: str) -> StoredDocument:
        document = self.documents.get(document_id)
        if document is None or document.user_id != user.id:
            raise api_error(404, "document_not_found")
        return document

    def user_documents(self, user_id: str) -> list[StoredDocument]:
        return self.newest_first(
            [d for d in self.documents.values() if d.user_id == user_id]
        )

    def storage_used(self, user_id: str) -> int:
        return sum(
            len(d.data) for d in self.documents.values() if d.user_id == user_id
        )

    # Resumos

    def owned_summary(self, user: StoredUser, summary_id: str) -> StoredSummary:
        summary = self.summaries.get(summary_id)
        if summary is None or summary.user_id != user.id:
            raise api_error(404, "summary_not_found")
        return summary

    def user_summaries(self, user_id: str) -> list[StoredSummary]:
        return self.newest_first(
            [s for s in self.summaries.values() if s.user_id == user_id]
        )

    def summaries_using(self, document_id: str) -> list[StoredSummary]:
        return [
            summary
            for summary in self.summaries.values()
            if any(source.document_id == document_id for source in summary.sources)
        ]

    @staticmethod
    def is_active(summary: StoredSummary) -> bool:
        return summary.status in ("pending", "processing")

    @staticmethod
    def newest_first(items: list) -> list:
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    def create_summary_record(
        self,
        user_id: str,
        kind: str,
        sources: list[StoredSource],
        is_child: bool,
    ) -> StoredSummary:
        summary = StoredSummary(
            id=str(uuid4()),
            user_id=user_id,
            kind=kind,
            status="processing" if is_child else "pending",
            sources=sources,
            created_at=self.now(),
            is_child=is_child,
        )
        self.summaries[summary.id] = summary
        return summary

    # Execução em segundo plano (o SummaryRunner de verdade vem na #68)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def cancel_tasks(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    def start_summary(self, summary: StoredSummary) -> None:
        if summary.kind == "single":
            self._spawn(self._run_single(summary))
        else:
            self._spawn(self._run_multi(summary))

    def _single_strategy(self, document: StoredDocument | None) -> tuple[str, int]:
        """Direto até SUMMARY_DIRECT_MAX_TOKENS estimados; acima, um map por
        trecho de SUMMARY_CHUNK_TOKENS mais o reduce (spec 6.6.2)."""
        tokens = estimate_tokens(document.text_chars if document else CHARS_PER_PAGE)
        if tokens <= SUMMARY_DIRECT_MAX_TOKENS:
            return "direct", 1
        return "map_reduce", math.ceil(tokens / SUMMARY_CHUNK_TOKENS) + 1

    @staticmethod
    def _should_fail(summary: StoredSummary) -> bool:
        """Um nome com "erro" termina em `failed`: é como a tela de erro é
        demonstrada sem derrubar nada."""
        return any("erro" in source.name.lower() for source in summary.sources)

    def finish_single(self, summary: StoredSummary) -> None:
        if summary.status != "processing":
            return
        source = summary.sources[0] if summary.sources else None
        document = (
            self.documents.get(source.document_id)
            if source and source.document_id
            else None
        )
        summary.finished_at = self.now()
        if self._should_fail(summary):
            summary.status = "failed"
            summary.error_code = "llm_unavailable"
            summary.llm_calls = 1
            return
        strategy, calls = self._single_strategy(document)
        summary.status = "done"
        summary.strategy = strategy
        summary.llm_calls = calls
        summary.prompt_tokens = estimate_tokens(
            document.text_chars if document else CHARS_PER_PAGE
        )
        summary.completion_tokens = 550 + (calls - 1) * 200
        summary.content = single_summary_markdown(
            source.name if source else "documento",
            document.page_count if document else 1,
        )

    async def _run_single(self, summary: StoredSummary) -> None:
        await asyncio.sleep(self.processing_delay_s)
        if summary.status != "pending":
            return
        summary.status = "processing"
        await asyncio.sleep(self.completion_delay_s)
        self.finish_single(summary)

    def _reusable_single(self, document_id: str) -> StoredSummary | None:
        for summary in self.newest_first(list(self.summaries.values())):
            if (
                summary.kind == "single"
                and summary.status == "done"
                and summary.sources
                and summary.sources[0].document_id == document_id
            ):
                return summary
        return None

    async def _run_multi(self, multi: StoredSummary) -> None:
        await asyncio.sleep(self.processing_delay_s)
        if multi.status != "pending":
            return
        multi.status = "processing"
        # Cada documento sem resumo individual pronto gera um resumo filho,
        # que não conta no limite de resumos em andamento.
        children = [
            self.create_summary_record(
                multi.user_id, "single", [StoredSource(s.document_id, s.name)], True
            )
            for s in multi.sources
            if s.document_id and not self._reusable_single(s.document_id)
        ]
        if children:
            await asyncio.sleep(self.completion_delay_s)
            for child in children:
                self.finish_single(child)
        failed = next((c for c in children if c.status == "failed"), None)
        if failed is not None:
            multi.status = "failed"
            multi.error_code = failed.error_code
            multi.finished_at = self.now()
            return
        await asyncio.sleep(self.completion_delay_s / 2)
        if multi.status != "processing":
            return
        multi.status = "done"
        multi.strategy = "consolidated"
        multi.llm_calls = 1
        multi.prompt_tokens = 700 * len(multi.sources)
        multi.completion_tokens = 750
        multi.finished_at = self.now()
        multi.content = consolidated_summary_markdown(
            [source.name for source in multi.sources]
        )

    # JSON do contrato (seção 7)

    def user_json(self, user: StoredUser) -> dict:
        avatar_url = (
            f"/api/users/me/avatar?v={int(user.updated_at)}" if user.avatar else None
        )
        return {
            "id": user.id,
            "full_name": user.full_name,
            "username": user.username,
            "email": user.email,
            "bio": user.bio,
            "avatar_url": avatar_url,
            "created_at": iso_date(user.created_at),
        }

    def document_json(self, document: StoredDocument) -> dict:
        return {
            "id": document.id,
            "name": document.name,
            "size_bytes": len(document.data),
            "page_count": document.page_count,
            "has_text": document.has_text,
            "created_at": iso_date(document.created_at),
            "summary_count": len(self.summaries_using(document.id)),
        }

    def summary_json(self, summary: StoredSummary, with_content: bool) -> dict:
        error = (
            {
                "code": summary.error_code,
                "message": SUMMARY_ERROR_MESSAGES[summary.error_code],
            }
            if summary.error_code
            else None
        )
        body = {
            "id": summary.id,
            "kind": summary.kind,
            "status": summary.status,
            "documents": [
                {"id": source.document_id, "name": source.name}
                for source in summary.sources
            ],
            "error": error,
            "strategy": summary.strategy,
            "model": MODEL,
            "llm_calls": summary.llm_calls,
            "prompt_tokens": summary.prompt_tokens,
            "completion_tokens": summary.completion_tokens,
            "created_at": iso_date(summary.created_at),
            "finished_at": (
                None if summary.finished_at is None else iso_date(summary.finished_at)
            ),
            "duration_ms": (
                None
                if summary.finished_at is None
                else round((summary.finished_at - summary.created_at) * 1000)
            ),
            "is_child": summary.is_child,
        }
        if with_content:
            body["content"] = summary.content if summary.status == "done" else None
        return body

    # Dados de exemplo

    def seed(self) -> None:
        """Usuária `demo`, três PDFs com texto, um digitalizado e quatro
        resumos (dois prontos, um com falha e um de vários documentos)."""
        created_at = self.now() - 20 * DAY_S
        demo = StoredUser(
            id=str(uuid4()),
            full_name="Usuária de Demonstração",
            username=DEMO_USERNAME,
            email=DEMO_EMAIL,
            password=DEMO_PASSWORD,
            bio="Conta de teste do stub da API.",
            created_at=created_at,
            updated_at=created_at,
        )
        self.users[demo.id] = demo

        seeded: list[StoredDocument] = []
        for index, seed_document in enumerate(SEED_DOCUMENTS):
            data = build_pdf(seed_document.title, seed_document.pages)
            document = StoredDocument(
                id=str(uuid4()),
                user_id=demo.id,
                name=seed_document.name,
                data=data,
                page_count=len(seed_document.pages),
                text_chars=len(
                    " ".join(p for page in seed_document.pages for p in page)
                ),
                has_text=True,
                created_at=self.now() - (10 - index * 2) * DAY_S,
            )
            self.documents[document.id] = document
            seeded.append(document)

        scanned = StoredDocument(
            id=str(uuid4()),
            user_id=demo.id,
            name=SCANNED_DOCUMENT_NAME,
            data=build_pdf("Ofício digitalizado", [[""]]),
            page_count=1,
            text_chars=0,
            has_text=False,
            created_at=self.now() - 3 * DAY_S,
        )
        self.documents[scanned.id] = scanned

        report, contract, article = seeded

        def done_single(
            document: StoredDocument, days_ago: float, is_child: bool
        ) -> StoredSummary:
            summary = self.create_summary_record(
                demo.id,
                "single",
                [StoredSource(document.id, document.name)],
                is_child,
            )
            summary.created_at = self.now() - days_ago * DAY_S
            summary.finished_at = summary.created_at + 11.4 + document.page_count * 0.4
            summary.status = "done"
            summary.strategy = "direct"
            summary.llm_calls = 1
            summary.prompt_tokens = estimate_tokens(document.text_chars)
            summary.completion_tokens = 540
            summary.content = single_summary_markdown(
                document.name, document.page_count
            )
            return summary

        done_single(report, 6, False)
        done_single(article, 4.2, True)

        failed = self.create_summary_record(
            demo.id, "single", [StoredSource(contract.id, contract.name)], False
        )
        failed.created_at = self.now() - 5 * DAY_S
        failed.finished_at = failed.created_at + 60
        failed.status = "failed"
        failed.error_code = "llm_timeout"
        failed.llm_calls = 1

        multi = self.create_summary_record(
            demo.id,
            "multi",
            [
                StoredSource(report.id, report.name),
                StoredSource(article.id, article.name),
            ],
            False,
        )
        multi.created_at = self.now() - 4.2 * DAY_S
        multi.finished_at = multi.created_at + 24.8
        multi.status = "done"
        multi.strategy = "consolidated"
        multi.llm_calls = 1
        multi.prompt_tokens = 1400
        multi.completion_tokens = 760
        multi.content = consolidated_summary_markdown([report.name, article.name])
