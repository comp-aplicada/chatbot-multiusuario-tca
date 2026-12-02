"""Arquivos dos documentos no volume (spec, seção 6.5).

Layout em `UPLOAD_DIR`:

    tmp/<uuid>.part            upload em andamento (apagado no startup)
    pdfs/<user_id>/<id>.pdf    PDF aceito, com permissão 0600

Os caminhos usam só UUIDs. O nome enviado pelo usuário nunca entra em caminho
(path traversal): ele só é saneado e guardado no banco para exibir.

As funções de disco são síncronas e as rotas as chamam com `asyncio.to_thread`,
para copiar 50 MB sem travar o event loop.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)

CHUNK_BYTES = 1024 * 1024  # cópia em blocos de 1 MiB (6.5, passo 2)
PDF_MAGIC = b"%PDF-"
NAME_MAX_CHARS = 255
# Controles C0, DEL e C1; os separadores de linha do Unicode também quebram a
# exibição e o header Content-Disposition.
_NAME_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")


class UploadTooLarge(Exception):
    """O upload passou de `UPLOAD_MAX_BYTES`; o temporário já foi apagado."""


@dataclass(frozen=True)
class TempUpload:
    path: Path
    size_bytes: int
    sha256: str
    starts_with_pdf_magic: bool


def sanitize_name(raw: str | None) -> str:
    """Nome base para exibir: sem caminho, sem controle, até 255 caracteres.

    Aceita `/` e `\\` como separador (o navegador do Windows pode mandar o
    caminho inteiro). Um nome que fica vazio vira `documento.pdf`.
    """
    name = re.split(r"[\\/]", raw or "")[-1]
    name = _NAME_CONTROL.sub("", name).strip()
    if name in {"", ".", ".."}:
        name = "documento.pdf"
    if len(name) > NAME_MAX_CHARS:
        # Corta o começo do nome e mantém a extensão: um PDF de nome longo
        # não pode virar 415 por perder o ".pdf".
        stem, dot, ext = name.rpartition(".")
        if dot and stem and len(ext) <= 10:
            name = stem[: NAME_MAX_CHARS - len(ext) - 1] + "." + ext
        else:
            name = name[:NAME_MAX_CHARS]
    return name


class DocumentStorage:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.tmp_dir = self.root / "tmp"
        self.pdf_dir = self.root / "pdfs"

    def prepare(self) -> int:
        """Cria as pastas e apaga uploads interrompidos (6.5, arquivos órfãos).

        Devolve quantos temporários foram apagados.
        """
        self.pdf_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        removed = 0
        if self.tmp_dir.exists():
            for entry in self.tmp_dir.iterdir():
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                removed += 1
        self.tmp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        return removed

    def relative_path(self, user_id: UUID, document_id: UUID) -> str:
        """O `storage_path` do banco: `<user_id>/<id>.pdf`."""
        return f"{user_id}/{document_id}.pdf"

    def absolute(self, storage_path: str) -> Path:
        return self.pdf_dir / storage_path

    def save_upload(self, source: BinaryIO, max_bytes: int) -> TempUpload:
        """Copia o upload para `tmp/<uuid>.part`, com tamanho e SHA-256.

        Para de copiar no primeiro bloco que passa de `max_bytes`, apaga o
        temporário e levanta `UploadTooLarge`.
        """
        path = self.tmp_dir / f"{uuid4()}.part"
        digest = hashlib.sha256()
        size = 0
        head = b""
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as target:
                while chunk := source.read(CHUNK_BYTES):
                    size += len(chunk)
                    if size > max_bytes:
                        raise UploadTooLarge()
                    if len(head) < len(PDF_MAGIC):
                        head += chunk[: len(PDF_MAGIC) - len(head)]
                    digest.update(chunk)
                    target.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return TempUpload(
            path=path,
            size_bytes=size,
            sha256=digest.hexdigest(),
            starts_with_pdf_magic=head == PDF_MAGIC,
        )

    def install(self, temp: Path, storage_path: str) -> Path:
        """Move o temporário para `pdfs/<user_id>/<id>.pdf`, com 0600."""
        final = self.absolute(storage_path)
        final.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(temp, 0o600)
        os.replace(temp, final)  # mesmo volume: rename atômico
        return final

    @staticmethod
    def discard(path: Path) -> None:
        path.unlink(missing_ok=True)
