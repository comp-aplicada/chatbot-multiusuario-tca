"""Extração de texto do PDF em subprocesso (PRD, seção 6.5, passos 5 e 6; T-DOC).

Sem banco e sem rotas. Os PDFs são gerados na hora com o PyMuPDF em tmp_path.
Os casos de timeout, stdout grande e fila usam um `command` falso (script
Python) no lugar do extrator real, com limites de fração de segundo.
"""

import asyncio
import os
import sys
import textwrap
import time
from pathlib import Path

import pymupdf
import pytest

from app.documents.extract import extract_pages, normalize
from app.documents.extraction import (
    ExtractionBusy,
    ExtractLimits,
    PdfEncrypted,
    PdfExtractor,
    PdfInvalid,
)

LOREM = (
    "A extração de texto lê cada página do documento e devolve o conteúdo "
    "normalizado, pronto para o resumo. "
)


# --- PDFs de teste --------------------------------------------------------


def make_pdf(path: Path, pages: list[str], **save_kwargs) -> Path:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(page.rect + (50, 50, -50, -50), text, fontsize=9)
    doc.save(path, **save_kwargs)
    doc.close()
    return path


def make_image_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 64, 64), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    page.insert_image(pymupdf.Rect(72, 72, 272, 272), pixmap=pix)
    doc.save(path)
    doc.close()
    return path


def make_zero_page_pdf(path: Path) -> Path:
    """PDF bem formado com /Count 0 (o PyMuPDF não salva documento sem páginas)."""
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [] /Count 0 >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 3\n0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size 3 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    path.write_bytes(out)
    return path


def fake_command(tmp_path: Path, body: str) -> list[str]:
    """Script que substitui o extrator. Recebe <caminho> --max-chars N ..."""
    script = tmp_path / "fake_extract.py"
    script.write_text(
        "import os, sys, time, json\n" + textwrap.dedent(body), encoding="utf-8"
    )
    return [sys.executable, str(script)]


def assert_dead(pid: int) -> None:
    """O processo terminou e já foi recolhido (não ficou zumbi)."""
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.fixture
def extractor() -> PdfExtractor:
    return PdfExtractor(ExtractLimits(timeout_s=20))


# --- extrator real --------------------------------------------------------


async def test_pdf_normal(tmp_path, monkeypatch, extractor):
    pdf = make_pdf(tmp_path / "normal.pdf", ["Primeira página. " + LOREM, "Segunda."])
    # O `-m app.documents.extract` precisa funcionar a partir de qualquer cwd.
    monkeypatch.chdir(tmp_path)

    result = await extractor.extract(pdf)

    assert result.page_count == 2
    assert result.pages[0].startswith("Primeira página.")
    assert result.pages[1] == "Segunda."
    assert result.text_chars == sum(len(p) for p in result.pages)
    assert result.text_chars >= 100
    assert result.has_text is True
    assert result.extract_ms >= 0


async def test_pdf_com_pouco_texto_nao_tem_texto(tmp_path, extractor):
    pdf = make_pdf(tmp_path / "curto.pdf", ["Só isto."])

    result = await extractor.extract(pdf)

    assert result.pages == ["Só isto."]
    assert result.has_text is False


async def test_pdf_protegido_por_senha(tmp_path, extractor):
    pdf = make_pdf(
        tmp_path / "senha.pdf",
        [LOREM],
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="usuario",
        owner_pw="dono",
    )

    with pytest.raises(PdfEncrypted) as exc:
        await extractor.extract(pdf)
    assert exc.value.code == "pdf_encrypted"


async def test_pdf_so_com_senha_de_dono_e_extraido(tmp_path, extractor):
    # Sem senha de usuário, qualquer leitor abre o PDF; só as permissões mudam.
    pdf = make_pdf(
        tmp_path / "dono.pdf",
        [LOREM],
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="dono",
        permissions=0,
    )

    result = await extractor.extract(pdf)

    assert result.has_text is True


@pytest.mark.parametrize(
    "content",
    [
        b"%PDF-1.7\n" + b"lixo que nao e pdf " * 200,
        b"%PDF-",
        b"",
    ],
    ids=["lixo", "so-assinatura", "vazio"],
)
async def test_pdf_corrompido(tmp_path, extractor, content):
    pdf = tmp_path / "corrompido.pdf"
    pdf.write_bytes(content)

    with pytest.raises(PdfInvalid) as exc:
        await extractor.extract(pdf)
    assert exc.value.code == "pdf_invalid"


async def test_png_com_extensao_pdf_e_invalido(tmp_path, extractor):
    # Mesmo com filetype="pdf", o PyMuPDF abre um PNG como documento de imagem
    # de 1 página; o extrator recusa porque não é PDF.
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
    pdf = tmp_path / "imagem.pdf"
    pdf.write_bytes(pix.tobytes("png"))

    with pytest.raises(PdfInvalid):
        await extractor.extract(pdf)


async def test_pdf_sem_paginas(tmp_path, extractor):
    pdf = make_zero_page_pdf(tmp_path / "zero.pdf")

    with pytest.raises(PdfInvalid):
        await extractor.extract(pdf)


