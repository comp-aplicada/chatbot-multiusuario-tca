"""Cliente do LLM (Qwen3) via API compatível com a OpenAI.

O código não testa qual é o provedor: modelo, URL e parâmetros extras vêm só
das configurações (.env). Trocar Groq por DeepInfra é mudar o .env.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
)

from app.errors import LLMTimeout, LLMUnavailable
from app.llm.personas import PERSONAS

logger = logging.getLogger(__name__)

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)
_THINK_UNCLOSED = re.compile(r"<think>.*\Z", re.DOTALL)

# Só para o chat (sai com ele na #58): `complete` devolve as tentativas no
# LLMResult. Quantas tentativas a última chamada a `chat` fez na requisição atual, para o
# log da rota (PRD 5.7). Fica num ContextVar para não mudar a assinatura de
# `chat`: cada requisição roda na sua própria task do asyncio, com uma cópia do
# contexto, então requisições concorrentes não enxergam o valor umas das outras.
# A rota lê `llm_attempts.get()` depois do `await llm.chat(...)`, com sucesso ou erro.
llm_attempts: ContextVar[int] = ContextVar("llm_attempts", default=0)


@dataclass(frozen=True)
class LLMResult:
    """Resultado de uma chamada: texto limpo, `usage` do provedor e tentativas."""

    text: str
    prompt_tokens: int
    completion_tokens: int
    attempts: int


class LLMSettings(Protocol):
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_extra_body: dict[str, Any]
    llm_timeout_s: float
    llm_max_retries: int
    llm_max_tokens: int
    llm_temperature: float
    history_window: int


class ChatMessage(Protocol):
    role: str
    content: str


def clean_reply(text: str | None) -> str:
    """Remove blocos <think> (fechados ou não) e espaços nas pontas."""
    text = _THINK_BLOCK.sub("", text or "")
    text = _THINK_UNCLOSED.sub("", text)
    return text.strip()


def _is_retryable(exc: Exception) -> bool:
    # APITimeoutError é subclasse de APIConnectionError e é tratada antes.
    if isinstance(exc, APIConnectionError):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


class LLMClient:
    def __init__(
        self,
        settings: LLMSettings,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        self._client = AsyncOpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=settings.llm_timeout_s,
            max_retries=0,
        )

    def build_messages(
        self, persona: str, history: Sequence[ChatMessage], question: str
    ) -> list[dict[str, str]]:
        """System prompt da persona + últimas HISTORY_WINDOW mensagens + pergunta."""
        window = self._settings.history_window
        recent = list(history)[-window:] if window > 0 else []
        return [
            {"role": "system", "content": PERSONAS[persona]},
            *({"role": m.role, "content": m.content} for m in recent),
            {"role": "user", "content": question},
        ]

    async def chat(
        self, persona: str, history: Sequence[ChatMessage], question: str
    ) -> str:
        """Pergunta do chat. Levanta LLMTimeout ou LLMUnavailable.

        Fica até a #58 remover o chat; o resumo usa `complete`.
        """
        messages = self.build_messages(persona, history, question)
        llm_attempts.set(0)
        result = await self._create(
            messages,
            max_tokens=self._settings.llm_max_tokens,
            kind="chat",
            on_attempt=llm_attempts.set,
        )
        return result.text

    async def complete(
        self, system: str, user: str, *, max_tokens: int, kind: str = "resumo"
    ) -> LLMResult:
        """Uma chamada com system e user prontos (spec 6.7).

        `kind` só aparece nos logs (direct, map, reduce, consolidated).
        Levanta LLMTimeout ou LLMUnavailable.
        """
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        return await self._create(messages, max_tokens=max_tokens, kind=kind)

    async def _create(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        kind: str,
        on_attempt: Callable[[int], object] | None = None,
    ) -> LLMResult:
        s = self._settings
        max_attempts = 1 + s.llm_max_retries

        for attempt in range(1, max_attempts + 1):
            if on_attempt is not None:
                on_attempt(attempt)
            try:
                response = await self._client.chat.completions.create(
                    model=s.llm_model,
                    messages=messages,
                    temperature=s.llm_temperature,
                    max_tokens=max_tokens,
                    extra_body=s.llm_extra_body,
                )
            except APITimeoutError as exc:
                logger.warning("llm_timeout kind=%s attempt=%d", kind, attempt)
                raise LLMTimeout() from exc
            except (APIConnectionError, APIStatusError) as exc:
                if not _is_retryable(exc):
                    assert isinstance(exc, APIStatusError)
                    logger.error(
                        "llm_error kind=%s status=%d body=%s",
                        kind,
                        exc.status_code,
                        exc.response.text,
                    )
                    raise LLMUnavailable() from exc
                reason = getattr(exc, "status_code", "connection")
                if attempt == max_attempts:
                    logger.error(
                        "llm_unavailable kind=%s attempts=%d reason=%s",
                        kind,
                        attempt,
                        reason,
                    )
                    raise LLMUnavailable() from exc
                delay = 2 ** (attempt - 1)
                logger.warning(
                    "llm_retry kind=%s attempt=%d reason=%s wait_s=%d",
                    kind,
                    attempt,
                    reason,
                    delay,
                )
                await self._sleep(delay)
                continue

            choice = response.choices[0] if response.choices else None
            text = clean_reply(choice.message.content if choice else None)
            if not text:
                # finish_reason=length aqui quer dizer que o max_tokens acabou
                # antes do fim do <think>: sobra só raciocínio, que o
                # clean_reply apaga.
                logger.error(
                    "llm_empty_reply kind=%s attempt=%d finish_reason=%s max_tokens=%d",
                    kind,
                    attempt,
                    choice.finish_reason if choice else None,
                    max_tokens,
                )
                raise LLMUnavailable()
            if choice is not None and choice.finish_reason == "length":
                # Aceita o texto cortado, mas deixa rastro: se aparecer no
                # benchmark, o max_tokens desse tipo de chamada sobe (spec 6.7).
                logger.warning("llm_truncated kind=%s max_tokens=%d", kind, max_tokens)
            usage = response.usage
            return LLMResult(
                text=text,
                prompt_tokens=usage.prompt_tokens if usage else 0,
                completion_tokens=usage.completion_tokens if usage else 0,
                attempts=attempt,
            )

        raise LLMUnavailable()  # inalcançável: o laço sempre retorna ou levanta
