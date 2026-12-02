"""LLMClient.complete (spec, seção 6.7; T-LLM em 11.1).

A política de erros é a do chatbot (retry de 429, 5xx e conexão; timeout e
outros 4xx sem retry; `<think>` removido; resposta vazia vira LLMUnavailable),
agora testada pelo `complete`, que é o único caminho depois que o chat saiu.
"""

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import respx

from app.errors import LLMTimeout, LLMUnavailable
from app.llm.client import LLMClient, LLMResult, clean_reply

BASE_URL = "https://llm.test/v1"
COMPLETIONS = f"{BASE_URL}/chat/completions"


@dataclass
class FakeSettings:
    llm_base_url: str = BASE_URL
    llm_api_key: str = "chave-de-teste"
    llm_model: str = "Qwen/Qwen3.8-27B"
    llm_extra_body: dict[str, Any] = field(
        default_factory=lambda: {"reasoning_effort": "none"}
    )
    llm_timeout_s: float = 60
    llm_max_retries: int = 2
    llm_temperature: float = 0.3


def completion(
    content: str | None,
    *,
    finish_reason: str = "stop",
    usage: dict[str, int] | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "Qwen/Qwen3.8-27B",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
    }
    if usage is not None:
        body["usage"] = {**usage, "total_tokens": sum(usage.values())}
    return httpx.Response(200, json=body)


def error(status: int) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": f"erro {status}"}})


class SleepSpy:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleep() -> SleepSpy:
    return SleepSpy()


def make_client(sleep: SleepSpy, **overrides: Any) -> LLMClient:
    return LLMClient(FakeSettings(**overrides), sleep=sleep)


async def complete(client: LLMClient, max_tokens: int = 600) -> LLMResult:
    return await client.complete("sistema", "usuário", max_tokens=max_tokens)


@pytest.fixture
def mock_llm():
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as router:
        yield router.post(COMPLETIONS)


def sent_body(route: respx.Route, index: int = -1) -> dict[str, Any]:
    return json.loads(route.calls[index].request.content)


# Parâmetros


async def test_parametros_vem_das_configuracoes(mock_llm, sleep):
    mock_llm.mock(return_value=completion("ok"))

    await complete(make_client(sleep, llm_temperature=0.2, llm_model="outro/modelo"))

    body = sent_body(mock_llm)
    assert body["model"] == "outro/modelo"
    assert body["temperature"] == 0.2
    assert body["reasoning_effort"] == "none"  # vindo do extra_body


# Retry e mapeamento de erros


async def test_429_seguido_de_200_resulta_em_sucesso(mock_llm, sleep):
    mock_llm.side_effect = [error(429), completion("Resposta")]

    result = await complete(make_client(sleep))

    assert (result.text, result.attempts) == ("Resposta", 2)
    assert mock_llm.call_count == 2
    assert sleep.calls == [1]


async def test_tres_429_levantam_llm_unavailable(mock_llm, sleep):
    mock_llm.side_effect = [error(429), error(429), error(429)]

    with pytest.raises(LLMUnavailable):
        await complete(make_client(sleep))

    assert mock_llm.call_count == 3
    assert sleep.calls == [1, 2]


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_5xx_tem_retry(mock_llm, sleep, status):
    mock_llm.side_effect = [error(status), completion("ok")]

    assert (await complete(make_client(sleep))).text == "ok"
    assert mock_llm.call_count == 2


async def test_erro_de_conexao_tem_retry(mock_llm, sleep):
    mock_llm.side_effect = [httpx.ConnectError("falhou"), completion("ok")]

    assert (await complete(make_client(sleep))).text == "ok"
    assert mock_llm.call_count == 2


async def test_max_retries_zero_nao_repete(mock_llm, sleep):
    mock_llm.side_effect = [error(429)]

    with pytest.raises(LLMUnavailable):
        await complete(make_client(sleep, llm_max_retries=0))

    assert mock_llm.call_count == 1
    assert sleep.calls == []


async def test_timeout_levanta_llm_timeout_sem_retry(mock_llm, sleep):
    mock_llm.side_effect = httpx.ReadTimeout("demorou")

    with pytest.raises(LLMTimeout):
        await complete(make_client(sleep))

    assert mock_llm.call_count == 1
    assert sleep.calls == []


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_outros_4xx_levantam_llm_unavailable_sem_retry(
    mock_llm, sleep, status, caplog
):
    mock_llm.side_effect = [error(status)]

    with pytest.raises(LLMUnavailable):
        await complete(make_client(sleep))

    assert mock_llm.call_count == 1
    assert sleep.calls == []
    assert f"status={status}" in caplog.text
    assert f"erro {status}" in caplog.text


def test_erros_do_llm_tem_o_codigo_da_tabela_7_10():
    assert LLMTimeout.code == "llm_timeout"
    assert LLMUnavailable.code == "llm_unavailable"


