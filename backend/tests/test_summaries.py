"""Rotas de resumo e execução em segundo plano (spec 6.6.1, 6.6.5 e 7.5;
T-SUM e T-SEC em 11.1), para o resumo individual.

Os documentos entram direto no banco (não dependem do upload) e o LLM é o
`FakeLLM`: nenhum teste usa a rede.
"""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.db.models import (
    Document,
    DocumentText,
    LLMCall,
    Summary,
    SummaryRequest,
    SummarySource,
)
from app.errors import LLMTimeout, LLMUnavailable
from app.main import create_app
from app.summaries.pipeline import PipelineConfig, SummaryPipeline
from tests.conftest import http_client
from tests.fakes import FakeLLM

TEXT = "Relatório da equipe com frases comuns em português. " * 5


@pytest.fixture
async def user(make_user):
    return await make_user("ana")


@pytest.fixture
async def api(logged_client, user):
    return await logged_client(user)


@pytest.fixture
def runner(app):
    return app.state.summary_runner


@pytest.fixture
def fake(runner) -> FakeLLM:
    """LLM falso no pipeline da aplicação. Os limites pequenos deixam um
    documento de poucas páginas ir para o map-reduce."""
    llm = FakeLLM()
    runner.pipeline = SummaryPipeline(
        llm, PipelineConfig(direct_max_tokens=200, chunk_tokens=100)
    )
    return llm


@pytest.fixture
def make_document(db, user):
    async def make(
        pages: list[str] | None = None,
        *,
        name: str = "relatorio.pdf",
        owner=None,
        has_text: bool = True,
        text_chars: int | None = None,
    ) -> Document:
        pages = [TEXT] if pages is None else pages
        owner = owner or user
        document = Document(
            id=uuid4(),
            user_id=owner.id,
            original_name=name,
            storage_path="x/y.pdf",
            size_bytes=1000,
            sha256="0" * 64,
            page_count=len(pages),
            text_chars=sum(len(p) for p in pages) if text_chars is None else text_chars,
            has_text=has_text,
        )
        db.add(document)
        await db.flush()
        db.add(DocumentText(document_id=document.id, pages=pages))
        await db.commit()
        return document

    return make


async def add_summary(db, owner, status: str, *, is_child: bool = False) -> Summary:
    summary = Summary(
        user_id=owner.id,
        kind="single",
        status=status,
        model="Qwen/Qwen3.8-27B",
        prompt_version="v1",
        is_child=is_child,
    )
    db.add(summary)
    await db.commit()
    return summary


def create(api, *ids):
    return api.post("/api/summaries", json={"document_ids": [str(i) for i in ids]})


async def fetch(api, summary_id) -> dict:
    response = await api.get(f"/api/summaries/{summary_id}")
    assert response.status_code == 200
    return response.json()["summary"]


async def count(db, model, *where) -> int:
    return await db.scalar(select(func.count()).select_from(model).where(*where))


# --- ponta a ponta --------------------------------------------------------


async def test_resumo_direto_de_ponta_a_ponta(
    api, db, user, fake, runner, make_document
):
    document = await make_document()

    response = await create(api, document.id)

    assert response.status_code == 202
    created = response.json()["summary"]
    assert created["status"] == "pending"
    assert created["content"] is None
    assert created["kind"] == "single"
    assert created["is_child"] is False
    assert created["documents"] == [{"id": str(document.id), "name": "relatorio.pdf"}]

    await runner.wait_idle()
    done = await fetch(api, created["id"])
    assert done["status"] == "done"
    assert done["strategy"] == "direct"
    assert done["content"].startswith("## Visão geral")
    assert done["error"] is None
    assert done["llm_calls"] == 1
    assert done["prompt_tokens"] > 0 and done["completion_tokens"] > 0
    assert done["finished_at"] is not None and done["duration_ms"] is not None
    assert len(fake.calls_of("direct")) == 1
    assert 'nome="relatorio.pdf"' in fake.calls[0].user
    assert await count(db, LLMCall, LLMCall.user_id == user.id) == 1
    assert await count(db, SummaryRequest, SummaryRequest.user_id == user.id) == 1