async def test_pdf_so_com_imagem_nao_tem_texto(tmp_path, extractor):
    pdf = make_image_pdf(tmp_path / "imagem.pdf")

    result = await extractor.extract(pdf)

    assert result.page_count == 1
    assert result.pages == [""]
    assert result.text_chars == 0
    assert result.has_text is False


async def test_texto_com_nul_e_controle_sai_limpo(tmp_path, extractor):
    pdf = make_pdf(tmp_path / "nul.pdf", ["antes\x00meio\x01\x07\x1bdepois\x1ffim"])

    result = await extractor.extract(pdf)

    text = result.pages[0]
    assert text == "antesmeiodepoisfim"
    assert not any(ord(c) < 32 and c not in "\n\t" for c in text)


async def test_mensagem_do_mupdf_nao_corrompe_o_json(tmp_path, extractor):
    # O PyMuPDF imprime "MuPDF error: ..." no sys.stdout por padrão. Um PDF
    # legível com um recurso faltando não pode virar pdf_invalid por isso.
    pdf = tmp_path / "recurso.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "texto legível")
    xref = page.get_contents()[0]
    doc.update_stream(xref, doc.xref_stream(xref) + b"\n/Inexistente Do\n")
    doc.save(pdf)
    doc.close()

    result = await extractor.extract(pdf)

    assert result.pages == ["texto legível"]


async def test_texto_acima_do_teto_corta_paginas_e_conta_o_real(tmp_path):
    pages = [LOREM * 3, LOREM * 3, LOREM * 3]
    pdf = make_pdf(tmp_path / "grande.pdf", pages)
    full = await PdfExtractor(ExtractLimits()).extract(pdf)
    first = len(full.pages[0])
    limit = first + 10  # corta 10 caracteres dentro da 2ª página

    result = await PdfExtractor(ExtractLimits(text_max_chars=limit)).extract(pdf)

    assert result.page_count == 3
    assert result.pages[0] == full.pages[0]
    assert result.pages[1] == full.pages[1][:10]
    assert result.pages[2] == ""
    assert sum(len(p) for p in result.pages) == limit
    assert result.text_chars == full.text_chars > limit


# --- normalização e corte (funções puras do subprocesso) ------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  a   b\t\tc  ", "a b c"),
        ("a\n\n\n\nb", "a\n\nb"),
        ("a\n\nb", "a\n\nb"),
        ("a \n \n \n b", "a\n\nb"),
        ("linha 1\r\nlinha 2\rlinha 3", "linha 1\nlinha 2\nlinha 3"),
        ("a\x00b\x0bc\x0cd\x85e", "abcde"),
        ("\n\n  texto  \n\n", "texto"),
        ("sur\ud800rogate", "surrogate"),
        ("ação índice", "ação índice"),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected


class FakePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def get_text(self, _kind: str) -> str:
        return self._text


@pytest.mark.parametrize(
    ("max_chars", "expected_pages"),
    [
        (100, ["aaaa", "bbbb", "cccc"]),
        (12, ["aaaa", "bbbb", "cccc"]),
        (6, ["aaaa", "bb", ""]),
        (4, ["aaaa", "", ""]),
        (0, ["", "", ""]),
    ],
)
def test_extract_pages_corta_no_teto(max_chars, expected_pages):
    doc = [FakePage("aaaa"), FakePage(" bbbb\n"), FakePage("cccc")]

    pages, text_chars = extract_pages(doc, max_chars)

    assert pages == expected_pages
    assert text_chars == 12


# --- subprocesso falso: timeout, stdout, fila, códigos de saída -----------


async def test_extracao_lenta_e_morta_pelo_timeout(tmp_path):
    pid_file = tmp_path / "pid"
    command = fake_command(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(30)
        """,
    )
    extractor = PdfExtractor(ExtractLimits(timeout_s=0.5), command=command)

    started = time.monotonic()
    with pytest.raises(PdfInvalid):
        await extractor.extract(tmp_path / "x.pdf")

    assert time.monotonic() - started < 3
    assert_dead(int(pid_file.read_text()))


async def test_stdout_acima_do_teto_e_invalido(tmp_path):
    pid_file = tmp_path / "pid"
    command = fake_command(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        while True:
            sys.stdout.write("x" * 65536)
            sys.stdout.flush()
        """,
    )
    extractor = PdfExtractor(
        ExtractLimits(timeout_s=5, stdout_max_bytes=100_000), command=command
    )

    with pytest.raises(PdfInvalid):
        await extractor.extract(tmp_path / "x.pdf")

    assert_dead(int(pid_file.read_text()))


async def test_stderr_grande_nao_trava(tmp_path):
    # Mais que o buffer do pipe (64 KiB): sem drenar o stderr, o filho travaria.
    command = fake_command(
        tmp_path,
        """
        sys.stderr.write("aviso\\n" * 200_000)
        sys.stderr.flush()
        print(json.dumps({"page_count": 1, "pages": ["ok"], "text_chars": 2}))
        """,
    )
    extractor = PdfExtractor(ExtractLimits(timeout_s=5), command=command)

    result = await extractor.extract(tmp_path / "x.pdf")

    assert result.pages == ["ok"]


