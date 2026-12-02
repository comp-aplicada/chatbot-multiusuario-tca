"""Rotas de documentos (spec, seções 6.5 e 7.4; T-DOC e T-SEC em 11.1).

Usam o Postgres de teste e o extrator real (subprocesso com PyMuPDF). Os casos
que dependem de tempo ou de falha do subprocesso trocam o extrator da
aplicação por um com comando de teste.
"""

import asyncio
import hashlib
import stat
import sys
import textwrap
import time
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy import text as sql

from app.db.models import Document, DocumentText, Summary, SummarySource
from app.documents.extraction import ExtractedText, ExtractLimits, PdfExtractor
from app.documents.routes import escape_like, save_upload_or_discard
from app.documents.storage import DocumentStorage, sanitize_name

LOREM = (
    "Relatório anual da equipe. O texto tem frases comuns em português para "
    "passar com folga do mínimo de caracteres que marca o PDF como tendo texto. "
)


def pdf_bytes(pages: list[str], **save_kwargs) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(page.rect + (50, 50, -50, -50), text, fontsize=9)
    data = doc.tobytes(**save_kwargs)
    doc.close()
    return data


def image_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 32, 32), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    page.insert_image(pymupdf.Rect(72, 72, 272, 272), pixmap=pix)
    data = doc.tobytes()
    doc.close()
    return data


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def upload(client, content: bytes, name: str = "relatorio.pdf", ctype=None):
    return client.post(
        "/api/documents",
        files={"file": (name, content, ctype or "application/pdf")},
    )


def files_under(path: Path) -> list[Path]:
    return [p for p in path.rglob("*") if p.is_file()]


def fake_extractor(tmp_path: Path, body: str, **limits) -> PdfExtractor:
    script = tmp_path / "fake_extract.py"
    script.write_text(
        "import json, os, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    return PdfExtractor(
        ExtractLimits(**{"timeout_s": 5, **limits}),
        command=[sys.executable, str(script)],
    )


class FixedExtractor:
    """Extrator que devolve um resultado pronto, sem subprocesso."""

    def __init__(self, pages: list[str]) -> None:
        self.pages = pages

    async def extract(self, path) -> ExtractedText:
        chars = sum(len(p) for p in self.pages)
        return ExtractedText(len(self.pages), self.pages, chars, chars >= 100, 1)


@pytest.fixture
async def user(make_user):
    return await make_user("ana")


@pytest.fixture
async def api(logged_client, user):
    return await logged_client(user)


@pytest.fixture
def storage(app) -> DocumentStorage:
    return app.state.document_storage


def set_settings(app, **changes) -> None:
    app.state.settings = app.state.settings.model_copy(update=changes)


async def add_summary(db, user, document: Document, status: str) -> Summary:
    summary = Summary(
        user_id=user.id,
        kind="single",
        status=status,
        model="Qwen/Qwen3.8-27B",
        prompt_version="v1",
    )
    db.add(summary)
    await db.flush()
    db.add(
        SummarySource(
            summary_id=summary.id,
            position=0,
            document_id=document.id,
            document_name=document.original_name,
        )
    )
    await db.commit()
    return summary


# --- upload ---------------------------------------------------------------


async def test_upload_valido_grava_arquivo_0600_e_texto_por_pagina(
    api, db, user, storage
):
    content = pdf_bytes(["Primeira página. " + LOREM, "Segunda página."])

    response = await upload(api, content)

    assert response.status_code == 201
    body = response.json()["document"]
    assert body["name"] == "relatorio.pdf"
    assert body["size_bytes"] == len(content)
    assert body["page_count"] == 2
    assert body["has_text"] is True
    assert body["summary_count"] == 0
    assert body["created_at"].endswith("Z")

    document = await db.get(Document, UUID(body["id"]))
    assert document.user_id == user.id
    assert document.sha256 == hashlib.sha256(content).hexdigest()
    assert document.storage_path == f"{user.id}/{document.id}.pdf"
    path = storage.absolute(document.storage_path)
    assert path.read_bytes() == content
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    text = await db.get(DocumentText, document.id)
    assert text.pages[0].startswith("Primeira página.")
    assert text.pages[1] == "Segunda página."
    assert document.text_chars == sum(len(p) for p in text.pages)
    assert files_under(storage.tmp_dir) == []


