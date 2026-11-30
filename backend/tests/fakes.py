"""LLM falso para os testes do pipeline de resumo e das rotas (spec 11.1).

Imita a interface de `LLMClient.complete` sem rede e sem gastar crédito. Texto,
atraso e erro são configuráveis por valor fixo ou por função da chamada, o que
permite, por exemplo, atrasar só os maps ou falhar só no 2º documento.
"""

import asyncio
import math
from collections.abc import Callable
from dataclasses import dataclass, field

from app.llm.client import LLMResult


@dataclass(frozen=True)
class FakeCall:
    system: str
    user: str
    max_tokens: int
    kind: str


def _default_text(call: FakeCall) -> str:
    return f"## Visão geral\nResumo falso ({call.kind}).\n"


@dataclass
class FakeLLM:
    text: str | Callable[[FakeCall], str] = _default_text
    delay: float | Callable[[FakeCall], float] = 0.0
    error: BaseException | Callable[[FakeCall], BaseException | None] | None = None
    calls: list[FakeCall] = field(default_factory=list)
    in_flight: int = 0
    max_in_flight: int = 0

    async def complete(
        self, system: str, user: str, *, max_tokens: int, kind: str = "resumo"
    ) -> LLMResult:
        call = FakeCall(system, user, max_tokens, kind)
        self.calls.append(call)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            delay = self.delay(call) if callable(self.delay) else self.delay
            if delay:
                await asyncio.sleep(delay)
            error = self.error(call) if callable(self.error) else self.error
            if error is not None:
                raise error
            text = self.text(call) if callable(self.text) else self.text
        finally:
            self.in_flight -= 1
        return LLMResult(
            text=text,
            prompt_tokens=math.ceil(len(system + user) / 4),
            completion_tokens=math.ceil(len(text) / 4),
            attempts=1,
        )

    def calls_of(self, kind: str) -> list[FakeCall]:
        return [c for c in self.calls if c.kind == kind]