# Limpeza do <think>


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<think>pensando...</think>\n\nOlá!", "Olá!"),
        ("<think>linha 1\nlinha 2</think>Resposta", "Resposta"),
        ("Antes <think>a</think> meio <think>b</think> fim", "Antes  meio  fim"),
        ("Resposta parcial <think>sem fechar\nnunca fecha", "Resposta parcial"),
        ("  sem think  ", "sem think"),
    ],
)
def test_clean_reply(raw, expected):
    assert clean_reply(raw) == expected


async def test_remove_think_da_resposta(mock_llm, sleep):
    mock_llm.mock(return_value=completion("<think>\nhmm\n</think>\n\nOlá!"))

    assert (await complete(make_client(sleep))).text == "Olá!"


@pytest.mark.parametrize(
    "content", ["", "   ", "<think>só pensamento</think>", "<think>sem fim", None]
)
async def test_resposta_vazia_levanta_llm_unavailable(mock_llm, sleep, content):
    mock_llm.mock(return_value=completion(content))

    with pytest.raises(LLMUnavailable):
        await complete(make_client(sleep))

    assert mock_llm.call_count == 1


# complete (resumo, spec 6.7)

USAGE = {"prompt_tokens": 1500, "completion_tokens": 420}


async def test_complete_envia_system_user_e_max_tokens(mock_llm, sleep):
    mock_llm.mock(return_value=completion("## Visão geral\nok", usage=USAGE))

    await make_client(sleep, llm_temperature=0.3).complete(
        "regras", "<documento>texto</documento>", max_tokens=1200
    )

    body = sent_body(mock_llm)
    assert body["messages"] == [
        {"role": "system", "content": "regras"},
        {"role": "user", "content": "<documento>texto</documento>"},
    ]
    assert body["max_tokens"] == 1200
    assert body["temperature"] == 0.3
    assert body["reasoning_effort"] == "none"


async def test_complete_devolve_texto_usage_e_tentativas(mock_llm, sleep):
    mock_llm.side_effect = [
        error(503),
        completion("<think>x</think>\n\n## Visão geral\nok", usage=USAGE),
    ]

    result = await make_client(sleep).complete("s", "u", max_tokens=600)

    assert result == LLMResult(
        text="## Visão geral\nok", prompt_tokens=1500, completion_tokens=420, attempts=2
    )
    assert sleep.calls == [1]


async def test_complete_sem_usage_devolve_zero(mock_llm, sleep):
    mock_llm.mock(return_value=completion("ok"))

    result = await make_client(sleep).complete("s", "u", max_tokens=600)

    assert (result.prompt_tokens, result.completion_tokens) == (0, 0)


@pytest.mark.parametrize(
    ("respostas", "erro", "chamadas", "esperas"),
    [
        ([error(429), error(429), error(429)], LLMUnavailable, 3, [1, 2]),
        ([error(500), error(502), error(503)], LLMUnavailable, 3, [1, 2]),
        ([error(401)], LLMUnavailable, 1, []),
        (httpx.ReadTimeout("demorou"), LLMTimeout, 1, []),
        ([completion("<think>só pensamento</think>")], LLMUnavailable, 1, []),
    ],
)
async def test_complete_com_varias_falhas_seguidas(
    mock_llm, sleep, respostas, erro, chamadas, esperas
):
    mock_llm.side_effect = respostas

    with pytest.raises(erro):
        await make_client(sleep).complete("s", "u", max_tokens=600)

    assert mock_llm.call_count == chamadas
    assert sleep.calls == esperas


async def test_complete_cortado_por_length_aceita_e_registra_no_log(
    mock_llm, sleep, caplog
):
    mock_llm.mock(
        return_value=completion("## Visão geral\nmetade", finish_reason="length")
    )

    result = await make_client(sleep).complete("s", "u", max_tokens=600, kind="map")

    assert result.text == "## Visão geral\nmetade"
    assert "llm_truncated kind=map max_tokens=600" in caplog.text


async def test_complete_vazio_por_length_registra_o_finish_reason(
    mock_llm, sleep, caplog
):
    # O max_tokens acabou dentro do <think>: o texto limpo fica vazio.
    mock_llm.mock(
        return_value=completion("<think>pensando sem parar", finish_reason="length")
    )

    with pytest.raises(LLMUnavailable):
        await make_client(sleep).complete("s", "u", max_tokens=600, kind="map")

    assert (
        "llm_empty_reply kind=map attempt=1 finish_reason=length max_tokens=600"
        in caplog.text
    )
    assert "llm_truncated" not in caplog.text
    assert mock_llm.call_count == 1


async def test_complete_sem_corte_nao_registra_llm_truncated(mock_llm, sleep, caplog):
    mock_llm.mock(return_value=completion("ok"))

    await make_client(sleep).complete("s", "u", max_tokens=600)

    assert "llm_truncated" not in caplog.text
