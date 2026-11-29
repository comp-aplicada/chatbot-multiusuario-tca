"""PDF mínimo gerado em memória, para os documentos de exemplo (issue #57).

Monta um PDF 1.4 válido só com texto, o suficiente para o navegador abrir em
`GET /api/documents/{id}/file`. Também lê o que o upload precisa conferir:
assinatura, número de páginas e criptografia.
"""

import re

PAGE_WIDTH = 595
PAGE_HEIGHT = 842
MARGIN = 64
LINE_HEIGHT = 16
MAX_LINE_CHARS = 82

PAGES_COUNT_PATTERN = re.compile(
    r"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)|/Count\s+(\d+)[^>]*?/Type\s*/Pages\b"
)
PAGE_PATTERN = re.compile(r"/Type\s*/Page(?![a-zA-Z])")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(paragraph: str) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in paragraph.split():
        candidate = f"{current} {word}" if current else word
        if len(candidate) > MAX_LINE_CHARS and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _page_stream(title: str, page_number: int, paragraphs: list[str]) -> str:
    commands = [
        "BT",
        f"/F2 18 Tf {MARGIN} {PAGE_HEIGHT - MARGIN} Td",
        f"({_escape(title)}) Tj",
        f"/F1 11 Tf 0 -{LINE_HEIGHT * 2} Td",
    ]
    for paragraph in paragraphs:
        for line in _wrap(paragraph):
            commands += [f"({_escape(line)}) Tj", f"0 -{LINE_HEIGHT} Td"]
        commands.append(f"0 -{LINE_HEIGHT // 2} Td")
    commands += [
        "ET",
        "BT",
        f"/F1 9 Tf {PAGE_WIDTH // 2 - 12} 32 Td",
        f"({page_number}) Tj",
        "ET",
    ]
    return "\n".join(commands)


def build_pdf(title: str, pages: list[list[str]]) -> bytes:
    objects: list[str] = []
    first_page_object = 5
    kids = " ".join(f"{first_page_object + i * 2} 0 R" for i in range(len(pages)))

    objects.append("<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>")
    objects.append(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        "/Encoding /WinAnsiEncoding >>"
    )
    objects.append(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        "/Encoding /WinAnsiEncoding >>"
    )

    for index, paragraphs in enumerate(pages):
        content_object = first_page_object + index * 2 + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R "
            f"/MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
            f"/Contents {content_object} 0 R >>"
        )
        stream = _page_stream(title, index + 1, paragraphs)
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")

    output = "%PDF-1.4\n"
    offsets: list[int] = []
    for index, body in enumerate(objects):
        offsets.append(len(output))
        output += f"{index + 1} 0 obj\n{body}\nendobj\n"
    xref_offset = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n"
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    )
    # WinAnsiEncoding é latin-1; o que não couber vira "?", como na simulação.
    return output.encode("latin-1", errors="replace")


def has_pdf_signature(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def count_pdf_pages(data: bytes) -> int:
    text = data.decode("latin-1", errors="replace")
    counts = [
        int(found[0] or found[1]) for found in PAGES_COUNT_PATTERN.findall(text)
    ]
    if counts:
        return max(*counts, 1) if len(counts) > 1 else max(counts[0], 1)
    return max(len(PAGE_PATTERN.findall(text)), 1)


def is_encrypted_pdf(data: bytes) -> bool:
    return b"/Encrypt" in data
