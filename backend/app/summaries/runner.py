"""Execução dos resumos em segundo plano (spec, seção 6.6.5).

Uma instância por processo, criada no lifespan. `schedule` cria uma task por
resumo e guarda a referência até ela terminar (sem isso, o coletor de lixo
pode descartar a task no meio).

A tarefa nunca segura sessão nem transação enquanto chama o LLM: cada passo de
banco abre uma sessão curta da fábrica e a fecha antes da chamada seguinte.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import DocumentText, LLMCall, Summary, SummarySource
from app.errors import LLMTimeout, LLMUnavailable
from app.llm.client import LLMResult
from app.summaries.pipeline import OnCall, PipelineResult, SummaryPipeline

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("pending", "processing")


def short(value: UUID) -> str:
    """IDs nos logs só com os 8 primeiros caracteres (spec 6.9)."""
    return str(value)[:8]


def duration_ms(start: datetime, end: datetime) -> int:
    return max(0, round((end - start).total_seconds() * 1000))


@dataclass
class _Usage:
    """Chamadas concluídas de um resumo, inclusive as de um resumo que falhou."""

    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class _Part:
    name: str
    pages: list[str] = field(default_factory=list)
    text: str | None = None
    child_id: UUID | None = None
    usage: _Usage = field(default_factory=_Usage)


@dataclass
class _Job:
    summary_id: UUID
    user_id: UUID
    kind: str
    parts: list[_Part]

    @property
    def children(self) -> list[_Part]:
        return [part for part in self.parts if part.child_id is not None]


class _ChildFailed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class SummaryRunner:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        pipeline: SummaryPipeline,
        *,
        job_timeout_s: float,
        clock: Callable[[], datetime],
    ) -> None:
        self.sessions = sessions
        self.pipeline = pipeline
        self.job_timeout_s = job_timeout_s
        self.clock = clock
        self._tasks: dict[UUID, asyncio.Task[None]] = {}

    # --- ciclo de vida ----------------------------------------------------

    def schedule(self, summary_id: UUID) -> None:
        task = asyncio.create_task(self._run(summary_id), name=f"resumo-{summary_id}")
        self._tasks[summary_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(summary_id, None))

    @property
    def running(self) -> int:
        return len(self._tasks)

    async def wait_idle(self) -> None:
        """Espera as tasks em andamento terminarem (usado nos testes)."""
        while self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def recover_interrupted(self) -> int:
        """Startup: nenhuma task sobrevive a um restart, então todo resumo
        `pending` ou `processing` vira `failed` com `interrupted`."""
        now = self.clock()
        async with self.sessions() as session, session.begin():
            rows = (
                await session.execute(
                    select(Summary.id, Summary.created_at).where(
                        Summary.status.in_(ACTIVE_STATUSES)
                    )
                )
            ).all()
            for summary_id, created_at in rows:
                await session.execute(
                    update(Summary)
                    .where(Summary.id == summary_id)
                    .values(
                        status="failed",
                        error_code="interrupted",
                        content=None,
                        finished_at=now,
                        duration_ms=duration_ms(created_at, now),
                    )
                )
        for summary_id, _ in rows:
            logger.warning("summary_failed sum=%s code=interrupted", short(summary_id))
        return len(rows)

    async def shutdown(self) -> None:
        """Shutdown: cancela as tasks (cada uma grava o próprio resumo como
        `interrupted`, com os contadores) e, por garantia, marca o que tiver
        sobrado ativo."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.recover_interrupted()

    # --- tarefa de um resumo ----------------------------------------------

    async def _run(self, summary_id: UUID) -> None:
        """Nenhuma exceção sai daqui: uma task que morre calada deixaria o
        resumo preso em `processing` e o erro (com o texto do resumo nos
        parâmetros do SQL) no log do asyncio."""
        try:
            await self._execute(summary_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 (a task não pode morrer calada)
            # Só o tipo: a mensagem do SQLAlchemy traz os parâmetros (6.9).
            logger.error(
                "summary_task_error sum=%s error=%s",
                short(summary_id),
                type(exc).__name__,
            )
            try:
                await self._fail(summary_id, "internal_error", _Usage())
            except Exception as again:  # noqa: BLE001
                logger.error(
                    "summary_task_error sum=%s error=%s stage=fail",
                    short(summary_id),
                    type(again).__name__,
                )

    async def _execute(self, summary_id: UUID) -> None:
        job = await self._start(summary_id)
        if job is None:
            return
        if job.kind == "multi":
            await self._execute_multi(job)
        else:
            await self._execute_single(job)

    def _recorder(self, user_id: UUID, usage: _Usage) -> OnCall:
        async def on_call(result: LLMResult) -> None:
            usage.llm_calls += 1
            usage.prompt_tokens += result.prompt_tokens
            usage.completion_tokens += result.completion_tokens
            async with self.sessions() as session, session.begin():
                session.add(
                    LLMCall(
                        user_id=user_id,
                        prompt_tokens=result.prompt_tokens,
                        completion_tokens=result.completion_tokens,
                        created_at=self.clock(),
                    )
                )

        return on_call

    async def _execute_single(self, job: _Job) -> None:
        part = job.parts[0]
        usage = part.usage
        deadline = asyncio.timeout(self.job_timeout_s)
        try:
            async with deadline:
                result = await self.pipeline.summarize_single(
                    part.name, part.pages, on_call=self._recorder(job.user_id, usage)
                )
        except TimeoutError:
            # Só é llm_timeout se o prazo da tarefa estourou; outro timeout
            # (o connect do banco num on_call, por exemplo) é erro interno.
            code = "llm_timeout" if deadline.expired() else "internal_error"
            await self._fail(job.summary_id, code, usage)
        except (LLMTimeout, LLMUnavailable) as exc:
            await self._fail(job.summary_id, exc.code, usage)
        except asyncio.CancelledError:
            # Shutdown: grava o próprio resumo, com as chamadas já feitas.
            await self._fail(job.summary_id, "interrupted", usage)
            raise
        except Exception as exc:  # noqa: BLE001 (a task não pode morrer calada)
            logger.error(
                "summary_error sum=%s error=%s",
                short(job.summary_id),
                type(exc).__name__,
            )
            await self._fail(job.summary_id, "internal_error", usage)
        else:
            await self._finish(job.summary_id, result)

    async def _execute_multi(self, job: _Job) -> None:
        usage = _Usage()
        deadline = asyncio.timeout(self.job_timeout_s)
        try:
            async with deadline:
                await self._run_children(job)
                result = await self.pipeline.summarize_consolidated(
                    [(part.name, part.text or "") for part in job.parts],
                    on_call=self._recorder(job.user_id, usage),
                )
        except _ChildFailed as exc:
            await self._fail(job.summary_id, exc.code, usage)
        except TimeoutError:
            code = "llm_timeout" if deadline.expired() else "internal_error"
            await self._fail_children(job, code)
            await self._fail(job.summary_id, code, usage)
        except (LLMTimeout, LLMUnavailable) as exc:
            await self._fail(job.summary_id, exc.code, usage)
        except asyncio.CancelledError:
            await self._fail_children(job, "interrupted")
            await self._fail(job.summary_id, "interrupted", usage)
            raise
        except Exception as exc:
            logger.error(
                "summary_error sum=%s error=%s",
                short(job.summary_id),
                type(exc).__name__,
            )
            await self._fail_children(job, "internal_error")
            await self._fail(job.summary_id, "internal_error", usage)
        else:
            await self._finish(job.summary_id, result)

    async def _run_children(self, job: _Job) -> None:
        failures: list[str] = []
        tasks = [
            asyncio.ensure_future(self._run_child(job.user_id, part, failures))
            for part in job.children
        ]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        if failures:
            raise _ChildFailed(failures[0])

    async def _run_child(self, user_id: UUID, part: _Part, failures: list[str]) -> None:
        assert part.child_id is not None
        try:
            result = await self.pipeline.summarize_single(
                part.name, part.pages, on_call=self._recorder(user_id, part.usage)
            )
        except (LLMTimeout, LLMUnavailable) as exc:
            code = exc.code
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error(
                "summary_error sum=%s error=%s",
                short(part.child_id),
                type(exc).__name__,
            )
            code = "internal_error"
        else:
            await self._finish(part.child_id, result)
            part.text = result.text.replace("\x00", "")
            return
        failures.append(code)
        await self._fail(part.child_id, code, part.usage)

    async def _fail_children(self, job: _Job, code: str) -> None:
        for part in job.children:
            assert part.child_id is not None
            await self._fail(part.child_id, code, part.usage)

    async def _start(self, summary_id: UUID) -> _Job | None:
        async with self.sessions() as session, session.begin():
            summary = await session.scalar(
                select(Summary).where(Summary.id == summary_id).with_for_update()
            )
            if summary is None or summary.status != "pending":
                return None
            sources = (
                await session.scalars(
                    select(SummarySource)
                    .where(SummarySource.summary_id == summary_id)
                    .order_by(SummarySource.position)
                )
            ).all()
            if summary.kind == "single":
                sources = sources[:1]
            now = self.clock()
            parts: list[_Part] = []
            pending: list[tuple[_Part, SummarySource]] = []
            for source in sources:
                if summary.kind == "multi" and source.document_id is not None:
                    reused = await self._reusable(session, summary, source.document_id)
                    if reused is not None:
                        parts.append(_Part(source.document_name, text=reused))
                        continue
                text = (
                    await session.get(DocumentText, source.document_id)
                    if source.document_id is not None
                    else None
                )
                if text is None:
                    # Não deveria acontecer: a exclusão espera o FOR SHARE da
                    # criação e depois recusa com document_in_use.
                    logger.error("summary_source_missing sum=%s", short(summary_id))
                    self._mark_failed(summary, "internal_error", _Usage())
                    return None
                parts.append(_Part(source.document_name, pages=list(text.pages)))
                pending.append((parts[-1], source))
            if not parts:
                logger.error("summary_source_missing sum=%s", short(summary_id))
                self._mark_failed(summary, "internal_error", _Usage())
                return None
            if summary.kind == "multi":
                for part, source in pending:
                    part.child_id = await self._create_child(
                        session, summary, source, now
                    )
            summary.status = "processing"
            summary.started_at = now
            if summary.kind == "multi":
                logger.info(
                    "summary_multi_started sum=%s reused=%d children=%d",
                    short(summary_id),
                    sum(1 for part in parts if part.child_id is None),
                    sum(1 for part in parts if part.child_id is not None),
                )
            return _Job(summary_id, summary.user_id, summary.kind, parts)

    @staticmethod
    async def _reusable(
        session: AsyncSession, summary: Summary, document_id: UUID
    ) -> str | None:
        return await session.scalar(
            select(Summary.content)
            .join(SummarySource, SummarySource.summary_id == Summary.id)
            .where(
                Summary.user_id == summary.user_id,
                Summary.kind == "single",
                Summary.status == "done",
                Summary.model == summary.model,
                Summary.prompt_version == summary.prompt_version,
                SummarySource.document_id == document_id,
            )
            .order_by(Summary.created_at.desc(), Summary.id.desc())
            .limit(1)
        )

    @staticmethod
    async def _create_child(
        session: AsyncSession,
        summary: Summary,
        source: SummarySource,
        now: datetime,
    ) -> UUID:
        child = Summary(
            user_id=summary.user_id,
            kind="single",
            status="processing",
            model=summary.model,
            prompt_version=summary.prompt_version,
            created_at=now,
            started_at=now,
            is_child=True,
        )
        session.add(child)
        await session.flush()
        session.add(
            SummarySource(
                summary_id=child.id,
                position=0,
                document_id=source.document_id,
                document_name=source.document_name,
            )
        )
        logger.info(
            "summary_child_created sum=%s parent=%s",
            short(child.id),
            short(summary.id),
        )
        return child.id

    async def _finish(self, summary_id: UUID, result: PipelineResult) -> None:
        async with self.sessions() as session, session.begin():
            summary = await session.get(Summary, summary_id, with_for_update=True)
            if summary is None or summary.status != "processing":
                return  # já foi marcado interrupted; não sobrescreve
            now = self.clock()
            summary.status = "done"
            # O Postgres recusa NUL em text; o texto do PDF já sai sem NUL
            # (6.5), mas a saída do modelo não passa por aquela limpeza.
            summary.content = result.text.replace("\x00", "")
            summary.error_code = None
            summary.strategy = result.strategy
            summary.llm_calls = result.llm_calls
            summary.prompt_tokens = result.prompt_tokens
            summary.completion_tokens = result.completion_tokens
            summary.finished_at = now
            summary.duration_ms = duration_ms(summary.created_at, now)
        logger.info(
            "summary_done sum=%s strategy=%s calls=%d prompt_tokens=%d ms=%d",
            short(summary_id),
            result.strategy,
            result.llm_calls,
            result.prompt_tokens,
            summary.duration_ms,
        )

    async def _fail(self, summary_id: UUID, code: str, usage: _Usage) -> None:
        async with self.sessions() as session, session.begin():
            summary = await session.get(Summary, summary_id, with_for_update=True)
            if summary is None or summary.status not in ACTIVE_STATUSES:
                return
            self._mark_failed(summary, code, usage)

    def _mark_failed(self, summary: Summary, code: str, usage: _Usage) -> None:
        """Nunca grava conteúdo parcial; os contadores são das chamadas que
        chegaram a terminar."""
        now = self.clock()
        summary.status = "failed"
        summary.content = None
        summary.error_code = code
        summary.llm_calls = usage.llm_calls
        summary.prompt_tokens = usage.prompt_tokens
        summary.completion_tokens = usage.completion_tokens
        summary.finished_at = now
        summary.duration_ms = duration_ms(summary.created_at, now)
        logger.warning("summary_failed sum=%s code=%s", short(summary.id), code)
