"""Roda a extração de texto do PDF num subprocesso isolado (PRD, seção 6.5, passo 5).

O parser (PyMuPDF) roda fora do processo da API, com limite de memória, timeout
e teto de leitura do stdout. Assim um PDF malicioso (bomba, parser travado) não
derruba nem trava o event loop. Um semáforo global limita quantas extrações
rodam ao mesmo tempo; as demais esperam no máximo `queue_timeout_s`.

Os erros são exceções deste módulo, com `code` igual ao da API; a rota de
upload faz o mapeamento para o formato de erro (seção 7.8).
"""

import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# Pasta `backend`, para o `python -m app.documents.extract` achar o pacote
# `app` qualquer que seja o cwd da API.
_BACKEND_DIR = Path(__file__).resolve().parents[2]

_READ_CHUNK = 64 * 1024
_STDERR_TAIL = 2048  # bytes do fim do stderr guardados para o log
_REAP_TIMEOUT_S = 5

# Códigos de saída do subprocesso (extract.py).
_EXIT_ENCRYPTED = 2


@dataclass(frozen=True)
class ExtractLimits:
    """Limites da extração. Os padrões são os da seção 6.1 (PDF_*)."""

    timeout_s: float = 60  # PDF_EXTRACT_TIMEOUT_S
    memory_mb: int = 1024  # PDF_EXTRACT_MEMORY_MB
    max_concurrency: int = 2  # PDF_EXTRACT_MAX_CONCURRENCY
    queue_timeout_s: float = 30  # PDF_EXTRACT_QUEUE_TIMEOUT_S
    text_max_chars: int = 1_000_000  # PDF_TEXT_MAX_CHARS
    min_text_chars: int = 100  # PDF_MIN_TEXT_CHARS
    stdout_max_bytes: int = 16 * 1024 * 1024


@dataclass(frozen=True)
class ExtractedText:
    page_count: int
    pages: list[str]  # texto normalizado por página, cortado em text_max_chars
    text_chars: int  # total real, mesmo acima do corte
    has_text: bool  # text_chars >= min_text_chars
    extract_ms: int  # duração do subprocesso (sem a espera na fila)


class ExtractionError(Exception):
    """Base dos erros de extração. `code` é o código de erro da API."""

    code = "pdf_invalid"


class PdfInvalid(ExtractionError):
    """Erro de leitura, 0 páginas, timeout, memória ou saída inválida (422)."""

    code = "pdf_invalid"


class PdfEncrypted(ExtractionError):
    """PDF protegido por senha (422)."""

    code = "pdf_encrypted"


class ExtractionBusy(ExtractionError):
    """A espera pelo semáforo passou de queue_timeout_s (503)."""

    code = "server_busy"


async def _drain(stream: asyncio.StreamReader, tail: bytearray | None = None) -> None:
    """Lê um pipe até o EOF, guardando só os últimos bytes em `tail`."""
    while chunk := await stream.read(_READ_CHUNK):
        if tail is not None:
            tail += chunk
            del tail[:-_STDERR_TAIL]


async def _reap(proc: asyncio.subprocess.Process) -> None:
    """Espera um processo já morto (kill) ser recolhido.

    O `proc.wait()` do asyncio só retorna depois que todos os pipes fecham, e
    um pipe que ninguém lê fica pausado e nunca vê o EOF. Por isso os pipes são
    esvaziados junto com a espera. O limite de tempo só existe para o caso de
    um neto ter herdado os pipes; o processo em si já recebeu SIGKILL.
    """
    try:
        await asyncio.wait_for(
            asyncio.gather(_drain(proc.stdout), _drain(proc.stderr), proc.wait()),
            _REAP_TIMEOUT_S,
        )
    except TimeoutError:
        logger.error("pdf_extract_reap_timeout pid=%d", proc.pid)