async def test_upload_acima_do_limite_responde_413_sem_sobrar_arquivo(api, storage):
    content = b"%PDF-" + b"0" * (50 * 1024 * 1024 + 1 - 5)  # 50 MiB + 1 byte

    response = await upload(api, content)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert files_under(storage.tmp_dir) == []
    assert files_under(storage.pdf_dir) == []


async def test_upload_no_limite_exato_nao_e_413(api, app):
    content = pdf_bytes([LOREM])
    set_settings(app, upload_max_bytes=len(content))

    response = await upload(api, content)

    assert response.status_code == 201


async def test_cota_estourada_responde_409(api, app, storage):
    first = pdf_bytes([LOREM])
    second = pdf_bytes([LOREM + "outro"])
    set_settings(app, user_quota_bytes=len(first) + len(second) - 1)
    assert (await upload(api, first)).status_code == 201

    response = await upload(api, second)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "quota_exceeded"
    assert len(files_under(storage.pdf_dir)) == 1
    assert files_under(storage.tmp_dir) == []


async def test_cota_nao_conta_documentos_de_outro_usuario(
    api, app, make_user, logged_client
):
    content = pdf_bytes([LOREM])
    set_settings(app, user_quota_bytes=len(content))
    other = await logged_client(await make_user("bia"))
    assert (await upload(other, content)).status_code == 201

    assert (await upload(api, content)).status_code == 201


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("foto.pdf", PNG),  # PNG renomeado (T-SEC)
        ("relatorio.txt", None),  # PDF de verdade, mas sem .pdf no nome
        ("vazio.pdf", b""),
    ],
    ids=["png-renomeado", "sem-extensao-pdf", "vazio"],
)
async def test_arquivo_que_nao_e_pdf_responde_415(api, storage, name, content):
    content = pdf_bytes([LOREM]) if content is None else content

    response = await upload(api, content, name=name)

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_file"
    assert files_under(storage.tmp_dir) == []
    assert files_under(storage.pdf_dir) == []


async def test_extensao_em_maiusculas_e_aceita(api):
    response = await upload(api, pdf_bytes([LOREM]), name="ATA.PDF")

    assert response.status_code == 201
    assert response.json()["document"]["name"] == "ATA.PDF"


async def test_pdf_protegido_por_senha_responde_pdf_encrypted(api, storage):
    content = pdf_bytes(
        [LOREM],
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="usuario",
        owner_pw="dono",
    )

    response = await upload(api, content)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "pdf_encrypted"
    assert files_under(storage.pdf_dir) == []


async def test_pdf_corrompido_responde_pdf_invalid(api, storage):
    content = b"%PDF-1.7\n" + b"lixo que nao e pdf " * 100

    response = await upload(api, content)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "pdf_invalid"
    assert files_under(storage.tmp_dir) == []
    assert files_under(storage.pdf_dir) == []


async def test_extracao_lenta_vira_pdf_invalid_dentro_do_timeout(
    api, app, tmp_path, storage
):
    app.state.pdf_extractor = fake_extractor(
        tmp_path, "time.sleep(30)\n", timeout_s=0.5
    )

    started = asyncio.get_running_loop().time()
    response = await upload(api, pdf_bytes([LOREM]))
    elapsed = asyncio.get_running_loop().time() - started

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "pdf_invalid"
    assert elapsed < 5
    assert files_under(storage.tmp_dir) == []


async def test_fila_da_extracao_cheia_responde_503_sem_temporario(
    api, app, tmp_path, storage
):
    app.state.pdf_extractor = fake_extractor(
        tmp_path, "time.sleep(2)\nsys.exit(1)\n", max_concurrency=1, queue_timeout_s=0.2
    )
    content = pdf_bytes([LOREM])
    first = asyncio.create_task(upload(api, content))
    for _ in range(100):  # espera o primeiro pegar o semáforo
        if app.state.pdf_extractor._semaphore.locked():
            break
        await asyncio.sleep(0.05)

    response = await upload(api, content)
    await first

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "server_busy"
    assert files_under(storage.tmp_dir) == []


async def test_pdf_so_com_imagem_e_aceito_sem_texto(api):
    response = await upload(api, image_pdf_bytes())

    assert response.status_code == 201
    assert response.json()["document"]["has_text"] is False


async def test_texto_com_nul_e_gravado_sem_nul(api, db):
    content = pdf_bytes(["antes\x00meio\x01depois " + LOREM])

    response = await upload(api, content)

    assert response.status_code == 201
    text = await db.get(DocumentText, UUID(response.json()["document"]["id"]))
    assert "\x00" not in text.pages[0]
    assert text.pages[0].startswith("antesmeiodepois")