async def test_documento_grande_vai_para_map_reduce(
    api, db, fake, runner, make_document
):
    document = await make_document([TEXT * 2, TEXT * 2, TEXT * 2])  # ~1.560 caracteres

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    done = await fetch(api, created["id"])
    maps = len(fake.calls_of("map"))
    assert done["status"] == "done"
    assert done["strategy"] == "map_reduce"
    assert maps >= 2
    assert len(fake.calls_of("reduce")) == 1
    assert done["llm_calls"] == maps + 1
    assert await count(db, LLMCall) == maps + 1


async def test_tarefa_nao_segura_o_resumo_enquanto_chama_o_llm(
    api, db, fake, runner, make_document
):
    """Com o LLM respondendo devagar, a linha do resumo continua livre: outra
    sessão lê e trava sem esperar (6.6.5, banco nas tarefas)."""
    fake.delay = 1.0
    document = await make_document()
    created = (await create(api, document.id)).json()["summary"]
    await asyncio.sleep(0.3)

    locked = await asyncio.wait_for(
        db.scalar(
            select(Summary.status)
            .where(Summary.id == UUID(created["id"]))
            .with_for_update(nowait=True)
        ),
        timeout=1,
    )
    await db.rollback()

    assert locked == "processing"
    await runner.wait_idle()


# --- falhas ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "code"),
    [(LLMUnavailable(), "llm_unavailable"), (LLMTimeout(), "llm_timeout")],
)
async def test_falha_do_llm_grava_failed_com_o_codigo(
    api, fake, runner, make_document, error, code
):
    fake.error = error
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    failed = await fetch(api, created["id"])
    assert failed["status"] == "failed"
    assert failed["content"] is None
    assert failed["error"]["code"] == code
    assert failed["finished_at"] is not None


async def test_timeout_da_tarefa_vira_llm_timeout(api, fake, runner, make_document):
    fake.delay = 5
    runner.job_timeout_s = 0.3
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await asyncio.wait_for(runner.wait_idle(), timeout=3)

    failed = await fetch(api, created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "llm_timeout"


async def test_erro_inesperado_vira_internal_error(api, fake, runner, make_document):
    fake.error = RuntimeError("bug")
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    failed = await fetch(api, created["id"])
    assert failed["error"]["code"] == "internal_error"


async def test_reduce_que_falha_guarda_as_chamadas_feitas_e_nao_o_parcial(
    api, db, fake, runner, make_document
):
    fake.error = lambda call: LLMUnavailable() if call.kind == "reduce" else None
    document = await make_document([TEXT * 2, TEXT * 2, TEXT * 2])

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    failed = await fetch(api, created["id"])
    maps = len(fake.calls_of("map"))
    assert failed["status"] == "failed"
    assert failed["content"] is None
    assert failed["llm_calls"] == maps
    assert await count(db, LLMCall) == maps


# --- validações, na ordem da 6.6.1 ----------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"document_ids": []},
        {"document_ids": "abc"},
        {"document_ids": ["nao-e-uuid"]},
        {"document_ids": [str(uuid4())] * 2},
        {"document_ids": [str(uuid4()) for _ in range(11)]},
    ],
    ids=["sem-campo", "vazio", "nao-lista", "uuid-malformado", "repetido", "11-ids"],
)
async def test_corpo_invalido_responde_422(api, body):
    response = await api.post("/api/summaries", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


async def test_documento_inexistente_ou_de_outro_usuario_responde_404(
    api, db, make_user, make_document
):
    other = await make_user("bia")
    foreign = await make_document(owner=other)

    for document_id in (uuid4(), foreign.id):
        response = await create(api, document_id)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "document_not_found"
    assert await count(db, Summary) == 0


async def test_documento_sem_texto_responde_422_com_o_nome(api, make_document):
    document = await make_document(["", ""], name="scan.pdf", has_text=False)

    response = await create(api, document.id)

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "document_without_text",
        "message": 'O documento "scan.pdf" não tem texto extraível para resumir.',
    }


async def test_documento_grande_demais_responde_422_com_o_nome(
    api, settings, make_document
):
    chars = settings.summary_doc_max_tokens * 3 + 1  # 1 token estimado acima
    document = await make_document(name="enorme.pdf", text_chars=chars)

    response = await create(api, document.id)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "document_too_large_for_summary"
    assert '"enorme.pdf"' in response.json()["error"]["message"]


async def test_documento_no_limite_de_tokens_e_aceito(
    api, settings, fake, runner, make_document
):
    chars = settings.summary_doc_max_tokens * 3
    document = await make_document(text_chars=chars)

    response = await create(api, document.id)

    assert response.status_code == 202
    await runner.wait_idle()


