"""GET /api/dashboard (spec, seções 6.8 e 7.6; T-DASH em 11.1).

Documentos e resumos são gravados direto no banco: o teste não depende das
rotas de upload e de resumo (#67 e #68).
"""

from datetime import timedelta
from uuid import uuid4

import pytest

from app.db.models import Document, Summary, SummarySource

QUOTA = 500 * 1024 * 1024


@pytest.fixture
def add_document(db, clock):
    async def add(user, name="doc.pdf", size=1000, minutes_ago=0) -> Document:
        document = Document(
            user_id=user.id,
            original_name=name,
            storage_path=f"{user.id}/{uuid4()}.pdf",
            size_bytes=size,
            sha256="0" * 64,
            page_count=3,
            text_chars=4000,
            has_text=True,
            created_at=clock() - timedelta(minutes=minutes_ago),
        )
        db.add(document)
        await db.commit()
        return document

    return add


@pytest.fixture
def add_summary(db, clock):
    async def add(
        user, documents, status="done", minutes_ago=0, is_child=False, names=None
    ) -> Summary:
        summary = Summary(
            user_id=user.id,
            kind="single" if len(documents) == 1 else "multi",
            status=status,
            content="## Visão geral\\nTexto." if status == "done" else None,
            error_code="llm_timeout" if status == "failed" else None,
            model="Qwen/Qwen3.8-27B",
            prompt_version="v1",
            strategy="direct" if status == "done" else None,
            created_at=clock() - timedelta(minutes=minutes_ago),
            is_child=is_child,
        )
        db.add(summary)
        await db.flush()
        for position, document in enumerate(documents):
            db.add(
                SummarySource(
                    summary_id=summary.id,
                    position=position,
                    document_id=document.id if document else None,
                    document_name=(names or {}).get(position)
                    or (document.original_name if document else "removido.pdf"),
                )
            )
        await db.commit()
        return summary

    return add


async def get_dashboard(client) -> dict:
    response = await client.get("/api/dashboard")
    assert response.status_code == 200
    return response.json()


async def test_conta_nova_tem_tudo_zerado(make_user, logged_client):
    user = await make_user("maria", full_name="Maria Eduarda")

    body = await get_dashboard(await logged_client(user))

    assert body == {
        "user": {"full_name": "Maria Eduarda", "username": "maria", "avatar_url": None},
        "stats": {
            "documents": 0,
            "summaries_done": 0,
            "storage_used_bytes": 0,
            "storage_quota_bytes": QUOTA,
        },
        "recent_documents": [],
        "recent_summaries": [],
    }


async def test_contadores(make_user, logged_client, add_document, add_summary):
    user = await make_user()
    a = await add_document(user, "a.pdf", size=1_000)
    b = await add_document(user, "b.pdf", size=2_500_000)
    c = await add_document(user, "c.pdf", size=48_211_331)
    await add_summary(user, [a], status="done")
    await add_summary(user, [b], status="done", is_child=True)  # filho conta
    await add_summary(user, [a, b], status="done")
    await add_summary(user, [c], status="failed")
    await add_summary(user, [c], status="processing")
    await add_summary(user, [c], status="pending")

    stats = (await get_dashboard(await logged_client(user)))["stats"]

    assert stats == {
        "documents": 3,
        "summaries_done": 3,
        "storage_used_bytes": 1_000 + 2_500_000 + 48_211_331,
        "storage_quota_bytes": QUOTA,
    }


async def test_cinco_documentos_mais_recentes_do_mais_novo_ao_mais_antigo(
    make_user, logged_client, add_document
):
    user = await make_user()
    for i in range(7):
        await add_document(user, f"doc-{i}.pdf", minutes_ago=i)

    body = await get_dashboard(await logged_client(user))

    assert [d["name"] for d in body["recent_documents"]] == [
        "doc-0.pdf", "doc-1.pdf", "doc-2.pdf", "doc-3.pdf", "doc-4.pdf",
    ]
    assert body["stats"]["documents"] == 7


