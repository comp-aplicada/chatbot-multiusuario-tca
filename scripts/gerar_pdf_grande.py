"""Gera PDFs válidos com tamanho exato em bytes, para testar o limite de upload.

O padrão gera dois arquivos, um logo abaixo e outro logo acima dos 50 MiB de
UPLOAD_MAX_BYTES (PRD, seção 6.1):
- pdf_49_9mib.pdf: int(49,9 * 1024 * 1024) = 52323942 bytes
- pdf_50_1mib.pdf: int(50,1 * 1024 * 1024) = 52533657 bytes

Cada PDF tem algumas páginas com texto em português (extraível) e um arquivo
embutido com bytes aleatórios, que não comprimem, para chegar ao tamanho. O
tamanho do enchimento é ajustado até o arquivo salvo bater no byte.

Uso:
    python scripts/gerar_pdf_grande.py [--out-dir DIR]
    python scripts/gerar_pdf_grande.py --bytes 52428801 [--out-dir DIR]

Os PDFs gerados não são versionados.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import pymupdf

MIB = 1024 * 1024
DEFAULT_SIZES = {
    "pdf_49_9mib.pdf": int(49.9 * MIB),
    "pdf_50_1mib.pdf": int(50.1 * MIB),
}
PAGES = 5
PARAGRAPH = (
    "Este documento foi gerado automaticamente para testar o limite de upload "
    "da aplicação de resumo de documentos. A página {n} tem texto em português, "
    "com acentuação, para que a extração encontre conteúdo: ação, coração, "
    "órgão, saúde, índice e período."
)
MAX_ATTEMPTS = 10


def build_pdf(filler: bytes) -> bytes:
    doc = pymupdf.open()
    for n in range(1, PAGES + 1):
        page = doc.new_page()
        rect = page.rect + (72, 72, -72, -72)
        page.insert_textbox(rect, PARAGRAPH.format(n=n), fontsize=12)
    doc.embfile_add("enchimento.bin", filler, filename="enchimento.bin")
    # Sem compressão: o tamanho cresce 1 para 1 com o enchimento.
    data = doc.tobytes(garbage=0, deflate=False)
    doc.close()
    return data


def generate(target: int) -> bytes:
    """Monta um PDF com exatamente `target` bytes."""
    overhead = len(build_pdf(b""))
    if target <= overhead:
        sys.exit(f"tamanho mínimo é {overhead + 1} bytes")
    filler_size = target - overhead
    random_bytes = os.urandom(filler_size + 64)
    for _ in range(MAX_ATTEMPTS):
        data = build_pdf(random_bytes[:filler_size])
        diff = target - len(data)
        if diff == 0:
            return data
        # O comprimento do stream entra no PDF em decimal; quando ganha um
        # dígito, o resto do arquivo anda 1 byte. Corrige e tenta de novo.
        filler_size += diff
        if filler_size > len(random_bytes):
            random_bytes += os.urandom(filler_size - len(random_bytes))
    sys.exit(f"não consegui chegar em {target} bytes em {MAX_ATTEMPTS} tentativas")


def check(path: Path) -> None:
    with pymupdf.open(path, filetype="pdf") as doc:
        text = "".join(page.get_text() for page in doc)
        if doc.page_count != PAGES or "português" not in text:
            sys.exit(f"{path}: o PyMuPDF não extraiu o texto esperado")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--bytes", type=int, help="gera um único PDF com este tamanho exato"
    )
    parser.add_argument("--out-dir", type=Path, default=Path("."))
    args = parser.parse_args()

    if args.bytes is not None:
        sizes = {f"pdf_{args.bytes}_bytes.pdf": args.bytes}
    else:
        sizes = DEFAULT_SIZES
    args.out_dir.mkdir(parents=True, exist_ok=True)

    for name, target in sizes.items():
        started = time.monotonic()
        data = generate(target)
        path = args.out_dir / name
        path.write_bytes(data)
        check(path)
        elapsed = time.monotonic() - started
        size = path.stat().st_size
        print(f"{path}: {size} bytes ({size / MIB:.4f} MiB) em {elapsed:.1f} s")


if __name__ == "__main__":
    main()
