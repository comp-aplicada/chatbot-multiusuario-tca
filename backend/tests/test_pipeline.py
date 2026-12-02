"""T-SUM do pipeline (spec 11.1), sem banco: estratégias, trechos e paralelismo."""

import asyncio
import itertools
import re
import time

import pytest

from app.errors import LLMTimeout, LLMUnavailable
from app.llm import prompts
from app.llm.client import LLMResult
from app.summaries.pipeline import (
    PipelineConfig,
    SummaryPipeline,
    document_chars,
    estimate_tokens,
    split_chunks,
    unique_names,
)
from tests.fakes import FakeCall, FakeLLM

# Limites pequenos para os testes: direto até 100 tokens (300 caracteres) e
# trechos de até 50 tokens (150 caracteres).
SMALL = PipelineConfig(direct_max_tokens=100, chunk_tokens=50, chars_per_token=3)


def page(n: int, size: int = 100) -> str:
    """Texto de página reconhecível, com exatamente `size` caracteres."""
    base = f"P{n:03d} "
    return (base * (size // len(base) + 1))[:size]


def pipeline(llm: FakeLLM, config: PipelineConfig = SMALL) -> SummaryPipeline:
    return SummaryPipeline(llm, config)


def covered_pages(chunks) -> list[int]:
    return [n for c in chunks for n in range(c.first_page, c.last_page + 1)]


# Estimativa


@pytest.mark.parametrize(
    ("chars", "divisor", "tokens"),
    [(0, 3, 0), (1, 3, 1), (3, 3, 1), (4, 3, 2), (180_000, 3, 60_000), (7, 3.5, 2)],
)
def test_estimate_tokens_arredonda_para_cima(chars, divisor, tokens):
    assert estimate_tokens(chars, divisor) == tokens


def test_document_chars_soma_as_paginas():
    assert document_chars(["abc", "", "de"]) == 5


# Trechos do map-reduce


def test_trechos_juntam_paginas_inteiras_ate_o_limite():
    pages = [page(n, 70) for n in range(1, 6)]  # 70 + 2 + 70 = 142 <= 150

    chunks = split_chunks(pages, chunk_tokens=50, chars_per_token=3)

    assert [(c.first_page, c.last_page) for c in chunks] == [(1, 2), (3, 4), (5, 5)]
    assert chunks[0].text == f"{pages[0]}\n\n{pages[1]}"
    assert all(len(c.text) <= 150 for c in chunks)


@pytest.mark.parametrize(
    "sizes",
    [
        [10] * 40,
        [149, 1, 150, 3, 0, 0, 80, 80, 80],
        [0, 0, 20, 400, 0, 30, 0],
        [500],
        [0, 0, 0, 10],
        [10, 0, 0, 0],
        [400, 0, 0],
    ],
)
def test_trechos_cobrem_todas_as_paginas_em_ordem_sem_sobreposicao(sizes):
    pages = [page(n, size) if size else "" for n, size in enumerate(sizes, start=1)]

    chunks = split_chunks(pages, chunk_tokens=50, chars_per_token=3)

    covered = covered_pages(chunks)
    # Página grande vira vários trechos da mesma página; tirando essas repetições,
    # a cobertura é exatamente 1..N, em ordem.
    assert sorted(set(covered)) == list(range(1, len(pages) + 1))
    assert covered == sorted(covered)
    for prev, cur in itertools.pairwise(chunks):
        assert cur.first_page in (prev.last_page, prev.last_page + 1)
        if cur.first_page == prev.last_page:  # só acontece dentro de página grande
            assert len(pages[cur.first_page - 1]) > 150
    for c in chunks:  # o limite não conta o separador entre páginas
        assert len(c.text) <= 150 + 2 * (c.last_page - c.first_page)
    # Nenhum texto se perde: os trechos, juntos, têm todo o texto das páginas.
    joined = "".join(c.text.replace("\n\n", "") for c in chunks)
    assert joined == "".join(pages)


def test_paginas_vazias_depois_de_pagina_grande_estendem_o_ultimo_trecho():
    # Depois de uma página cortada, só sobram páginas vazias: elas não viram
    # trecho próprio, mas a faixa do último trecho tem de chegar ao fim.
    chunks = split_chunks(["x" * 400, "", ""], chunk_tokens=50, chars_per_token=3)

    assert [(c.first_page, c.last_page) for c in chunks] == [(1, 1), (1, 1), (1, 3)]
    assert [len(c.text) for c in chunks] == [150, 150, 100]


def test_pagina_grande_e_cortada_em_paragrafos():
    paragraphs = [page(1, 100), page(2, 100), page(3, 40)]
    big = "\n\n".join(paragraphs)  # 244 caracteres

    chunks = split_chunks([big], chunk_tokens=50, chars_per_token=3)

    assert [c.text for c in chunks] == [
        paragraphs[0],
        f"{paragraphs[1]}\n\n{paragraphs[2]}",
    ]
    assert all((c.first_page, c.last_page) == (1, 1) for c in chunks)


def test_paragrafo_grande_e_cortado_em_caracteres():
    big = "x" * 400

    chunks = split_chunks([big], chunk_tokens=50, chars_per_token=3)

    assert [len(c.text) for c in chunks] == [150, 150, 100]


def test_cabecalho_do_trecho():
    chunks = split_chunks([page(1, 70), page(2, 70), page(3, 140)], 50, 3)

    assert [c.header for c in chunks] == ["[páginas 1 a 2]", "[página 3]"]


# Direto


async def test_documento_abaixo_do_limite_faz_uma_chamada_direta():
    llm = FakeLLM()
    pages = [page(1), page(2), "", page(4)]  # 300 caracteres = 100 tokens

    result = await pipeline(llm).summarize_single("a.pdf", pages)

    assert result.strategy == "direct"
    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert (call.kind, call.max_tokens) == ("direct", prompts.MAX_TOKENS_DIRECT)
    assert call.system == prompts.SYSTEM_DIRECT
    assert f"{page(1)}\n\n{page(2)}\n\n{page(4)}" in call.user
    assert result.text == "## Visão geral\nResumo falso (direct).\n"


async def test_contadores_somam_o_usage_das_chamadas():
    llm = FakeLLM()

    result = await pipeline(llm).summarize_single("a.pdf", [page(1)])

    assert result.llm_calls == 1
    assert result.prompt_tokens > 0
    assert result.completion_tokens > 0


async def test_documento_sem_texto_e_recusado():
    with pytest.raises(ValueError):
        await pipeline(FakeLLM()).summarize_single("a.pdf", ["", ""])


# Map-reduce


async def test_documento_acima_do_limite_usa_map_reduce():
    llm = FakeLLM(text=lambda call: f"- parcial {call.kind}")
    pages = [page(n, 70) for n in range(1, 6)]  # 350 caracteres > 300

    result = await pipeline(llm).summarize_single("a.pdf", pages)

    assert result.strategy == "map_reduce"
    assert [c.kind for c in llm.calls] == ["map", "map", "map", "reduce"]
    assert all(c.max_tokens == prompts.MAX_TOKENS_MAP for c in llm.calls_of("map"))
    assert llm.calls_of("reduce")[0].max_tokens == prompts.MAX_TOKENS_REDUCE
    assert result.llm_calls == 4


async def test_reduce_recebe_os_parciais_na_ordem_das_paginas():
    # O 1º map é o mais lento: os parciais terminam fora de ordem.
    def delay(call: FakeCall) -> float:
        return 0.05 if "[páginas 1 a 2]" in call.user else 0.0

    def text(call: FakeCall) -> str:
        found = re.search(r"\[páginas? (\d+)", call.user)
        return f"- resumo do trecho {found.group(1)}" if call.kind == "map" else "ok"

    llm = FakeLLM(text=text, delay=delay)
    pages = [page(n, 70) for n in range(1, 6)]

    await pipeline(llm).summarize_single("a.pdf", pages)

    reduce_user = llm.calls_of("reduce")[0].user
    positions = [reduce_user.index(f"- resumo do trecho {n}") for n in (1, 3, 5)]
    assert positions == sorted(positions)
    assert "[páginas 1 a 2]\n- resumo do trecho 1" in reduce_user
    assert "[página 5]\n- resumo do trecho 5" in reduce_user


async def test_quatro_maps_de_1s_rodam_em_paralelo():
    llm = FakeLLM(delay=lambda call: 1.0 if call.kind == "map" else 0.0)
    pages = [page(n, 150) for n in range(1, 5)]  # 4 trechos de 1 página

    started = time.perf_counter()
    result = await pipeline(llm).summarize_single("a.pdf", pages)
    elapsed = time.perf_counter() - started

    assert len(llm.calls_of("map")) == 4
    assert result.strategy == "map_reduce"
    assert elapsed < 2.0
    assert llm.max_in_flight == 4


async def test_semaforo_limita_as_chamadas_simultaneas():
    llm = FakeLLM(delay=0.02)
    config = PipelineConfig(
        direct_max_tokens=100, chunk_tokens=50, chars_per_token=3, max_concurrency=2
    )
    pages = [page(n, 150) for n in range(1, 7)]

    await SummaryPipeline(llm, config).summarize_single("a.pdf", pages)

    assert len(llm.calls_of("map")) == 6
    assert llm.max_in_flight == 2


async def test_semaforo_e_compartilhado_entre_resumos():
    llm = FakeLLM(delay=0.02)
    config = PipelineConfig(max_concurrency=3)
    shared = SummaryPipeline(llm, config)

    await asyncio.gather(
        *(shared.summarize_single(f"{n}.pdf", [page(n)]) for n in range(8))
    )

    assert len(llm.calls) == 8
    assert llm.max_in_flight == 3


@pytest.mark.parametrize("error", [LLMTimeout(), LLMUnavailable()])
async def test_falha_num_map_cancela_os_outros_e_nao_faz_reduce(error):
    finished: list[str] = []

    def fail_first(call: FakeCall):
        return error if "[página 1]" in call.user else None

    def delay(call: FakeCall) -> float:
        return 0.0 if "[página 1]" in call.user else 0.5

    def text(call: FakeCall) -> str:
        finished.append(call.user)
        return "- ok"

    llm = FakeLLM(error=fail_first, delay=delay, text=text)
    pages = [page(n, 150) for n in range(1, 5)]

    started = time.perf_counter()
    with pytest.raises(type(error)):
        await pipeline(llm).summarize_single("a.pdf", pages)

    assert time.perf_counter() - started < 0.4  # não esperou os maps de 0,5 s
    assert finished == []  # os outros maps foram cancelados antes de terminar
    assert llm.calls_of("reduce") == []
    assert llm.in_flight == 0


async def test_on_call_recebe_cada_chamada_concluida():
    received: list[LLMResult] = []

    async def on_call(result: LLMResult) -> None:
        received.append(result)

    llm = FakeLLM()
    pages = [page(n, 70) for n in range(1, 6)]

    result = await pipeline(llm).summarize_single("a.pdf", pages, on_call=on_call)

    assert len(received) == result.llm_calls == 4
    assert sum(r.prompt_tokens for r in received) == result.prompt_tokens
    assert sum(r.completion_tokens for r in received) == result.completion_tokens


async def test_padroes_da_spec_documento_de_180_mil_caracteres_e_direto():
    llm = FakeLLM()
    pages = ["a" * 1800] * 100  # 180 mil caracteres = 60 mil tokens estimados

    result = await SummaryPipeline(llm).summarize_single("a.pdf", pages)

    assert result.strategy == "direct"


async def test_padroes_da_spec_documento_de_720_mil_caracteres_faz_8_trechos():
    llm = FakeLLM()
    pages = ["a" * 1800] * 400  # 720 mil caracteres = 240 mil tokens estimados

    result = await SummaryPipeline(llm).summarize_single("a.pdf", pages)

    assert result.strategy == "map_reduce"
    assert len(llm.calls_of("map")) == 8
    assert len(llm.calls_of("reduce")) == 1


# Consolidado


async def test_consolidado_faz_uma_chamada_com_os_resumos_na_ordem():
    llm = FakeLLM()
    items = [("b.pdf", "resumo B"), ("a.pdf", "resumo A"), ("c.pdf", "resumo C")]

    result = await pipeline(llm).summarize_consolidated(items)

    assert result.strategy == "consolidated"
    assert result.llm_calls == 1
    (call,) = llm.calls
    assert (call.kind, call.max_tokens) == (
        "consolidated",
        prompts.MAX_TOKENS_CONSOLIDATED,
    )
    assert call.user.index("resumo B") < call.user.index("resumo A")
    assert call.user.index("resumo A") < call.user.index("resumo C")


async def test_consolidado_renomeia_documentos_com_o_mesmo_nome():
    llm = FakeLLM()
    items = [("a.pdf", "um"), ("a.pdf", "dois"), ("b.pdf", "três")]

    await pipeline(llm).summarize_consolidated(items)

    user = llm.calls[0].user
    assert '<documento nome="a.pdf">\num' in user
    assert '<documento nome="a.pdf (2)">\ndois' in user
    assert '<documento nome="b.pdf">\ntrês' in user


async def test_consolidado_precisa_de_dois_documentos():
    with pytest.raises(ValueError):
        await pipeline(FakeLLM()).summarize_consolidated([("a.pdf", "x")])


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["a", "b"], ["a", "b"]),
        (["a", "a", "a"], ["a", "a (2)", "a (3)"]),
        (["a", "b", "a"], ["a", "b", "a (2)"]),
        (["a (2)", "a", "a"], ["a (2)", "a", "a (3)"]),
    ],
)
def test_unique_names(names, expected):
    assert unique_names(names) == expected