async def test_quarto_resumo_ativo_responde_429(api, db, user, fake, make_document):
    document = await make_document()
    for status in ("pending", "processing", "pending"):
        await add_summary(db, user, status)

    response = await create(api, document.id)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "too_many_jobs"


async def test_filhos_ativos_nao_contam_no_limite(
    api, db, user, fake, runner, make_document
):
    document = await make_document()
    for _ in range(5):
        await add_summary(db, user, "processing", is_child=True)

    response = await create(api, document.id)

    assert response.status_code == 202
    await runner.wait_idle()


async def test_validacao_de_documento_vem_antes_dos_limites(
    api, db, user, make_document
):
    document = await make_document(["", ""], name="scan.pdf", has_text=False)
    for _ in range(3):
        await add_summary(db, user, "pending")

    response = await create(api, document.id)

    assert response.json()["error"]["code"] == "document_without_text"


async def test_limite_diario_conta_24h_e_nao_volta_com_exclusao(
    api, db, user, clock, fake, runner, make_document, settings
):
    document = await make_document()
    db.add(SummaryRequest(user_id=user.id, created_at=clock() - timedelta(hours=25)))
    for _ in range(settings.summary_daily_limit - 1):
        db.add(SummaryRequest(user_id=user.id, created_at=clock() - timedelta(hours=1)))
    await db.commit()

    last = await create(api, document.id)  # o 50º das últimas 24 h passa
    await runner.wait_idle()
    deleted = await api.delete(f"/api/summaries/{last.json()['summary']['id']}")
    blocked = await create(api, document.id)

    assert last.status_code == 202
    assert deleted.status_code == 204
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "daily_limit_reached"


async def test_teto_global_de_tokens_responde_429(
    api, db, user, make_user, clock, settings, make_document
):
    document = await make_document()
    other = await make_user("bia")  # o teto é de todos os usuários
    db.add(
        LLMCall(
            user_id=other.id,
            prompt_tokens=settings.llm_daily_token_budget,
            completion_tokens=1,
            created_at=clock() - timedelta(hours=1),
        )
    )
    await db.commit()

    response = await create(api, document.id)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "service_budget_reached"


async def test_teto_de_tokens_so_conta_as_ultimas_24h(
    api, db, user, clock, settings, fake, runner, make_document
):
    document = await make_document()
    db.add(
        LLMCall(
            user_id=user.id,
            prompt_tokens=settings.llm_daily_token_budget * 2,
            completion_tokens=0,
            created_at=clock() - timedelta(hours=25),
        )
    )
    await db.commit()

    assert (await create(api, document.id)).status_code == 202
    await runner.wait_idle()


# --- listagem, detalhe e exclusão -----------------------------------------


async def test_listagem_do_mais_novo_ao_mais_antigo_e_filtro_por_documento(
    api, clock, fake, runner, make_document
):
    first, second = await make_document(), await make_document(name="b.pdf")
    ids = []
    for document in (first, second, first):
        ids.append((await create(api, document.id)).json()["summary"]["id"])
        await runner.wait_idle()
        clock.advance(seconds=1)

    everything = (await api.get("/api/summaries")).json()
    of_first = (
        await api.get("/api/summaries", params={"document_id": str(first.id)})
    ).json()
    page = (await api.get("/api/summaries", params={"limit": 1, "offset": 1})).json()

    assert everything["total"] == 3
    assert [s["id"] for s in everything["items"]] == ids[::-1]
    assert "content" not in everything["items"][0]
    assert of_first["total"] == 2
    assert [s["id"] for s in of_first["items"]] == [ids[2], ids[0]]
    assert [s["id"] for s in page["items"]] == [ids[1]]