class PdfExtractor:
    """Extrai o texto de PDFs, no máximo `max_concurrency` por vez.

    `command` troca o `python -m app.documents.extract` (os testes usam um
    script que dorme ou imprime lixo). O caminho e as opções `--max-chars` e
    `--memory-mb` são acrescentados ao final.
    """

    def __init__(
        self, limits: ExtractLimits, *, command: Sequence[str] | None = None
    ) -> None:
        self._limits = limits
        self._command = (
            list(command)
            if command is not None
            else [sys.executable, "-m", "app.documents.extract"]
        )
        self._semaphore = asyncio.Semaphore(limits.max_concurrency)

    async def extract(self, path: str | os.PathLike[str]) -> ExtractedText:
        try:
            await asyncio.wait_for(
                self._semaphore.acquire(), self._limits.queue_timeout_s
            )
        except TimeoutError:
            logger.warning(
                "pdf_extract_busy queue_timeout_s=%s", self._limits.queue_timeout_s
            )
            raise ExtractionBusy() from None
        try:
            return await self._run(os.fspath(path))
        finally:
            self._semaphore.release()

    async def _run(self, path: str) -> ExtractedText:
        limits = self._limits
        args = [
            *self._command,
            path,
            "--max-chars",
            str(limits.text_max_chars),
            "--memory-mb",
            str(limits.memory_mb),
        ]
        # Ambiente mínimo: o parser não precisa (e não deve ver) as variáveis
        # da API, como LLM_API_KEY e DATABASE_URL.
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(_BACKEND_DIR)}
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=_BACKEND_DIR,
            env=env,
        )
        stderr_tail = bytearray()
        try:
            stdout, returncode = await asyncio.wait_for(
                self._communicate(proc, stderr_tail), limits.timeout_s
            )
        except TimeoutError:
            logger.warning("pdf_extract_timeout timeout_s=%s", limits.timeout_s)
            raise PdfInvalid() from None
        finally:
            # Saída antecipada (timeout ou cancelamento da requisição): mata o
            # processo e espera ele terminar, para não sobrar zumbi.
            if proc.returncode is None:
                proc.kill()
                await _reap(proc)

        extract_ms = round((time.monotonic() - started) * 1000)
        if stdout is None:
            logger.warning(
                "pdf_extract_stdout_too_large max_bytes=%d ms=%d",
                limits.stdout_max_bytes,
                extract_ms,
            )
            raise PdfInvalid()
        if returncode == _EXIT_ENCRYPTED:
            logger.info("pdf_extract_encrypted ms=%d", extract_ms)
            raise PdfEncrypted()
        if returncode != 0:
            # Negativo = morto por sinal (ex.: SIGKILL por memória, SIGSEGV).
            logger.warning(
                "pdf_extract_failed returncode=%d ms=%d stderr=%r",
                returncode,
                extract_ms,
                bytes(stderr_tail).decode("utf-8", "replace").strip(),
            )
            raise PdfInvalid()

        result = self._parse(stdout, extract_ms)
        logger.info(
            "pdf_extract_ok pages=%d chars=%d has_text=%s ms=%d",
            result.page_count,
            result.text_chars,
            result.has_text,
            extract_ms,
        )
        return result

    async def _communicate(
        self, proc: asyncio.subprocess.Process, stderr_tail: bytearray
    ) -> tuple[bytes | None, int]:
        """Lê stdout e stderr ao mesmo tempo (sem deadlock de pipe cheio) e espera
        o processo terminar. O timeout vale para tudo isso junto."""
        stdout, _ = await asyncio.gather(
            self._read_stdout(proc),
            _drain(proc.stderr, stderr_tail),
        )
        return stdout, await proc.wait()

    async def _read_stdout(self, proc: asyncio.subprocess.Process) -> bytes | None:
        """Lê o stdout inteiro, mas no máximo `stdout_max_bytes`.

        Passou do teto: mata o processo, descarta o resto até o EOF e devolve
        None. Parar de ler sem fechar o pipe faria o `proc.wait()` travar.
        """
        max_bytes = self._limits.stdout_max_bytes
        data = bytearray()
        while chunk := await proc.stdout.read(_READ_CHUNK):
            data += chunk
            if len(data) > max_bytes:
                proc.kill()
                await _drain(proc.stdout)
                return None
        return bytes(data)

    def _parse(self, stdout: bytes, extract_ms: int) -> ExtractedText:
        try:
            payload = json.loads(stdout)
            page_count = payload["page_count"]
            pages = payload["pages"]
            text_chars = payload["text_chars"]
            valid = (
                type(page_count) is int
                and page_count > 0
                and type(text_chars) is int
                and text_chars >= 0
                and isinstance(pages, list)
                and len(pages) == page_count
                and all(isinstance(p, str) for p in pages)
            )
        except (ValueError, TypeError, KeyError):
            valid = False
        if not valid:
            logger.warning("pdf_extract_bad_output bytes=%d", len(stdout))
            raise PdfInvalid()
        return ExtractedText(
            page_count=page_count,
            pages=pages,
            text_chars=text_chars,
            has_text=text_chars >= self._limits.min_text_chars,
            extract_ms=extract_ms,
        )
