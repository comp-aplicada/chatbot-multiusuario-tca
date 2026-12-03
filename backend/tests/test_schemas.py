"""Objetos do contrato (spec, seção 7): o que as rotas devolvem."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.db.models import Document, Summary, SummarySource, User
from app.schemas import (
    DocumentOut,
    SummaryDetailOut,
    SummaryOut,
    UserOut,
    to_iso_utc,
)

QUANDO = datetime(2026, 12, 1, 14, 6, 0, 123456, tzinfo=timezone.utc)


def _user(**fields) -> User:
    values = dict(
        id=uuid4(),
        full_name="Maria Eduarda Farias Gomes",
        username="mariaeduarda",
        email="maria@exemplo.com",
        password_hash="hash",
        bio=None,
        avatar_path=None,
        created_at=QUANDO,
        updated_at=QUANDO,
    )
    return User(**{**values, **fields})


def _summary(**fields) -> Summary:
    values = dict(
        id=uuid4(),
        user_id=uuid4(),
        kind="multi",
        status="done",
        content="## Visão geral\nTexto.",
        error_code=None,
        model="Qwen/Qwen3.8-27B",
        prompt_version="v1",
        strategy="consolidated",
        llm_calls=1,
        prompt_tokens=2410,
        completion_tokens=702,
        created_at=QUANDO,
        finished_at=QUANDO + timedelta(seconds=14.21),
        duration_ms=14210,
        is_child=False,
    )
    return Summary(**{**values, **fields})


def test_datas_saem_em_utc_com_z_e_sem_fracao():
    brasilia = timezone(timedelta(hours=-3))

    assert to_iso_utc(QUANDO) == "2026-12-01T14:06:00Z"
    assert to_iso_utc(datetime(2026, 12, 1, 11, 6, tzinfo=brasilia)) == "2026-12-01T14:06:00Z"


def test_usuario_no_formato_7_2():
    user = _user()

    body = UserOut.from_model(user).model_dump(mode="json")

    assert body == {
        "id": str(user.id),
        "full_name": "Maria Eduarda Farias Gomes",
        "username": "mariaeduarda",
        "email": "maria@exemplo.com",
        "bio": None,
        "avatar_url": None,
        "created_at": "2026-12-01T14:06:00Z",
    }


def test_avatar_url_leva_o_updated_at_em_epoch():
    user = _user(avatar_path="avatars/x.webp", updated_at=QUANDO)

    url = UserOut.from_model(user).avatar_url

    assert url == f"/api/users/me/avatar?v={int(QUANDO.timestamp())}"


def test_documento_no_formato_7_4():
    document = Document(
        id=uuid4(),
        user_id=uuid4(),
        original_name="relatorio-anual-2025.pdf",
        storage_path="x/y.pdf",
        size_bytes=4_821_331,
        sha256="0" * 64,
        page_count=42,
        text_chars=90_000,
        has_text=True,
        created_at=QUANDO,
    )

    body = DocumentOut.from_model(document, summary_count=2).model_dump(mode="json")

    assert body == {
        "id": str(document.id),
        "name": "relatorio-anual-2025.pdf",
        "size_bytes": 4_821_331,
        "page_count": 42,
        "has_text": True,
        "created_at": "2026-12-01T14:06:00Z",
        "summary_count": 2,
    }


def test_resumo_no_formato_7_5_com_fontes_na_ordem_e_documento_removido():
    summary = _summary()
    doc_id = uuid4()
    sources = [
        SummarySource(summary_id=summary.id, position=1, document_id=None, document_name="contrato-antigo.pdf"),
        SummarySource(summary_id=summary.id, position=0, document_id=doc_id, document_name="relatorio-anual-2025.pdf"),
    ]

    body = SummaryDetailOut.from_model(summary, sources).model_dump(mode="json")

    assert body == {
        "id": str(summary.id),
        "kind": "multi",
        "status": "done",
        "documents": [
            {"id": str(doc_id), "name": "relatorio-anual-2025.pdf"},
            {"id": None, "name": "contrato-antigo.pdf"},
        ],
        "content": "## Visão geral\nTexto.",
        "error": None,
        "strategy": "consolidated",
        "model": "Qwen/Qwen3.8-27B",
        "llm_calls": 1,
        "prompt_tokens": 2410,
        "completion_tokens": 702,
        "created_at": "2026-12-01T14:06:00Z",
        "finished_at": "2026-12-01T14:06:14Z",
        "duration_ms": 14210,
        "is_child": False,
    }


def test_resumo_da_listagem_nao_tem_content():
    body = SummaryOut.from_model(_summary(), []).model_dump(mode="json")

    assert "content" not in body


@pytest.mark.parametrize("status", ["pending", "processing", "failed"])
def test_content_so_vem_quando_done(status):
    summary = _summary(status=status, error_code="llm_timeout" if status == "failed" else None)

    assert SummaryDetailOut.from_model(summary, []).content is None


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("llm_timeout", "O modelo demorou demais para responder. Tente gerar de novo."),
        ("llm_unavailable", "O modelo está indisponível no momento. Tente gerar de novo."),
        ("interrupted", "A geração foi interrompida. Tente gerar de novo."),
        ("internal_error", "Erro interno ao gerar o resumo."),
    ],
)
def test_resumo_failed_traz_o_erro_da_tabela_7_10(code, message):
    summary = _summary(status="failed", content=None, error_code=code)

    error = SummaryOut.from_model(summary, []).error

    assert error is not None
    assert (error.code, error.message) == (code, message)


def test_failed_com_codigo_desconhecido_vira_internal_error():
    summary = _summary(status="failed", content=None, error_code="algo_novo")

    error = SummaryOut.from_model(summary, []).error

    assert error.message == "Erro interno ao gerar o resumo."


def test_resumo_em_andamento_nao_tem_erro_nem_fim():
    summary = _summary(status="processing", content=None, strategy=None, finished_at=None, duration_ms=None)

    body = SummaryOut.from_model(summary, []).model_dump(mode="json")

    assert body["error"] is None
    assert body["finished_at"] is None
    assert body["duration_ms"] is None


def test_resumo_filho_sai_com_is_child():
    summary = _summary(kind="single", is_child=True)

    body = SummaryOut.from_model(summary, []).model_dump(mode="json")

    assert body["is_child"] is True