async def test_fila_cheia_alem_do_queue_timeout_da_server_busy(tmp_path):
    command = fake_command(tmp_path, "time.sleep(30)\n")
    extractor = PdfExtractor(
        ExtractLimits(timeout_s=10, max_concurrency=1, queue_timeout_s=0.2),
        command=command,
    )
    first = asyncio.create_task(extractor.extract(tmp_path / "a.pdf"))
    await asyncio.sleep(0.05)  # a primeira pega o semáforo

    started = time.monotonic()
    with pytest.raises(ExtractionBusy) as exc:
        await extractor.extract(tmp_path / "b.pdf")
    assert exc.value.code == "server_busy"
    assert time.monotonic() - started < 1

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first


async def test_cancelamento_mata_o_subprocesso_e_libera_a_fila(tmp_path):
    pid_file = tmp_path / "pid"
    command = fake_command(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(30)
        """,
    )
    extractor = PdfExtractor(
        ExtractLimits(timeout_s=10, max_concurrency=1, queue_timeout_s=0.2),
        command=command,
    )
    task = asyncio.create_task(extractor.extract(tmp_path / "a.pdf"))
    while not pid_file.exists() or not pid_file.read_text():
        await asyncio.sleep(0.01)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert_dead(int(pid_file.read_text()))
    # O semáforo foi devolvido: a fila não fica presa por uma extração cancelada.
    assert not extractor._semaphore.locked()


@pytest.mark.parametrize(
    "body",
    [
        "sys.exit(3)\n",
        "sys.exit(1)\n",
        "import signal; os.kill(os.getpid(), signal.SIGKILL)\n",
        "print('isto não é json')\n",
        "print(json.dumps({'page_count': 2, 'pages': ['só uma'], 'text_chars': 6}))\n",
        "print(json.dumps({'page_count': 0, 'pages': [], 'text_chars': 0}))\n",
        "print(json.dumps([1, 2, 3]))\n",
    ],
    ids=[
        "codigo-3",
        "codigo-1",
        "morto-por-sinal",
        "json-invalido",
        "paginas-nao-batem",
        "zero-paginas",
        "json-nao-objeto",
    ],
)
async def test_saida_desconhecida_vira_pdf_invalid(tmp_path, body):
    command = fake_command(tmp_path, body)
    extractor = PdfExtractor(ExtractLimits(timeout_s=5), command=command)

    with pytest.raises(PdfInvalid):
        await extractor.extract(tmp_path / "x.pdf")


async def test_codigo_2_vira_pdf_encrypted(tmp_path):
    command = fake_command(tmp_path, "sys.exit(2)\n")
    extractor = PdfExtractor(ExtractLimits(timeout_s=5), command=command)

    with pytest.raises(PdfEncrypted):
        await extractor.extract(tmp_path / "x.pdf")


async def test_subprocesso_recebe_os_limites(tmp_path):
    command = fake_command(
        tmp_path,
        """
        print(json.dumps({"page_count": 1, "pages": [" ".join(sys.argv[1:])],
                          "text_chars": 1}))
        """,
    )
    extractor = PdfExtractor(
        ExtractLimits(timeout_s=5, text_max_chars=123, memory_mb=456),
        command=command,
    )

    result = await extractor.extract(tmp_path / "doc.pdf")

    assert result.pages == [f"{tmp_path / 'doc.pdf'} --max-chars 123 --memory-mb 456"]


async def test_subprocesso_nao_herda_o_ambiente_da_api(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "chave-que-nao-pode-vazar")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:senha@db/app")
    command = fake_command(
        tmp_path,
        """
        print(json.dumps({"page_count": 1, "pages": [" ".join(sorted(os.environ))],
                          "text_chars": 1}))
        """,
    )
    extractor = PdfExtractor(ExtractLimits(timeout_s=5), command=command)

    result = await extractor.extract(tmp_path / "doc.pdf")

    names = set(result.pages[0].split())
    assert "LLM_API_KEY" not in names
    assert "DATABASE_URL" not in names
    assert {"PATH", "PYTHONPATH"} <= names


@pytest.mark.parametrize(
    ("text_chars", "has_text"),
    [(99, False), (100, True), (101, True)],
    ids=["um-abaixo", "no-limite", "um-acima"],
)
async def test_has_text_no_limite_de_min_text_chars(tmp_path, text_chars, has_text):
    command = fake_command(
        tmp_path,
        f"""
        print(json.dumps({{"page_count": 1, "pages": ["x"],
                          "text_chars": {text_chars}}}))
        """,
    )
    extractor = PdfExtractor(
        ExtractLimits(timeout_s=5, min_text_chars=100), command=command
    )

    result = await extractor.extract(tmp_path / "doc.pdf")

    assert result.has_text is has_text