async def test_texto_acima_do_teto_grava_o_total_real(api, app, db):
    content = pdf_bytes([LOREM * 3, LOREM * 3])
    whole = (await upload(api, content, name="inteiro.pdf")).json()["document"]
    full = await db.get(Document, UUID(whole["id"]))
    app.state.pdf_extractor = PdfExtractor(ExtractLimits(text_max_chars=100))

    response = await upload(api, content, name="cortado.pdf")

    assert response.status_code == 201
    document = await db.get(Document, UUID(response.json()["document"]["id"]))
    text = await db.get(DocumentText, document.id)
    assert sum(len(p) for p in text.pages) == 100
    assert document.text_chars == full.text_chars > 100


async def test_falha_do_banco_apaga_o_arquivo_gravado(api, app, storage):
    # O Postgres recusa \u0000 em jsonb: o commit falha depois do arquivo
    # já estar no lugar final.
    app.state.pdf_extractor = FixedExtractor(["texto\x00com nul"])

    response = await upload(api, pdf_bytes([LOREM]))

    assert response.status_code == 500
    assert files_under(storage.pdf_dir) == []
    assert files_under(storage.tmp_dir) == []


async def test_upload_sem_campo_file_responde_422(api):
    response = await api.post("/api/documents", data={"outro": "x"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


async def test_upload_sem_login_responde_401(client):
    response = await upload(client, pdf_bytes([LOREM]))

    assert response.status_code == 401


# --- nome do arquivo ------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.pdf", "passwd.pdf"),
        ("C:\\Users\\ana\\Desktop\\ata.pdf", "ata.pdf"),
        ("nome\x00com\x1bcontrole.pdf", "nomecomcontrole.pdf"),
        ("  espaços  .pdf  ", "espaços  .pdf"),
        ("../", "documento.pdf"),
        ("", "documento.pdf"),
        (None, "documento.pdf"),
        ("a" * 300 + ".pdf", "a" * 251 + ".pdf"),
        ("b" * 300, "b" * 255),
    ],
)
def test_sanitize_name(raw, expected):
    assert sanitize_name(raw) == expected


async def test_nome_com_caminho_vira_so_o_nome_base(api, db, storage):
    response = await upload(api, pdf_bytes([LOREM]), name="../../outro/ata.pdf")

    assert response.status_code == 201
    assert response.json()["document"]["name"] == "ata.pdf"
    document = await db.get(Document, UUID(response.json()["document"]["id"]))
    # O caminho em disco só tem UUIDs.
    assert "ata" not in document.storage_path
    assert storage.absolute(document.storage_path).is_relative_to(storage.pdf_dir)


# --- listagem e detalhe ---------------------------------------------------


async def test_listagem_do_mais_novo_ao_mais_antigo_com_paginacao(api, clock):
    names = ["a.pdf", "b.pdf", "c.pdf"]
    for name in names:
        assert (await upload(api, pdf_bytes([LOREM]), name=name)).status_code == 201
        clock.advance(seconds=1)

    first = (await api.get("/api/documents", params={"limit": 2})).json()
    second = (await api.get("/api/documents", params={"limit": 2, "offset": 2})).json()

    assert first["total"] == second["total"] == 3
    assert [d["name"] for d in first["items"]] == ["c.pdf", "b.pdf"]
    assert [d["name"] for d in second["items"]] == ["a.pdf"]


async def test_busca_sem_diferenciar_maiusculas_e_escapando_coringas(api):
    for name in [
        "Relatório Anual.pdf",
        "100% certo.pdf",
        "1000 certo.pdf",
        "a_b.pdf",
        "axb.pdf",
    ]:
        assert (await upload(api, pdf_bytes([LOREM]), name=name)).status_code == 201

    async def search(q: str) -> list[str]:
        response = await api.get("/api/documents", params={"q": q})
        assert response.status_code == 200
        return sorted(d["name"] for d in response.json()["items"])

    assert await search("relat") == ["Relatório Anual.pdf"]
    assert await search("%") == ["100% certo.pdf"]
    assert await search("a_b") == ["a_b.pdf"]
    assert await search("   ") == sorted(
        [
            "Relatório Anual.pdf",
            "100% certo.pdf",
            "1000 certo.pdf",
            "a_b.pdf",
            "axb.pdf",
        ]
    )


def test_escape_like():
    assert escape_like("100%_a\\b") == "100\\%\\_a\\\\b"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
