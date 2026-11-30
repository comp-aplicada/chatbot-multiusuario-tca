"""Extração de texto de um PDF, rodada num subprocesso isolado (PRD, seção 6.5).

Uso:
    python -m app.documents.extract <caminho> [--max-chars N] [--memory-mb N]

Imprime no stdout um JSON {"page_count", "pages", "text_chars"} e sai com:
- 0: extraiu (mesmo que o PDF não tenha texto);
- 1: erro de leitura, arquivo que não é PDF ou PDF com 0 páginas;
- 2: PDF protegido por senha.

Quem chama é o `PdfExtractor` (extraction.py), que aplica timeout, fila e o
teto de leitura do stdout. O processo é curto, por isso importa o mínimo e só
carrega o PyMuPDF depois de limitar a própria memória (RLIMIT_AS).
"""

import argparse
import json
import os
import re
import resource
import sys

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_ENCRYPTED = 2

# Caracteres de controle (Cc) exceto \t e \n, mais surrogates soltos, que não
# viram UTF-8 válido. O \x00 é o principal: o Postgres rejeita NUL em jsonb.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
_SPACES = re.compile(r"[ \t]+")
# Espaços colados numa quebra de linha, para que linhas "em branco" com
# espaços também entrem no colapso de quebras abaixo.
_SPACES_AROUND_NEWLINE = re.compile(r" ?\n ?")
_NEWLINES = re.compile(r"\n{3,}")


def normalize(text: str) -> str:
    """Limpa o texto de uma página (PRD, seção 6.5, passo 6)."""
    # \r vira quebra de linha antes de os controles saírem, para não colar
    # palavras separadas só por \r.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _SPACES.sub(" ", text)
    text = _SPACES_AROUND_NEWLINE.sub("\n", text)
    text = _NEWLINES.sub("\n\n", text)
    return text.strip()


def limit_memory(memory_mb: int) -> None:
    """Aplica RLIMIT_AS no próprio processo. Se o SO recusar, só avisa.

    No macOS o setrlimit(RLIMIT_AS) sempre falha com ValueError, então o
    limite só vale de fato no Linux (container da API).
    """
    if memory_mb <= 0:
        return
    limit = memory_mb * 1024 * 1024
    try:
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ValueError, OSError) as exc:
        print(f"aviso: RLIMIT_AS não aplicado: {exc}", file=sys.stderr)


def extract_pages(doc, max_chars: int) -> tuple[list[str], int]:
    """Extrai e normaliza página a página, cortando em `max_chars`.

    Devolve (pages, text_chars). A página que cruza o teto é cortada e as
    seguintes ficam como "" (os índices continuam valendo), mas o tamanho de
    todas entra em text_chars, que é o total real do documento.
    """
    pages: list[str] = []
    kept = 0
    total = 0
    for page in doc:
        text = normalize(page.get_text("text"))
        total += len(text)
        room = max_chars - kept
        if room <= 0:
            pages.append("")
            continue
        if len(text) > room:
            text = text[:room]
        kept += len(text)
        pages.append(text)
    return pages, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.documents.extract")
    parser.add_argument("path")
    parser.add_argument("--max-chars", type=int, default=1_000_000)
    parser.add_argument("--memory-mb", type=int, default=1024)
    args = parser.parse_args(argv)

    # O stdout é só do JSON. O PyMuPDF manda as mensagens do MuPDF para o
    # sys.stdout por padrão, então o descritor 1 passa a apontar para o stderr
    # e o JSON sai por uma cópia guardada do stdout original.
    sys.stdout.flush()
    out_fd = os.dup(1)
    os.dup2(2, 1)

    limit_memory(args.memory_mb)

    try:
        import pymupdf

        with pymupdf.open(args.path, filetype="pdf") as doc:
            if doc.needs_pass:
                print("erro: pdf protegido por senha", file=sys.stderr)
                return EXIT_ENCRYPTED
            if not doc.is_pdf or doc.page_count == 0:
                print("erro: não é pdf ou não tem páginas", file=sys.stderr)
                return EXIT_INVALID
            pages, text_chars = extract_pages(doc, args.max_chars)
            page_count = doc.page_count
    except Exception as exc:  # noqa: BLE001 (qualquer falha do parser = pdf_invalid)
        print(f"erro: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_INVALID

    payload = {"page_count": page_count, "pages": pages, "text_chars": text_chars}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    with os.fdopen(out_fd, "wb") as out:
        out.write(data)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