@pytest.mark.parametrize(
    "params",
    [{"document_id": "abc"}, {"limit": 0}, {"limit": 101}, {"offset": -1}],
)
async def test_listagem_com_parametro_invalido_responde_422(api, params):
    response = await api.get("/api/summaries", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("status", ["pending", "processing"])
async def test_excluir_resumo_em_andamento_responde_409(api, db, user, status):
    summary = await add_summary(db, user, status)

    response = await api.delete(f"/api/summaries/{summary.id}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "summary_in_progress"


async def test_excluir_resumo_pronto_apaga_as_fontes(
    api, db, fake, runner, make_document
):
    document = await make_document()
    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    response = await api.delete(f"/api/summaries/{created['id']}")

    assert response.status_code == 204
    assert (await api.get(f"/api/summaries/{created['id']}")).status_code == 404
    assert await count(db, SummarySource) == 0
    assert await count(db, Document) == 1


# --- IDOR e IDs (T-SEC) ---------------------------------------------------


async def test_outro_usuario_recebe_404_em_get_e_delete(
    api, make_user, logged_client, fake, runner, make_document
):
    document = await make_document()
    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()
    intruder = await logged_client(await make_user("bia"))

    for method in ("GET", "DELETE"):
        response = await intruder.request(method, f"/api/summaries/{created['id']}")
        assert response.status_code == 404, method
        assert response.json()["error"]["code"] == "summary_not_found"
    assert (await intruder.get("/api/summaries")).json() == {"items": [], "total": 0}
    assert (await fetch(api, created["id"]))["status"] == "done"


@pytest.mark.parametrize("path", ["/api/summaries/abc", f"/api/summaries/{uuid4()}"])
async def test_id_malformado_ou_inexistente_responde_404(api, path):
    for method in ("GET", "DELETE"):
        response = await api.request(method, path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "summary_not_found"


async def test_sem_login_responde_401(client):
    assert (await client.get("/api/summaries")).status_code == 401
    assert (
        await client.post("/api/summaries", json={"document_ids": [str(uuid4())]})
    ).status_code == 401


# --- consolidado ------------------------------------------------------------


def named(call, name: str) -> bool:
    return f'nome="{name}"' in call.user


async def children_of(db, user) -> list[Summary]:
    return (
        await db.scalars(
            select(Summary)
            .where(Summary.user_id == user.id, Summary.is_child.is_(True))
            .order_by(Summary.created_at)
            .execution_options(populate_existing=True)
        )
    ).all()


async def test_multi_generates_children_and_consolidates(
    api, db, user, fake, runner, make_document
):
    documents = [await make_document(name=f"{n}.pdf") for n in "abc"]

    response = await create(api, *(d.id for d in documents))

    assert response.status_code == 202
    created = response.json()["summary"]
    assert created["kind"] == "multi"
    assert created["status"] == "pending"
    assert [d["name"] for d in created["documents"]] == ["a.pdf", "b.pdf", "c.pdf"]

    await runner.wait_idle()
    done = await fetch(api, created["id"])
    assert done["status"] == "done"
    assert done["strategy"] == "consolidated"
    assert done["is_child"] is False
    assert done["llm_calls"] == 1
    consolidated = fake.calls_of("consolidated")
    assert len(consolidated) == 1
    assert done["prompt_tokens"] > 0 and done["completion_tokens"] > 0
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        assert named(consolidated[0], name)
    assert len(fake.calls_of("direct")) == 3

    children = await children_of(db, user)
    assert len(children) == 3
    assert all(c.kind == "single" and c.status == "done" for c in children)
    assert all(c.llm_calls == 1 and c.content for c in children)
    assert await count(db, LLMCall, LLMCall.user_id == user.id) == 4
    assert await count(db, SummaryRequest, SummaryRequest.user_id == user.id) == 1

    listed = (await api.get("/api/summaries")).json()
    assert listed["total"] == 4
    assert sorted(item["is_child"] for item in listed["items"]) == [
        False,
        True,
        True,
        True,
    ]


async def test_multi_reuses_latest_done_single_with_same_model_and_version(
    api, db, user, fake, runner, make_document
):
    first, second = await make_document(name="a.pdf"), await make_document(name="b.pdf")
    await create(api, first.id)
    await runner.wait_idle()
    fake.text = lambda call: f"## Visão geral\nnovo {call.kind}\n"
    fake.calls.clear()

    created = (await create(api, first.id, second.id)).json()["summary"]
    await runner.wait_idle()

    done = await fetch(api, created["id"])
    assert done["status"] == "done"
    directs = fake.calls_of("direct")
    assert len(directs) == 1 and named(directs[0], "b.pdf")
    assert "Resumo falso (direct)" in fake.calls_of("consolidated")[0].user
    children = await children_of(db, user)
    assert len(children) == 1
    source = await db.get(SummarySource, (children[0].id, 0))
    assert source.document_id == second.id


async def test_multi_does_not_reuse_other_prompt_version_or_model(
    api, db, user, fake, runner, make_document
):
    first, second = await make_document(name="a.pdf"), await make_document(name="b.pdf")
    for version, model in (("v0", "Qwen/Qwen3.8-27B"), ("v1", "outro/modelo")):
        old = Summary(
            user_id=user.id,
            kind="single",
            status="done",
            content="## Visão geral\nantigo",
            model=model,
            prompt_version=version,
        )
        db.add(old)
        await db.flush()
        db.add(
            SummarySource(
                summary_id=old.id,
                position=0,
                document_id=first.id,
                document_name="a.pdf",
            )
        )
    await db.commit()

    created = (await create(api, first.id, second.id)).json()["summary"]
    await runner.wait_idle()

    assert (await fetch(api, created["id"]))["status"] == "done"
    assert len(fake.calls_of("direct")) == 2
    assert "antigo" not in fake.calls_of("consolidated")[0].user
    assert len(await children_of(db, user)) == 2


async def test_multi_children_do_not_count_in_active_or_daily_limits(
    api, db, user, settings, fake, runner, make_document
):
    fake.delay = 0.5
    busy = await make_document(name="ocupado.pdf")
    assert (await create(api, busy.id)).status_code == 202
    documents = [await make_document(name=f"{i}.pdf") for i in range(10)]

    response = await create(api, *(d.id for d in documents))
    await asyncio.sleep(0.1)
    extra = await create(api, busy.id)

    assert response.status_code == 202
    assert extra.status_code == 202
    children = await children_of(db, user)
    assert len(children) == 10
    assert all(c.status == "processing" for c in children)
    assert await count(db, SummaryRequest, SummaryRequest.user_id == user.id) == 3
    await runner.wait_idle()
    assert (await fetch(api, response.json()["summary"]["id"]))["status"] == "done"


async def test_multi_fails_with_first_child_error_and_keeps_other_children(
    api, db, user, fake, runner, make_document
):
    fake.error = lambda call: (
        LLMUnavailable() if call.kind == "direct" and named(call, "b.pdf") else None
    )
    documents = [await make_document(name=f"{n}.pdf") for n in "abc"]

    created = (await create(api, *(d.id for d in documents))).json()["summary"]
    await runner.wait_idle()

    failed = await fetch(api, created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "llm_unavailable"
    assert failed["content"] is None
    assert failed["llm_calls"] == 0
    assert fake.calls_of("consolidated") == []
    children = {
        (await db.get(SummarySource, (c.id, 0))).document_name: c
        for c in await children_of(db, user)
    }
    assert children["a.pdf"].status == "done"
    assert children["c.pdf"].status == "done"
    assert children["b.pdf"].status == "failed"
    assert children["b.pdf"].error_code == "llm_unavailable"


async def test_multi_timeout_cancels_children_without_leaving_processing(
    api, db, user, fake, runner, make_document
):
    fake.delay = lambda call: 5 if named(call, "b.pdf") else 0
    runner.job_timeout_s = 0.5
    documents = [await make_document(name=f"{n}.pdf") for n in "ab"]

    created = (await create(api, *(d.id for d in documents))).json()["summary"]
    await asyncio.wait_for(runner.wait_idle(), timeout=3)

    failed = await fetch(api, created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "llm_timeout"
    statuses = {c.status: c for c in await children_of(db, user)}
    assert set(statuses) == {"done", "failed"}
    assert statuses["failed"].error_code == "llm_timeout"
    assert fake.in_flight == 0


async def test_multi_consolidated_call_failure_keeps_children(
    api, db, user, fake, runner, make_document
):
    fake.error = lambda call: LLMTimeout() if call.kind == "consolidated" else None
    documents = [await make_document(name=f"{n}.pdf") for n in "ab"]

    created = (await create(api, *(d.id for d in documents))).json()["summary"]
    await runner.wait_idle()

    failed = await fetch(api, created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "llm_timeout"
    assert failed["llm_calls"] == 0
    assert all(c.status == "done" for c in await children_of(db, user))


async def test_multi_with_repeated_names_numbers_them(api, fake, runner, make_document):
    documents = [await make_document(name="igual.pdf") for _ in range(3)]

    created = (await create(api, *(d.id for d in documents))).json()["summary"]
    await runner.wait_idle()

    assert (await fetch(api, created["id"]))["status"] == "done"
    user_prompt = fake.calls_of("consolidated")[0].user
    for name in ("igual.pdf", "igual.pdf (2)", "igual.pdf (3)"):
        assert f'nome="{name}"' in user_prompt


async def test_multi_validates_every_document(api, make_document):
    good = await make_document(name="a.pdf")
    empty = await make_document(name="vazio.pdf", has_text=False)

    response = await create(api, good.id, empty.id)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "document_without_text"
    assert "vazio.pdf" in response.json()["error"]["message"]


async def test_multi_with_missing_source_fails_without_creating_children(
    db, user, fake, runner, make_document
):
    present = await make_document(name="a.pdf")
    multi = Summary(
        user_id=user.id,
        kind="multi",
        status="pending",
        model="Qwen/Qwen3.8-27B",
        prompt_version="v1",
    )
    db.add(multi)
    await db.flush()
    db.add_all(
        [
            SummarySource(
                summary_id=multi.id,
                position=0,
                document_id=present.id,
                document_name="a.pdf",
            ),
            SummarySource(
                summary_id=multi.id,
                position=1,
                document_id=None,
                document_name="apagado.pdf",
            ),
        ]
    )
    await db.commit()
    multi_id = multi.id

    runner.schedule(multi_id)
    await runner.wait_idle()

    stored = await db.scalar(
        select(Summary)
        .where(Summary.id == multi_id)
        .execution_options(populate_existing=True)
    )
    assert stored.status == "failed"
    assert stored.error_code == "internal_error"
    assert await children_of(db, user) == []
    assert fake.calls == []


async def test_document_used_by_active_child_cannot_be_deleted(
    api, fake, runner, make_document
):
    fake.delay = 1
    documents = [await make_document(name=f"{n}.pdf") for n in "ab"]
    await create(api, *(d.id for d in documents))
    await asyncio.sleep(0.2)

    response = await api.delete(f"/api/documents/{documents[0].id}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "document_in_use"
    await runner.wait_idle()


# --- startup e shutdown ---------------------------------------------------


async def test_startup_marca_resumos_presos_como_interrupted(
    db, engine, settings, clock, user
):
    pending = await add_summary(db, user, "pending")
    processing = await add_summary(db, user, "processing")
    done = await add_summary(db, user, "done")
    stuck_ids, done_id = (pending.id, processing.id), done.id

    app = create_app(settings, engine=engine, clock=clock)
    async with app.router.lifespan_context(app):
        # Ainda antes do shutdown, que também marcaria os presos.
        result = await db.execute(
            select(
                Summary.id, Summary.status, Summary.error_code, Summary.finished_at
            ).where(Summary.id.in_([*stuck_ids, done_id]))
        )
        rows = {row.id: row for row in result}
        await db.rollback()

    for summary_id in stuck_ids:
        assert rows[summary_id].status == "failed"
        assert rows[summary_id].error_code == "interrupted"
        assert rows[summary_id].finished_at is not None
    assert rows[done_id].status == "done"


async def test_shutdown_cancela_a_tarefa_e_grava_interrupted_com_contadores(
    db, engine, settings, clock, user, logged_client, make_document
):
    """Os maps terminam, o reduce fica pendurado e o servidor desliga: a
    task é cancelada (não espera o LLM) e o resumo guarda as chamadas feitas."""
    document = await make_document([TEXT * 2, TEXT * 2, TEXT * 2])
    llm = FakeLLM(delay=lambda call: 30 if call.kind == "reduce" else 0)
    app = create_app(settings, engine=engine, clock=clock)
    async with asyncio.timeout(10):  # sem o cancel, o shutdown esperaria 30 s
        async with app.router.lifespan_context(app):
            runner = app.state.summary_runner
            runner.pipeline = SummaryPipeline(
                llm, PipelineConfig(direct_max_tokens=200, chunk_tokens=100)
            )
            async with http_client(app) as anonymous:
                anonymous.cookies = (await logged_client(user)).cookies
                created = (await create(anonymous, document.id)).json()["summary"]
                for _ in range(100):
                    if llm.calls_of("reduce"):
                        break
                    await asyncio.sleep(0.05)
                maps = len(llm.calls_of("map"))
                assert maps >= 2 and llm.in_flight == 1

    assert llm.in_flight == 0
    assert runner.running == 0
    summary = await db.scalar(
        select(Summary)
        .where(Summary.id == UUID(created["id"]))
        .execution_options(populate_existing=True)
    )
    assert summary.status == "failed"
    assert summary.error_code == "interrupted"
    assert summary.llm_calls == maps
    assert summary.content is None


async def test_shutdown_during_multi_marks_children_and_multi_interrupted(
    db, engine, settings, clock, user, logged_client, make_document
):
    documents = [await make_document(name=f"{n}.pdf") for n in "ab"]
    llm = FakeLLM(delay=lambda call: 30 if named(call, "b.pdf") else 0)
    app = create_app(settings, engine=engine, clock=clock)
    async with asyncio.timeout(10):
        async with app.router.lifespan_context(app):
            runner = app.state.summary_runner
            runner.pipeline = SummaryPipeline(llm, PipelineConfig())
            async with http_client(app) as anonymous:
                anonymous.cookies = (await logged_client(user)).cookies
                created = (await create(anonymous, *(d.id for d in documents))).json()[
                    "summary"
                ]
                for _ in range(100):
                    if llm.in_flight == 1 and len(llm.calls) == 2:
                        break
                    await asyncio.sleep(0.05)
                assert llm.in_flight == 1

    assert llm.in_flight == 0
    assert runner.running == 0
    multi = await db.scalar(
        select(Summary)
        .where(Summary.id == UUID(created["id"]))
        .execution_options(populate_existing=True)
    )
    assert multi.status == "failed"
    assert multi.error_code == "interrupted"
    statuses = sorted((c.status, c.error_code) for c in await children_of(db, user))
    assert statuses == [("done", None), ("failed", "interrupted")]


async def test_api_starts_without_llm_key_and_summary_fails_as_unavailable(
    engine, settings, clock, user, logged_client, make_document, caplog
):
    document = await make_document()
    app = create_app(
        settings.model_copy(update={"llm_api_key": ""}), engine=engine, clock=clock
    )
    async with app.router.lifespan_context(app), http_client(app) as anonymous:
        health = await anonymous.get("/api/health")
        anonymous.cookies = (await logged_client(user)).cookies
        created = (await create(anonymous, document.id)).json()["summary"]
        await app.state.summary_runner.wait_idle()
        failed = await fetch(anonymous, created["id"])

    assert health.status_code == 200
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "llm_unavailable"
    assert failed["content"] is None
    assert "llm_api_key_missing" in caplog.text


# --- robustez da tarefa ---------------------------------------------------


async def test_duration_ms_conta_desde_o_pedido(
    api, clock, fake, runner, make_document
):
    def slow_text(call):
        clock.advance(seconds=5)
        return "## Visão geral\nok"

    fake.text = slow_text
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    assert (await fetch(api, created["id"]))["duration_ms"] == 5000


async def test_nul_na_saida_do_modelo_e_removido(api, fake, runner, make_document):
    fake.text = "## Visão geral\nantes\x00depois"
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    done = await fetch(api, created["id"])
    assert done["status"] == "done"
    assert done["content"] == "## Visão geral\nantesdepois"


@pytest.mark.parametrize("stage", ["_start", "_finish"])
async def test_falha_de_banco_na_tarefa_nao_deixa_resumo_preso(
    api, fake, runner, make_document, monkeypatch, caplog, stage
):
    async def broken(*args, **kwargs):
        raise RuntimeError("texto secreto do resumo")

    monkeypatch.setattr(runner, stage, broken)
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    failed = await fetch(api, created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "internal_error"
    assert "texto secreto" not in caplog.text
    assert "summary_task_error" in caplog.text


async def test_timeout_que_nao_e_o_da_tarefa_vira_internal_error(
    api, fake, runner, make_document
):
    fake.error = TimeoutError()
    document = await make_document()

    created = (await create(api, document.id)).json()["summary"]
    await runner.wait_idle()

    assert (await fetch(api, created["id"]))["error"]["code"] == "internal_error"


async def test_pedidos_em_paralelo_respeitam_o_limite_de_ativos(
    api, settings, fake, runner, make_document
):
    fake.delay = 1
    documents = [await make_document(name=f"{i}.pdf") for i in range(10)]

    responses = await asyncio.gather(*(create(api, d.id) for d in documents))

    statuses = sorted(r.status_code for r in responses)
    assert statuses.count(202) == settings.summary_max_active_per_user
    assert statuses.count(429) == 10 - settings.summary_max_active_per_user
    await runner.wait_idle()