async def test_listagem_com_parametro_fora_da_faixa_responde_422(api, params):
    response = await api.get("/api/documents", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


async def test_listagem_e_detalhe_contam_os_resumos_que_usam_o_documento(
    api, db, user, clock
):
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]
    document = await db.get(Document, UUID(body["id"]))
    older = await add_summary(db, user, document, "done")
    newer = await add_summary(db, user, document, "pending")
    older.created_at = clock()
    newer.created_at = clock() + timedelta(seconds=1)
    await db.commit()

    listing = (await api.get("/api/documents")).json()
    detail = await api.get(f"/api/documents/{document.id}")

    assert listing["items"][0]["summary_count"] == 2
    assert detail.status_code == 200
    assert detail.json()["document"]["summary_count"] == 2
    assert [s["id"] for s in detail.json()["summaries"]] == [
        str(newer.id),
        str(older.id),
    ]
    assert detail.json()["summaries"][0]["documents"] == [
        {"id": str(document.id), "name": "relatorio.pdf"}
    ]
    assert "content" not in detail.json()["summaries"][0]


# --- arquivo --------------------------------------------------------------


async def test_arquivo_inline_com_nosniff_e_nome_codificado(api):
    content = pdf_bytes([LOREM])
    body = (await upload(api, content, name="ação final.pdf")).json()["document"]

    inline = await api.get(f"/api/documents/{body['id']}/file")
    download = await api.get(
        f"/api/documents/{body['id']}/file", params={"download": 1}
    )

    assert inline.status_code == 200
    assert inline.content == content
    assert inline.headers["content-type"] == "application/pdf"
    assert inline.headers["x-content-type-options"] == "nosniff"
    assert inline.headers["content-disposition"] == (
        "inline; filename*=UTF-8''a%C3%A7%C3%A3o%20final.pdf"
    )
    assert download.headers["content-disposition"].startswith("attachment;")


# --- exclusão -------------------------------------------------------------


async def test_exclusao_apaga_arquivo_e_mantem_o_resumo_com_document_id_null(
    api, db, user, storage
):
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]
    document = await db.get(Document, UUID(body["id"]))
    path = storage.absolute(document.storage_path)
    summary = await add_summary(db, user, document, "done")

    response = await api.delete(f"/api/documents/{document.id}")

    assert response.status_code == 204
    assert not path.exists()
    assert await db.scalar(select(Document).where(Document.id == document.id)) is None
    assert (
        await db.scalar(
            select(DocumentText).where(DocumentText.document_id == document.id)
        )
        is None
    )
    source = await db.scalar(
        select(SummarySource)
        .where(SummarySource.summary_id == summary.id)
        .execution_options(populate_existing=True)
    )
    assert source.document_id is None
    assert source.document_name == "relatorio.pdf"
    assert (await api.get(f"/api/documents/{document.id}")).status_code == 404


@pytest.mark.parametrize("status", ["pending", "processing"])
async def test_exclusao_com_resumo_ativo_responde_409(api, db, user, storage, status):
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]
    document = await db.get(Document, UUID(body["id"]))
    await add_summary(db, user, document, status)

    response = await api.delete(f"/api/documents/{document.id}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "document_in_use"
    assert storage.absolute(document.storage_path).exists()


async def test_exclusao_com_arquivo_ja_sumido_responde_204_e_loga(
    api, db, storage, caplog
):
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]
    document = await db.get(Document, UUID(body["id"]))
    storage.absolute(document.storage_path).unlink()

    response = await api.delete(f"/api/documents/{document.id}")

    assert response.status_code == 204
    assert "document_file_orphan" in caplog.text


# --- IDOR e IDs (T-SEC) ---------------------------------------------------


async def test_outro_usuario_recebe_404_em_get_file_e_delete(
    api, make_user, logged_client, storage, db
):
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]
    intruder = await logged_client(await make_user("bia"))

    for method, path in [
        ("GET", f"/api/documents/{body['id']}"),
        ("GET", f"/api/documents/{body['id']}/file"),
        ("DELETE", f"/api/documents/{body['id']}"),
    ]:
        response = await intruder.request(method, path)
        assert response.status_code == 404, (method, path)
        assert response.json()["error"]["code"] == "document_not_found"

    assert (await intruder.get("/api/documents")).json() == {"items": [], "total": 0}
    assert await db.get(Document, UUID(body["id"])) is not None


