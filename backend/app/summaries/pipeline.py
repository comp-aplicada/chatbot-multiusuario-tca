"""Pipeline de resumo: direto, map-reduce e consolidado (spec 6.6.2).

Só a lógica de texto e as chamadas ao LLM, sem banco e sem rotas. Quem grava o
resultado é o runner (#68), que também recebe cada chamada concluída por
`on_call` para gravar a linha em `llm_calls` (teto global de tokens, 6.6.1).

Uma instância por processo, criada no lifespan: o semáforo de
`LLM_MAX_CONCURRENCY` vale para todos os usuários e resumos ao mesmo tempo.
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from app.llm import prompts
from app.llm.client import LLMResult

logger = logging.getLogger(__name__)

Strategy = Literal["direct", "map_reduce", "consolidated"]
OnCall = Callable[[LLMResult], Awaitable[None]]

PAGE_SEPARATOR = "\n\n"


class CompleteLLM(Protocol):
    async def complete(
        self, system: str, user: str, *, max_tokens: int, kind: str = ...
    ) -> LLMResult: ...


@dataclass(frozen=True)
class PipelineConfig:
    """Limites do pipeline, com os padrões da spec 6.1.

    Quem monta é o lifespan, a partir do Settings (SUMMARY_DIRECT_MAX_TOKENS,
    SUMMARY_CHUNK_TOKENS, LLM_MAX_CONCURRENCY). `chars_per_token` é o divisor
    da estimativa, calibrado na #63.
    """

    direct_max_tokens: int = 60_000
    chunk_tokens: int = 30_000
    chars_per_token: float = 3.0
    max_concurrency: int = 8


@dataclass(frozen=True)
class Chunk:
    """Trecho do map-reduce: páginas inteiras e consecutivas, numeradas a partir de 1."""

    first_page: int
    last_page: int
    text: str

    @property
    def header(self) -> str:
        return prompts.page_header(self.first_page, self.last_page)


@dataclass(frozen=True)
class PipelineResult:
    text: str
    strategy: Strategy
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int


def estimate_tokens(chars: int, chars_per_token: float = 3.0) -> int:
    """`ceil(caracteres / divisor)`: conservadora para português (spec 6.1)."""
    return math.ceil(chars / chars_per_token)


def document_chars(pages: Sequence[str]) -> int:
    """Mesma conta do `text_chars` do upload: soma das páginas normalizadas."""
    return sum(len(page) for page in pages)


def _split_long(text: str, max_chars: int) -> list[str]:
    """Corta uma página grande em parágrafos e, se ainda passar, em caracteres."""
    pieces: list[str] = []
    for paragraph in text.split(PAGE_SEPARATOR):
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
        else:
            pieces.extend(
                paragraph[i : i + max_chars]
                for i in range(0, len(paragraph), max_chars)
            )

    parts: list[str] = []
    current = ""
    for piece in pieces:
        if not piece:
            continue
        candidate = f"{current}{PAGE_SEPARATOR}{piece}" if current else piece
        if len(candidate) <= max_chars:
            current = candidate
        else:
            parts.append(current)
            current = piece
    if current:
        parts.append(current)
    return parts


def split_chunks(
    pages: Sequence[str], chunk_tokens: int, chars_per_token: float = 3.0
) -> list[Chunk]:
    """Divide o documento em trechos de até `chunk_tokens` estimados.

    Os trechos juntam páginas inteiras e consecutivas e, juntos, cobrem todas as
    páginas em ordem e sem sobreposição. Uma página que sozinha passe do limite
    vira vários trechos dela mesma. Páginas vazias entram no trecho vizinho, só
    para a faixa de páginas continuar contínua.
    """
    max_chars = max(1, math.floor(chunk_tokens * chars_per_token))
    chunks: list[Chunk] = []
    first: int | None = None  # primeira página do trecho em montagem
    texts: list[str] = []
    size = 0

    def flush(last: int) -> None:
        nonlocal first, texts, size
        if first is None:
            return
        if texts:
            chunks.append(Chunk(first, last, PAGE_SEPARATOR.join(texts)))
        elif chunks:  # só páginas vazias: estende o trecho anterior
            prev = chunks[-1]
            chunks[-1] = Chunk(prev.first_page, last, prev.text)
        else:  # vazias no começo: ficam para o próximo trecho
            return
        first, texts, size = None, [], 0

    for number, page in enumerate(pages, start=1):
        if not page:
            if first is None:
                first = number
            continue

        if len(page) > max_chars:
            flush(number - 1)
            parts = _split_long(page, max_chars)
            start = first if first is not None else number
            chunks.extend(
                Chunk(start if i == 0 else number, number, part)
                for i, part in enumerate(parts)
            )
            first, texts, size = None, [], 0
            continue

        # O tamanho conta só o texto das páginas, como o `text_chars` e o
        # SUMMARY_DOC_MAX_TOKENS; o separador entre páginas fica de fora. Assim,
        # com os padrões, o maior documento aceito dá no máximo 8 trechos.
        if texts and size + len(page) > max_chars:
            flush(number - 1)
        if first is None:
            first = number
        texts.append(page)
        size += len(page)

    flush(len(pages))
    return chunks


def unique_names(names: Iterable[str]) -> list[str]:
    """Nomes repetidos viram `nome (2)`, `nome (3)`... na ordem (spec 6.6.2)."""
    used: set[str] = set()
    counts: dict[str, int] = {}
    result: list[str] = []
    for name in names:
        candidate = name
        n = counts.get(name, 1)
        while candidate in used:
            n += 1
            candidate = f"{name} ({n})"
        counts[name] = n
        used.add(candidate)
        result.append(candidate)
    return result


class _Tally:
    """Soma chamadas e tokens de um resumo e repassa cada chamada ao `on_call`."""

    def __init__(self, on_call: OnCall | None) -> None:
        self.on_call = on_call
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def add(self, result: LLMResult) -> None:
        self.calls += 1
        self.prompt_tokens += result.prompt_tokens
        self.completion_tokens += result.completion_tokens
        if self.on_call is not None:
            await self.on_call(result)

    def result(self, text: str, strategy: Strategy) -> PipelineResult:
        return PipelineResult(
            text=text,
            strategy=strategy,
            llm_calls=self.calls,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
        )


class SummaryPipeline:
    def __init__(self, llm: CompleteLLM, config: PipelineConfig | None = None):
        self.llm = llm
        self.config = config or PipelineConfig()
        self._semaphore = asyncio.Semaphore(self.config.max_concurrency)

    def strategy_for(self, pages: Sequence[str]) -> Strategy:
        cfg = self.config
        tokens = estimate_tokens(document_chars(pages), cfg.chars_per_token)
        return "direct" if tokens <= cfg.direct_max_tokens else "map_reduce"

    async def summarize_single(
        self, name: str, pages: Sequence[str], *, on_call: OnCall | None = None
    ) -> PipelineResult:
        """Resumo de um documento: direto ou map-reduce, pela estimativa de tokens.

        Levanta LLMTimeout ou LLMUnavailable da primeira chamada que falhar.
        """
        if not any(pages):
            raise ValueError("documento sem texto")
        tally = _Tally(on_call)

        if self.strategy_for(pages) == "direct":
            text = PAGE_SEPARATOR.join(page for page in pages if page)
            system, user = prompts.direct(name, text)
            result = await self._call(
                system, user, prompts.MAX_TOKENS_DIRECT, "direct", tally
            )
            return tally.result(result.text, "direct")

        chunks = split_chunks(
            pages, self.config.chunk_tokens, self.config.chars_per_token
        )
        partials = await self._gather(
            [
                self._call(
                    *prompts.map_chunk(name, chunk.header, chunk.text),
                    prompts.MAX_TOKENS_MAP,
                    "map",
                    tally,
                )
                for chunk in chunks
            ]
        )
        system, user = prompts.reduce(
            name,
            [(chunk.header, partial.text) for chunk, partial in zip(chunks, partials)],
        )
        result = await self._call(
            system, user, prompts.MAX_TOKENS_REDUCE, "reduce", tally
        )
        return tally.result(result.text, "map_reduce")

    async def summarize_consolidated(
        self, items: Sequence[tuple[str, str]], *, on_call: OnCall | None = None
    ) -> PipelineResult:
        """Consolidado a partir de `(nome do documento, resumo individual)`.

        Os resumos individuais (reaproveitados ou gerados como filhos) vêm do
        runner (#69); aqui só acontece a chamada consolidada.
        """
        if len(items) < 2:
            raise ValueError("o consolidado precisa de pelo menos 2 documentos")
        tally = _Tally(on_call)
        names = unique_names(name for name, _ in items)
        system, user = prompts.consolidated(
            list(zip(names, (summary for _, summary in items)))
        )
        result = await self._call(
            system, user, prompts.MAX_TOKENS_CONSOLIDATED, "consolidated", tally
        )
        return tally.result(result.text, "consolidated")

    async def _call(
        self, system: str, user: str, max_tokens: int, kind: str, tally: _Tally
    ) -> LLMResult:
        async with self._semaphore:
            result = await self.llm.complete(
                system, user, max_tokens=max_tokens, kind=kind
            )
        await tally.add(result)
        return result

    @staticmethod
    async def _gather(
        coros: Sequence[Awaitable[LLMResult]],
    ) -> list[LLMResult]:
        """Roda os maps em paralelo; se um falha, cancela os outros e propaga.

        Diferente do `asyncio.gather` puro, não deixa maps gastando crédito
        depois que o resumo já falhou, e levanta a exceção original (não um
        ExceptionGroup), que o runner traduz no `error_code`.
        """
        tasks = [asyncio.ensure_future(coro) for coro in coros]
        try:
            return list(await asyncio.gather(*tasks))
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