async def test_documento_traz_quantos_resumos_o_usam(
    make_user, logged_client, add_document, add_summary
):
    user = await make_user()
    usado = await add_document(user, "usado.pdf", size=4_821_331, minutes_ago=1)
    outro = await add_document(user, "outro.pdf", minutes_ago=2)
    await add_document(user, "novo.pdf", minutes_ago=0)
    await add_summary(user, [usado])
    await add_summary(user, [usado, outro])
    await add_summary(user, [usado], status="failed")

    documents = (await get_dashboard(await logged_client(user)))["recent_documents"]

    by_name = {d["name"]: d for d in documents}
    assert by_name["usado.pdf"]["summary_count"] == 3
    assert by_name["outro.pdf"]["summary_count"] == 1
    assert by_name["novo.pdf"]["summary_count"] == 0
    assert set(by_name["usado.pdf"]) == {
        "id", "name", "size_bytes", "page_count", "has_text", "created_at", "summary_count",
    }
    assert by_name["usado.pdf"]["size_bytes"] == 4_821_331


async def test_cinco_resumos_mais_recentes_sem_content(
    make_user, logged_client, add_document, add_summary
):
    user = await make_user()
    document = await add_document(user)
    created = [await add_summary(user, [document], minutes_ago=i) for i in range(7)]

    summaries = (await get_dashboard(await logged_client(user)))["recent_summaries"]

    assert [s["id"] for s in summaries] == [str(s.id) for s in created[:5]]
    assert all("content" not in s for s in summaries)
    assert summaries[0]["status"] == "done"
    assert summaries[0]["model"] == "Qwen/Qwen3.8-27B"


async def test_resumo_traz_os_documentos_na_ordem_e_o_removido(
    make_user, logged_client, add_document, add_summary
):
    user = await make_user()
    primeiro = await add_document(user, "relatorio.pdf")
    segundo = await add_document(user, "artigo.pdf")
    await add_summary(user, [segundo, None, primeiro], names={1: "contrato-antigo.pdf"})

    summary = (await get_dashboard(await logged_client(user)))["recent_summaries"][0]

    assert summary["kind"] == "multi"
    assert summary["documents"] == [
        {"id": str(segundo.id), "name": "artigo.pdf"},
        {"id": None, "name": "contrato-antigo.pdf"},
        {"id": str(primeiro.id), "name": "relatorio.pdf"},
    ]


async def test_resumo_com_falha_traz_o_erro(
    make_user, logged_client, add_document, add_summary
):
    user = await make_user()
    await add_summary(user, [await add_document(user)], status="failed")

    summary = (await get_dashboard(await logged_client(user)))["recent_summaries"][0]

    assert summary["error"] == {
        "code": "llm_timeout",
        "message": "O modelo demorou demais para responder. Tente gerar de novo.",
    }


async def test_nenhum_dado_de_outro_usuario(
    make_user, logged_client, add_document, add_summary
):
    maria = await make_user("maria")
    ana = await make_user("ana")
    doc_maria = await add_document(maria, "da-maria.pdf", size=100)
    doc_ana = await add_document(ana, "da-ana.pdf", size=999_999, minutes_ago=-5)
    await add_summary(maria, [doc_maria])
    await add_summary(ana, [doc_ana], minutes_ago=-5)
    await add_summary(ana, [doc_ana], minutes_ago=-6)

    body = await get_dashboard(await logged_client(maria))

    assert body["stats"]["documents"] == 1
    assert body["stats"]["summaries_done"] == 1
    assert body["stats"]["storage_used_bytes"] == 100
    assert [d["name"] for d in body["recent_documents"]] == ["da-maria.pdf"]
    assert [s["documents"][0]["name"] for s in body["recent_summaries"]] == ["da-maria.pdf"]
    assert "da-ana" not in str(body)


async def test_perfil_resumido_com_foto(make_user, logged_client, clock):
    user = await make_user("maria", avatar_path="avatars/x.webp", updated_at=clock())

    body = await get_dashboard(await logged_client(user))

    assert body["user"]["avatar_url"] == f"/api/users/me/avatar?v={int(clock().timestamp())}"


async def test_empate_no_horario_tem_ordem_estavel(make_user, logged_client, add_document):
    user = await make_user()
    for i in range(6):
        await add_document(user, f"mesmo-horario-{i}.pdf")

    client = await logged_client(user)
    first = [d["id"] for d in (await get_dashboard(client))["recent_documents"]]
    second = [d["id"] for d in (await get_dashboard(client))["recent_documents"]]

    assert first == second
    assert first == sorted(first, reverse=True)  # desempate pelo id, decrescente


async def test_dashboard_exige_sessao(client):
    response = await client.get("/api/dashboard")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