@pytest.mark.parametrize(
    "path",
    ["/api/documents/abc", "/api/documents/abc/file", f"/api/documents/{uuid4()}"],
)
async def test_id_malformado_ou_inexistente_responde_404(api, path):
    response = await api.get(path)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "document_not_found"


async def test_delete_de_id_malformado_responde_404(api):
    response = await api.delete("/api/documents/abc")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "document_not_found"


# --- startup --------------------------------------------------------------


def test_prepare_apaga_uploads_interrompidos(tmp_path):
    storage = DocumentStorage(tmp_path)
    storage.tmp_dir.mkdir(parents=True)
    (storage.tmp_dir / "abc.part").write_bytes(b"metade")
    (storage.tmp_dir / "sub").mkdir()
    kept = storage.pdf_dir / "u" / "d.pdf"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"%PDF-")

    removed = storage.prepare()

    assert removed == 2
    assert list(storage.tmp_dir.iterdir()) == []
    assert kept.exists()


async def test_logs_de_documento_usam_ids_curtos(api, user, caplog):
    caplog.set_level("INFO")
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]
    await upload(api, PNG, name="foto.pdf")

    assert (
        f"document_uploaded user={str(user.id)[:8]} doc={body['id'][:8]} "
        in caplog.text
    )
    assert (
        f"document_rejected user={str(user.id)[:8]} code=unsupported_file"
        in caplog.text
    )
    assert str(user.id) not in caplog.text
    assert body["id"] not in caplog.text


# --- pontos da revisão ----------------------------------------------------


async def test_extracao_nao_segura_transacao_aberta(api, app, tmp_path, db):
    """Durante a fila e a extração, o upload não fica "idle in transaction":
    outra sessão consegue até travar a tabela de documentos."""
    app.state.pdf_extractor = fake_extractor(tmp_path, "time.sleep(1.5)\nsys.exit(1)\n")
    task = asyncio.create_task(upload(api, pdf_bytes([LOREM])))
    await asyncio.sleep(0.7)

    async with db.begin():
        await db.execute(sql("LOCK TABLE documents IN ACCESS EXCLUSIVE MODE NOWAIT"))

    assert (await task).status_code == 422


async def test_busca_com_nul_responde_422(api):
    response = await api.get("/api/documents", params={"q": "a\x00b"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


async def test_busca_com_barra_invertida_e_literal(api):
    for name in ["a\\b.pdf", "ab.pdf"]:
        assert (await upload(api, pdf_bytes([LOREM]), name=name)).status_code == 201

    response = await api.get("/api/documents", params={"q": "a\\b"})

    # A barra no nome é separador de caminho ("a\\b.pdf" vira "b.pdf"), e
    # na busca é literal: sem o escape, "a\\b" viraria "ab" no LIKE.
    assert response.json()["items"] == []


async def test_pdf_com_nome_longo_e_aceito_com_a_extensao(api):
    response = await upload(api, pdf_bytes([LOREM]), name="a" * 260 + ".pdf")

    assert response.status_code == 201
    name = response.json()["document"]["name"]
    assert len(name) == 255 and name.endswith(".pdf")


async def test_cota_no_limite_exato_e_aceita(api, app):
    first, second = pdf_bytes([LOREM]), pdf_bytes([LOREM + "outro"])
    set_settings(app, user_quota_bytes=len(first) + len(second))
    assert (await upload(api, first)).status_code == 201

    assert (await upload(api, second)).status_code == 201


async def test_exclusao_com_erro_ao_apagar_arquivo_responde_204_e_loga(
    api, db, storage, monkeypatch, caplog
):
    body = (await upload(api, pdf_bytes([LOREM]))).json()["document"]

    def denied(self, missing_ok=False):
        raise PermissionError("sem permissão")

    monkeypatch.setattr(Path, "unlink", denied)
    response = await api.delete(f"/api/documents/{body['id']}")

    assert response.status_code == 204
    assert "document_file_orphan" in caplog.text
    assert "error=PermissionError" in caplog.text


async def test_cancelar_a_copia_nao_deixa_temporario(tmp_path):
    storage = DocumentStorage(tmp_path)
    storage.prepare()

    class SlowSource:
        def __init__(self):
            self.chunks = 4

        def read(self, size):
            if not self.chunks:
                return b""
            self.chunks -= 1
            time.sleep(0.1)
            return b"%PDF-" + b"0" * 100

    task = asyncio.create_task(save_upload_or_discard(storage, SlowSource(), 10_000))
    await asyncio.sleep(0.15)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert list(storage.tmp_dir.iterdir()) == []
