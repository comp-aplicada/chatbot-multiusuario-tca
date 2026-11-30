"""Benchmark da métrica de 30 s dos resumos (spec do projeto final, seção 11.6).

Cria usuários descartáveis, envia PDFs do corpus, pede resumos e mede o
`duration_ms` gravado pela API (de `created_at` a `finished_at`, com a fila).
O tempo medido no cliente aparece só como referência.

Casos (seção 11.6):
    B1  1 documento de até 10 mil tokens estimados            máximo < 30 s
    B2  1 documento entre 70% e 95% do limite do direto       máximo < 30 s
    B3  1 documento acima do direto e até 90% do teto          mediana < 30 s
        (map-reduce, de preferência com 4 trechos ou mais)
    B4  consolidado de 3 documentos que já têm resumo          máximo < 30 s
    B5  consolidado de 3 documentos novos, sem resumo          mediana < 30 s
    B6  B2 com N usuários ao mesmo tempo (--concurrency N)    máximo < 30 s

Os documentos de cada caso são escolhidos pelos tokens estimados localmente
(PyMuPDF, a normalização da seção 6.5, passo 6, e tokens = ceil(caracteres / 3)),
não pelas páginas. O script confere a `strategy` gravada e aborta o caso se
ela não for a esperada.

Dependências: httpx e pymupdf (scripts/requirements.txt). Sem instalar nada:
    uv run --no-project --python 3.12 --with httpx --with pymupdf \
        python scripts/benchmark_resumos.py ...
ou com o venv do backend, que já tem o httpx:
    uv pip install --python backend/.venv/bin/python pymupdf
    backend/.venv/bin/python scripts/benchmark_resumos.py ...
Fixe um Python arm64 no Mac (`--python 3.12`): com um Python x86_64, o uv não
acha wheel do pymupdf e tenta compilar o MuPDF.

Usuários: cada caso cria o próprio usuário descartável (o B6, N usuários),
para que os limites de 3 resumos ativos e 50 por dia não se somem entre os
casos. Dentro de um caso, cada resumo só é pedido depois que o anterior
terminou (o B4 prepara 3 individuais de uma vez, o máximo de ativos). No fim,
os PDFs enviados são apagados (`--keep-data` para manter); os resumos ficam.

Uso:
    python scripts/benchmark_resumos.py --base-url https://fundos.dev.br --runs 5
    python scripts/benchmark_resumos.py --base-url http://localhost:8000 \
        --runs 2 --cases B1,B4 --concurrency 3 --json resultados.json
    python scripts/benchmark_resumos.py --listar-corpus   # tabela do FONTES.md

Termina com código 1 se algum caso falhar no critério, for abortado ou não
puder ser medido (sem documento na faixa, erro HTTP, resumo `failed`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import secrets
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

try:
    import httpx
    import pymupdf
except ImportError as exc:  # pragma: no cover - mensagem para quem roda
    sys.exit(
        f"Falta a dependência {exc.name!r}. Rode com "
        "`uv run --with httpx --with pymupdf python scripts/benchmark_resumos.py ...` "
        "ou instale com `pip install -r scripts/requirements.txt`."
    )

ROOT = Path(__file__).resolve().parent
DEFAULT_CORPUS = ROOT / "corpus"
FONTES = "FONTES.md"

# Padrões da seção 6.1 e limites da seção 11.6.
DEFAULT_CHARS_PER_TOKEN = 3.0
DEFAULT_DIRECT_MAX_TOKENS = 60_000
DEFAULT_CHUNK_TOKENS = 30_000
DEFAULT_DOC_MAX_TOKENS = 240_000
DEFAULT_MIN_TEXT_CHARS = 100
DAILY_LIMIT = 50
B1_MAX_TOKENS = 10_000
B2_BAND = (0.70, 0.95)
B3_DOC_MAX_SHARE = 0.90
B3_PREFERRED_CHUNKS = 4
LIMIT_S = 30.0

CASES = ("B1", "B2", "B3", "B4", "B5", "B6")
MULTI_DOCS = 3
B4_PREPARED = MULTI_DOCS  # resumos individuais gerados antes do B4

DIRECT = "direct"
MAP_REDUCE = "map_reduce"
CONSOLIDATED = "consolidated"

PASSED = "PASSOU"
FAILED = "FALHOU"
ABORTED = "ABORTADO"
NOT_MEASURED = "NÃO MEDIDO"

# Seção 6.5, passo 6: caracteres de controle (categoria Cc) exceto \t e \n.
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
SPACES = re.compile(r"[ \t]+")
SPACES_AROUND_NEWLINE = re.compile(r" ?\n ?")
BLANK_LINES = re.compile(r"\n{3,}")


# Corpus e estimativa de tokens


@dataclass
class EstimateConfig:
    chars_per_token: float
    direct_max_tokens: int
    chunk_tokens: int
    doc_max_tokens: int
    min_text_chars: int


@dataclass
class CorpusDoc:
    path: Path
    pages: int
    text_chars: int
    tokens: int
    chunks: int
    has_text: bool

    @property
    def name(self) -> str:
        return self.path.name

    def strategy(self, cfg: EstimateConfig) -> str:
        return DIRECT if self.tokens <= cfg.direct_max_tokens else MAP_REDUCE


def normalize_page(text: str) -> str:
    """Normalização da seção 6.5, passo 6, igual à de backend/app/documents/extract.py.

    Fica copiada aqui para o script rodar sem o backend; se a do extrator mudar,
    esta muda junto, senão a estimativa local deixa de bater com o text_chars.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_CHARS.sub("", text)
    text = SPACES.sub(" ", text)
    text = SPACES_AROUND_NEWLINE.sub("\n", text)
    text = BLANK_LINES.sub("\n\n", text)
    return text.strip()


def estimate_tokens(chars: int, chars_per_token: float) -> int:
    return math.ceil(chars / chars_per_token)


def estimate_chunks(page_chars: list[int], cfg: EstimateConfig) -> int:
    """Trechos do map-reduce (seção 6.6.2): páginas inteiras e consecutivas até
    `SUMMARY_CHUNK_TOKENS`; uma página maior que isso é cortada sozinha. É uma
    estimativa: ignora o cabeçalho `[páginas X a Y]` e o corte por parágrafo."""
    limit = cfg.chunk_tokens * cfg.chars_per_token
    chunks, current = 0, 0
    for chars in page_chars:
        if chars > limit:
            chunks += (1 if current else 0) + math.ceil(chars / limit)
            current = 0
            continue
        if current and current + chars > limit:
            chunks += 1
            current = 0
        current += chars
    return chunks + (1 if current else 0)


def scan_pdf(path: Path, cfg: EstimateConfig) -> CorpusDoc:
    with pymupdf.open(path) as pdf:
        page_chars = [len(normalize_page(page.get_text())) for page in pdf]
    text_chars = sum(page_chars)
    return CorpusDoc(
        path=path,
        pages=len(page_chars),
        text_chars=text_chars,
        tokens=estimate_tokens(text_chars, cfg.chars_per_token),
        chunks=estimate_chunks(page_chars, cfg),
        has_text=text_chars >= cfg.min_text_chars,
    )


def scan_corpus(corpus: Path, cfg: EstimateConfig) -> list[CorpusDoc]:
    paths = sorted(p for p in corpus.iterdir() if p.suffix.lower() == ".pdf")
    return [scan_pdf(p, cfg) for p in paths]


@dataclass
class Selection:
    """Documentos de cada caso. B6 usa o documento do B2; B4 e B5, os mesmos 3."""

    single: dict[str, CorpusDoc | None] = field(default_factory=dict)
    multi: list[CorpusDoc] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def in_band(doc: CorpusDoc, case: str, cfg: EstimateConfig) -> bool:
    if not doc.has_text:
        return False
    direct = cfg.direct_max_tokens
    if case == "B1":
        return doc.tokens <= min(B1_MAX_TOKENS, direct)
    if case == "B2":
        low, high = B2_BAND
        return low * direct <= doc.tokens <= high * direct
    if case == "B3":
        return direct < doc.tokens <= B3_DOC_MAX_SHARE * cfg.doc_max_tokens
    raise ValueError(case)


def band_text(case: str, cfg: EstimateConfig) -> str:
    direct = cfg.direct_max_tokens
    if case == "B1":
        return f"até {min(B1_MAX_TOKENS, direct)} tokens"
    if case == "B2":
        low, high = B2_BAND
        return f"de {math.ceil(low * direct)} a {math.floor(high * direct)} tokens"
    return (
        f"de {direct + 1} a {math.floor(B3_DOC_MAX_SHARE * cfg.doc_max_tokens)} tokens"
    )


def pick_auto(
    docs: list[CorpusDoc], case: str, cfg: EstimateConfig
) -> CorpusDoc | None:
    """O maior documento da faixa, o pior caso dela. No B3, entre os que têm
    pelo menos 4 trechos estimados, se houver algum."""
    candidates = [d for d in docs if in_band(d, case, cfg)]
    if case == "B3":
        preferred = [d for d in candidates if d.chunks >= B3_PREFERRED_CHUNKS]
        candidates = preferred or candidates
    return max(candidates, key=lambda d: d.tokens, default=None)


def resolve_path(value: str, corpus: Path) -> Path:
    path = Path(value)
    if not path.exists() and (corpus / value).exists():
        path = corpus / value
    if not path.exists():
        raise SystemExit(f"Arquivo não encontrado: {value}")
    return path


def select_documents(
    docs: list[CorpusDoc], cfg: EstimateConfig, args: argparse.Namespace
) -> Selection:
    selection = Selection()
    by_path = {d.path.resolve(): d for d in docs}

    def load(value: str) -> CorpusDoc:
        path = resolve_path(value, args.corpus)
        return by_path.get(path.resolve()) or scan_pdf(path, cfg)

    forced = {"B1": args.file_b1, "B2": args.file_b2, "B3": args.file_b3}
    for case, value in forced.items():
        if value:
            doc = load(value)
            if not in_band(doc, case, cfg):
                selection.warnings.append(
                    f"{case}: {doc.name} tem {doc.tokens} tokens estimados, fora da "
                    f"faixa ({band_text(case, cfg)}); usado porque foi forçado."
                )
            selection.single[case] = doc
        else:
            selection.single[case] = pick_auto(docs, case, cfg)

    if args.files_multi:
        values = [v.strip() for v in args.files_multi.split(",") if v.strip()]
        if len(values) != MULTI_DOCS:
            raise SystemExit(f"--files-multi precisa de {MULTI_DOCS} arquivos.")
        selection.multi = [load(v) for v in values]
    else:
        # B1, B2 e o maior documento direto que sobrar: um pequeno, um grande
        # e um intermediário, todos com resumo direto.
        chosen = [d for d in (selection.single["B1"], selection.single["B2"]) if d]
        rest = sorted(
            (
                d
                for d in docs
                if d.has_text
                and d.strategy(cfg) == DIRECT
                and all(d.path != c.path for c in chosen)
            ),
            key=lambda d: d.tokens,
            reverse=True,
        )
        chosen += rest[: MULTI_DOCS - len(chosen)]
        if chosen and len(chosen) < MULTI_DOCS:
            selection.warnings.append(
                f"B4/B5: só {len(chosen)} documento(s) de resumo direto no corpus; "
                "os que faltam são cópias dos primeiros (enviados de novo)."
            )
            chosen += [chosen[i % len(chosen)] for i in range(MULTI_DOCS - len(chosen))]
        selection.multi = chosen
    for doc in selection.multi:
        if doc.strategy(cfg) != DIRECT:
            selection.warnings.append(
                f"B4/B5: {doc.name} passa do limite do direto; o filho do B5 será "
                "map-reduce."
            )
    return selection


def cases_of(doc: CorpusDoc, selection: Selection) -> list[str]:
    cases = [c for c, d in selection.single.items() if d and d.path == doc.path]
    if "B2" in cases:
        cases.append("B6")
    if any(d.path == doc.path for d in selection.multi):
        cases += ["B4", "B5"]
    return sorted(cases)


# Modo --listar-corpus


def read_sources(corpus: Path) -> dict[str, tuple[str, str]]:
    """Origem e licença já preenchidas no FONTES.md, por nome de arquivo."""
    path = corpus / FONTES
    if not path.exists():
        return {}
    sources: dict[str, tuple[str, str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or not line.lstrip().startswith("|"):
            continue
        # A linha de exemplo ("`exemplo.pdf` (exemplo, apagar)") não termina
        # em .pdf e fica de fora.
        name = cells[0].strip("`* ")
        if name.lower().endswith(".pdf"):
            sources[name] = (cells[1], cells[2])
    return sources


def print_corpus_table(
    docs: list[CorpusDoc], selection: Selection, cfg: EstimateConfig, corpus: Path
) -> None:
    sources = read_sources(corpus)
    print(
        f"Estimativa: tokens = ceil(text_chars / {cfg.chars_per_token:g}); direto até "
        f"{cfg.direct_max_tokens}, trecho de {cfg.chunk_tokens}, teto de "
        f"{cfg.doc_max_tokens} tokens.\n"
    )
    print(
        "| Arquivo | Origem (URL) | Licença | Páginas | text_chars "
        "| Tokens estimados | Caso |"
    )
    print("|---|---|---|---:|---:|---:|---|")
    for doc in docs:
        origin, license_ = sources.get(doc.name, ("", ""))
        cases = ", ".join(cases_of(doc, selection)) or "—"
        if not doc.has_text:
            cases = "sem texto"
        elif doc.strategy(cfg) == MAP_REDUCE:
            cases += f" ({doc.chunks} trechos)"
        print(
            f"| `{doc.name}` | {origin} | {license_} | {doc.pages} | {doc.text_chars} "
            f"| {doc.tokens} | {cases} |"
        )
    for warning in selection.warnings:
        print(f"\nAviso: {warning}", file=sys.stderr)
    for case in ("B1", "B2", "B3"):
        if selection.single.get(case) is None:
            print(
                f"Aviso: nenhum PDF na faixa do {case} ({band_text(case, cfg)}).",
                file=sys.stderr,
            )


# Cliente da API


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code} {message}".strip())
        self.status = status
        self.code = code


class CaseAborted(Exception):
    pass


def api_error(response: httpx.Response) -> ApiError:
    try:
        error = response.json().get("error", {})
        return ApiError(
            response.status_code, error.get("code", ""), error.get("message", "")
        )
    except ValueError:
        return ApiError(response.status_code, "", response.text[:80])


class BenchUser:
    """Um usuário descartável, com o próprio cookie `tca_session`."""

    def __init__(self, label: str, args: argparse.Namespace) -> None:
        self.args = args
        suffix = secrets.token_hex(4)
        self.username = f"bench_{label.lower()}_{suffix}"
        self.client = httpx.AsyncClient(
            base_url=args.base_url,
            timeout=args.timeout,
            headers={"Origin": args.origin},
        )
        self.uploaded: list[str] = []

    async def call(
        self, method: str, path: str, expected: int, **kwargs
    ) -> httpx.Response:
        try:
            response = await self.client.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise ApiError(0, "network_error", type(exc).__name__) from exc
        if response.status_code != expected:
            raise api_error(response)
        return response

    async def register(self) -> None:
        form = {
            "full_name": f"Benchmark {self.username}",
            "username": self.username,
            "email": f"{self.username.replace('_', '-')}@example.com",
            "password": secrets.token_urlsafe(18),
        }
        # O cadastro é multipart (seção 7.2): campos sem nome de arquivo.
        files = {name: (None, value) for name, value in form.items()}
        await self.call("POST", "/api/auth/register", 201, files=files)

    async def upload(self, doc: CorpusDoc) -> str:
        files = {"file": (doc.name, doc.path.read_bytes(), "application/pdf")}
        response = await self.call("POST", "/api/documents", 201, files=files)
        document_id = response.json()["document"]["id"]
        self.uploaded.append(document_id)
        return document_id

    async def create_summary(self, document_ids: list[str]) -> dict:
        response = await self.call(
            "POST", "/api/summaries", 202, json={"document_ids": document_ids}
        )
        return response.json()["summary"]

    async def wait_summary(self, summary_id: str) -> dict:
        deadline = time.monotonic() + self.args.summary_timeout
        while True:
            response = await self.call("GET", f"/api/summaries/{summary_id}", 200)
            summary = response.json()["summary"]
            if summary["status"] in ("done", "failed"):
                return summary
            if time.monotonic() > deadline:
                raise ApiError(0, "client_timeout", f"resumo {summary_id[:8]} sem fim")
            await asyncio.sleep(self.args.poll_interval)

    async def document_summaries(self, document_id: str) -> list[dict]:
        response = await self.call("GET", f"/api/documents/{document_id}", 200)
        return response.json()["summaries"]

    async def cleanup(self) -> None:
        """Apaga os PDFs enviados (os resumos ficam) e encerra a sessão."""
        if not self.args.keep_data:
            for document_id in self.uploaded:
                try:
                    await self.call("DELETE", f"/api/documents/{document_id}", 204)
                except ApiError:
                    pass
        try:
            await self.call("POST", "/api/auth/logout", 204)
        except ApiError:
            pass
        await self.client.aclose()


# Medição


@dataclass
class Sample:
    case: str
    run: int
    user: str
    summary_id: str = ""
    status: str = ""
    strategy: str | None = None
    duration_ms: int | None = None
    client_s: float = 0.0
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str = ""


@dataclass
class CaseResult:
    case: str
    criterion: str  # "max" ou "median"
    expected_strategy: str
    files: list[str]
    samples: list[Sample] = field(default_factory=list)
    problem: str = ""  # motivo de ABORTADO ou NÃO MEDIDO
    aborted: bool = False
    notes: list[str] = field(default_factory=list)

    def durations_s(self) -> list[float]:
        return [
            s.duration_ms / 1000
            for s in self.samples
            if s.status == "done" and s.duration_ms is not None
        ]

    @property
    def median_s(self) -> float | None:
        values = self.durations_s()
        return statistics.median(values) if values else None

    @property
    def max_s(self) -> float | None:
        values = self.durations_s()
        return max(values) if values else None

    @property
    def verdict(self) -> str:
        if self.aborted:
            return ABORTED
        if self.problem or not self.samples:
            return NOT_MEASURED
        if any(s.status != "done" for s in self.samples):
            return FAILED
        value = self.max_s if self.criterion == "max" else self.median_s
        return PASSED if value is not None and value < LIMIT_S else FAILED


async def measure(
    user: BenchUser, case: str, run: int, document_ids: list[str], expected: str
) -> Sample:
    sample = Sample(case=case, run=run, user=user.username)
    start = time.perf_counter()
    try:
        created = await user.create_summary(document_ids)
        sample.summary_id = created["id"]
        summary = await user.wait_summary(sample.summary_id)
    except ApiError as exc:
        sample.status, sample.error = "error", str(exc)
        sample.client_s = time.perf_counter() - start
        return sample
    sample.client_s = time.perf_counter() - start
    sample.status = summary["status"]
    sample.strategy = summary.get("strategy")
    sample.duration_ms = summary.get("duration_ms")
    sample.llm_calls = summary.get("llm_calls") or 0
    sample.prompt_tokens = summary.get("prompt_tokens") or 0
    sample.completion_tokens = summary.get("completion_tokens") or 0
    if summary["status"] == "failed":
        sample.error = (summary.get("error") or {}).get("code", "failed")
    return sample


def log_sample(sample: Sample, runs: int) -> None:
    duration = (
        "-" if sample.duration_ms is None else f"{sample.duration_ms / 1000:.1f}s"
    )
    detail = sample.error or (
        f"{sample.strategy} {sample.llm_calls} chamada(s) "
        f"{sample.prompt_tokens}/{sample.completion_tokens} tokens"
    )
    print(
        f"  {sample.case} execução {sample.run}/{runs} {sample.user}: {sample.status} "
        f"{duration} (cliente {sample.client_s:.1f}s) {detail}",
        flush=True,
    )


def check_strategy(result: CaseResult, sample: Sample) -> None:
    """Seção 11.6: a `strategy` gravada precisa ser a esperada."""
    if sample.status == "done" and sample.strategy != result.expected_strategy:
        raise CaseAborted(
            f"strategy {sample.strategy!r} na execução {sample.run}, "
            f"esperada {result.expected_strategy!r}"
        )


async def run_single_case(
    case: str, doc: CorpusDoc, args: argparse.Namespace, cfg: EstimateConfig
) -> CaseResult:
    """B1, B2 e B3: um documento, um resumo por execução, um após o outro."""
    result = CaseResult(
        case=case,
        criterion="median" if case == "B3" else "max",
        expected_strategy=doc.strategy(cfg),
        files=[doc.name],
    )
    user = BenchUser(case, args)
    try:
        await user.register()
        document_id = await user.upload(doc)
        for run in range(1, args.runs + 1):
            sample = await measure(
                user, case, run, [document_id], result.expected_strategy
            )
            result.samples.append(sample)
            log_sample(sample, args.runs)
            check_strategy(result, sample)
    except CaseAborted as exc:
        result.aborted, result.problem = True, str(exc)
    except ApiError as exc:
        result.problem = str(exc)
    finally:
        await user.cleanup()
    return result


async def singles_of(user: BenchUser, document_id: str) -> list[dict]:
    return [
        s for s in await user.document_summaries(document_id) if s["kind"] == "single"
    ]


async def run_b4(
    docs: list[CorpusDoc], args: argparse.Namespace, cfg: EstimateConfig
) -> CaseResult:
    """Consolidado com reaproveitamento: os 3 individuais são gerados antes."""
    result = CaseResult(
        case="B4",
        criterion="max",
        expected_strategy=CONSOLIDATED,
        files=[d.name for d in docs],
    )
    user = BenchUser("B4", args)
    try:
        await user.register()
        document_ids = [await user.upload(d) for d in docs]
        # 3 pedidos de uma vez: exatamente o SUMMARY_MAX_ACTIVE_PER_USER.
        prepared = await asyncio.gather(
            *(
                measure(user, "B4-prep", i, [doc_id], d.strategy(cfg))
                for i, (doc_id, d) in enumerate(zip(document_ids, docs), start=1)
            )
        )
        for sample in prepared:
            log_sample(sample, len(docs))
        if any(s.status != "done" for s in prepared):
            raise CaseAborted("um resumo individual preparado não terminou em done")
        expected_singles = {
            doc_id: {s["id"] for s in await singles_of(user, doc_id)}
            for doc_id in document_ids
        }
        result.notes.append(
            "individuais preparados em "
            + ", ".join(f"{s.duration_ms / 1000:.1f}s" for s in prepared)
        )
        for run in range(1, args.runs + 1):
            sample = await measure(user, "B4", run, document_ids, CONSOLIDATED)
            result.samples.append(sample)
            log_sample(sample, args.runs)
            check_strategy(result, sample)
            for doc_id, doc in zip(document_ids, docs):
                found = {s["id"] for s in await singles_of(user, doc_id)}
                if found != expected_singles[doc_id]:
                    raise CaseAborted(
                        f"{doc.name} ganhou {len(found - expected_singles[doc_id])} "
                        f"resumo(s) single novo(s) na execução {run}: o consolidado "
                        "não reaproveitou o individual"
                    )
    except CaseAborted as exc:
        result.aborted, result.problem = True, str(exc)
    except ApiError as exc:
        result.problem = str(exc)
    finally:
        await user.cleanup()
    return result


async def run_b5(
    docs: list[CorpusDoc], args: argparse.Namespace, cfg: EstimateConfig
) -> CaseResult:
    """Consolidado sem reaproveitamento: cópias novas dos PDFs a cada execução."""
    result = CaseResult(
        case="B5",
        criterion="median",
        expected_strategy=CONSOLIDATED,
        files=[d.name for d in docs],
    )
    user = BenchUser("B5", args)
    try:
        await user.register()
        for run in range(1, args.runs + 1):
            document_ids = [await user.upload(d) for d in docs]
            sample = await measure(user, "B5", run, document_ids, CONSOLIDATED)
            result.samples.append(sample)
            log_sample(sample, args.runs)
            check_strategy(result, sample)
            for doc_id, doc in zip(document_ids, docs):
                singles = await singles_of(user, doc_id)
                if len(singles) != 1:
                    raise CaseAborted(
                        f"{doc.name} ganhou {len(singles)} resumo(s) single filho(s) "
                        f"na execução {run}, esperado exatamente 1"
                    )
                if singles[0]["status"] != "done" and sample.status == "done":
                    raise CaseAborted(
                        f"filho de {doc.name} em {singles[0]['status']} com o "
                        "consolidado já em done"
                    )
            # Libera a cota: as cópias da próxima execução são outras.
            if not args.keep_data:
                for doc_id in document_ids:
                    try:
                        await user.call("DELETE", f"/api/documents/{doc_id}", 204)
                        user.uploaded.remove(doc_id)
                    except ApiError:
                        pass
    except CaseAborted as exc:
        result.aborted, result.problem = True, str(exc)
    except ApiError as exc:
        result.problem = str(exc)
    finally:
        await user.cleanup()
    return result


async def run_b6(
    doc: CorpusDoc, args: argparse.Namespace, cfg: EstimateConfig
) -> CaseResult:
    """B2 com N usuários pedindo o resumo ao mesmo tempo."""
    result = CaseResult(
        case="B6",
        criterion="max",
        expected_strategy=doc.strategy(cfg),
        files=[doc.name],
        notes=[f"{args.concurrency} usuário(s) simultâneo(s)"],
    )
    users = [BenchUser(f"B6_{i}", args) for i in range(1, args.concurrency + 1)]
    try:
        for user in users:
            await user.register()
        document_ids = await asyncio.gather(*(u.upload(doc) for u in users))
        for run in range(1, args.runs + 1):
            samples = await asyncio.gather(
                *(
                    measure(u, "B6", run, [doc_id], result.expected_strategy)
                    for u, doc_id in zip(users, document_ids)
                )
            )
            for sample in samples:
                result.samples.append(sample)
                log_sample(sample, args.runs)
            for sample in samples:
                check_strategy(result, sample)
    except CaseAborted as exc:
        result.aborted, result.problem = True, str(exc)
    except ApiError as exc:
        result.problem = str(exc)
    finally:
        await asyncio.gather(*(u.cleanup() for u in users))
    return result


async def check_health(args: argparse.Namespace) -> str:
    async with httpx.AsyncClient(
        base_url=args.base_url, timeout=args.timeout
    ) as client:
        try:
            response = await client.get("/api/health")
        except httpx.RequestError as exc:
            raise SystemExit(f"API fora do ar: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise SystemExit(f"/api/health respondeu {response.status_code}")
    return response.json().get("model", "?")


async def run_cases(
    args: argparse.Namespace, selection: Selection, cfg: EstimateConfig
) -> list[CaseResult]:
    results: list[CaseResult] = []
    for case in args.cases:
        print(f"\n{case}", flush=True)
        if case in ("B1", "B2", "B3", "B6"):
            doc = selection.single["B2" if case == "B6" else case]
            if doc is None:
                band = band_text("B2" if case == "B6" else case, cfg)
                results.append(
                    CaseResult(
                        case=case,
                        criterion="median" if case == "B3" else "max",
                        expected_strategy=MAP_REDUCE if case == "B3" else DIRECT,
                        files=[],
                        problem=f"nenhum PDF do corpus na faixa ({band})",
                    )
                )
                print(f"  {results[-1].problem}")
                continue
            if case == "B6":
                results.append(await run_b6(doc, args, cfg))
            else:
                results.append(await run_single_case(case, doc, args, cfg))
        else:
            if len(selection.multi) < MULTI_DOCS:
                results.append(
                    CaseResult(
                        case=case,
                        criterion="max" if case == "B4" else "median",
                        expected_strategy=CONSOLIDATED,
                        files=[],
                        problem="sem 3 documentos de resumo direto no corpus",
                    )
                )
                print(f"  {results[-1].problem}")
                continue
            runner = run_b4 if case == "B4" else run_b5
            results.append(await runner(selection.multi, args, cfg))
        if results[-1].problem:
            print(f"  {results[-1].verdict}: {results[-1].problem}")
    return results


# Saída


def seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}s"


def distinct(values: list) -> str:
    unique = sorted({str(v) for v in values if v is not None})
    return "/".join(unique) if unique else "-"


def print_results(results: list[CaseResult]) -> None:
    header = (
        "Caso",
        "Execuções",
        "Mediana",
        "Máximo",
        "Máx. cliente",
        "Estratégia",
        "Chamadas",
        "Tokens (ent./saída, mediana)",
        "Critério",
        "Resultado",
    )
    rows = []
    for r in results:
        done = [s for s in r.samples if s.status == "done"]
        tokens = (
            f"{statistics.median(s.prompt_tokens for s in done):.0f}/"
            f"{statistics.median(s.completion_tokens for s in done):.0f}"
            if done
            else "-"
        )
        client_max = max((s.client_s for s in r.samples), default=None)
        criterion = "máximo" if r.criterion == "max" else "mediana"
        rows.append(
            (
                r.case,
                f"{len(done)}/{len(r.samples)}",
                seconds(r.median_s),
                seconds(r.max_s),
                seconds(client_max),
                distinct([s.strategy for s in done]),
                distinct([s.llm_calls for s in done]),
                tokens,
                f"{criterion} < {LIMIT_S:.0f}s",
                r.verdict,
            )
        )
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]

    def fmt(row: tuple[str, ...]) -> str:
        return "  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip()

    print(fmt(header))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print(fmt(row))
    print()
    for r in results:
        files = ", ".join(r.files) or "-"
        extra = "; ".join([*r.notes, *([r.problem] if r.problem else [])])
        failures = [f"exec. {s.run} {s.user}: {s.error}" for s in r.samples if s.error]
        print(f"{r.case}: {files}" + (f" | {extra}" if extra else ""))
        for failure in failures:
            print(f"    {failure}")


def save_json(
    path: Path,
    args: argparse.Namespace,
    cfg: EstimateConfig,
    model: str,
    selection: Selection,
    results: list[CaseResult],
) -> None:
    def doc_json(doc: CorpusDoc | None) -> dict | None:
        if doc is None:
            return None
        data = asdict(doc)
        data["path"] = str(doc.path)
        return data

    payload = {
        "base_url": args.base_url,
        "model": model,
        "runs": args.runs,
        "concurrency": args.concurrency,
        "estimate": asdict(cfg),
        "selection": {
            **{case: doc_json(doc) for case, doc in selection.single.items()},
            "multi": [doc_json(d) for d in selection.multi],
            "warnings": selection.warnings,
        },
        "results": [
            {
                **asdict(r),
                "median_s": r.median_s,
                "max_s": r.max_s,
                "verdict": r.verdict,
            }
            for r in results
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def print_selection(
    selection: Selection, cfg: EstimateConfig, cases: list[str]
) -> None:
    print("Documentos escolhidos (tokens estimados):")
    for case in ("B1", "B2", "B3"):
        if case not in cases and not (case == "B2" and "B6" in cases):
            continue
        doc = selection.single.get(case)
        if doc is None:
            print(f"  {case}: nenhum na faixa ({band_text(case, cfg)})")
            continue
        chunks = f", {doc.chunks} trechos" if doc.strategy(cfg) == MAP_REDUCE else ""
        print(
            f"  {case}{'/B6' if case == 'B2' else ''}: {doc.name} "
            f"({doc.pages} págs., {doc.tokens} tokens{chunks}, {doc.strategy(cfg)})"
        )
    if "B4" in cases or "B5" in cases:
        names = ", ".join(f"{d.name} ({d.tokens})" for d in selection.multi) or "nenhum"
        print(f"  B4/B5: {names}")
    for warning in selection.warnings:
        print(f"  Aviso: {warning}")


# Linha de comando


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base-url",
        help="URL do servidor, ex.: https://fundos.dev.br ou http://localhost:8000",
    )
    parser.add_argument(
        "--origin",
        help="header Origin dos POST e DELETE (padrão: a origem do --base-url); "
        "precisa ser igual ao APP_ORIGIN da API",
    )
    parser.add_argument(
        "--runs", type=int, default=5, help="execuções por caso (padrão: 5)"
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=3,
        help="usuários simultâneos no B6 (padrão: 3)",
    )
    parser.add_argument(
        "--cases",
        default=",".join(CASES),
        help="casos a rodar (padrão: B1,B2,B3,B4,B5,B6)",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_CORPUS,
        help="pasta dos PDFs (padrão: scripts/corpus)",
    )
    parser.add_argument(
        "--listar-corpus",
        action="store_true",
        help="só imprime a tabela do corpus para o FONTES.md, sem chamar a API",
    )
    parser.add_argument(
        "--json", type=Path, help="salva os resultados brutos neste arquivo"
    )
    parser.add_argument("--file-b1", help="força o PDF do B1")
    parser.add_argument("--file-b2", help="força o PDF do B2 (e do B6)")
    parser.add_argument("--file-b3", help="força o PDF do B3")
    parser.add_argument(
        "--files-multi", help="força os 3 PDFs do B4 e do B5, separados por vírgula"
    )
    parser.add_argument(
        "--chars-per-token",
        type=float,
        default=DEFAULT_CHARS_PER_TOKEN,
        help="divisor da estimativa de tokens (padrão: 3)",
    )
    parser.add_argument(
        "--direct-max-tokens",
        type=int,
        default=DEFAULT_DIRECT_MAX_TOKENS,
        help="SUMMARY_DIRECT_MAX_TOKENS da API (padrão: 60000)",
    )
    parser.add_argument(
        "--chunk-tokens",
        type=int,
        default=DEFAULT_CHUNK_TOKENS,
        help="SUMMARY_CHUNK_TOKENS da API (padrão: 30000)",
    )
    parser.add_argument(
        "--doc-max-tokens",
        type=int,
        default=DEFAULT_DOC_MAX_TOKENS,
        help="SUMMARY_DOC_MAX_TOKENS da API (padrão: 240000)",
    )
    parser.add_argument(
        "--min-text-chars",
        type=int,
        default=DEFAULT_MIN_TEXT_CHARS,
        help="PDF_MIN_TEXT_CHARS da API (padrão: 100)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=0.5,
        help="intervalo da consulta do status (padrão: 0,5 s)",
    )
    parser.add_argument(
        "--summary-timeout",
        type=float,
        default=240.0,
        help="espera máxima por um resumo no cliente (padrão: 240 s)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="timeout de cada requisição (padrão: 120 s)",
    )
    parser.add_argument(
        "--keep-data",
        action="store_true",
        help="não apaga os PDFs enviados no fim (os resumos ficam de qualquer jeito)",
    )
    args = parser.parse_args(argv)

    if not args.corpus.is_dir():
        parser.error(f"pasta do corpus não encontrada: {args.corpus}")
    if args.listar_corpus:
        return args
    if not args.base_url:
        parser.error("--base-url é obrigatório (exceto com --listar-corpus)")
    args.base_url = args.base_url.rstrip("/")
    if not args.origin:
        parsed = urlparse(args.base_url)
        args.origin = f"{parsed.scheme}://{parsed.netloc}"
    args.cases = [c.strip().upper() for c in args.cases.split(",") if c.strip()]
    unknown = [c for c in args.cases if c not in CASES]
    if unknown or not args.cases:
        parser.error(
            f"casos desconhecidos: {', '.join(unknown)}; use {','.join(CASES)}"
        )
    # Cada caso tem o próprio usuário; o B4 gasta 3 pedidos a mais na preparação.
    max_runs = DAILY_LIMIT - B4_PREPARED
    if not 1 <= args.runs <= max_runs:
        parser.error(
            f"--runs deve estar entre 1 e {max_runs} (limite diário de {DAILY_LIMIT})"
        )
    if not 1 <= args.concurrency <= 10:
        parser.error("--concurrency deve estar entre 1 e 10")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = EstimateConfig(
        chars_per_token=args.chars_per_token,
        direct_max_tokens=args.direct_max_tokens,
        chunk_tokens=args.chunk_tokens,
        doc_max_tokens=args.doc_max_tokens,
        min_text_chars=args.min_text_chars,
    )
    docs = scan_corpus(args.corpus, cfg)
    selection = select_documents(docs, cfg, args)
    if args.listar_corpus:
        print_corpus_table(docs, selection, cfg, args.corpus)
        return 0

    model = asyncio.run(check_health(args))
    print(
        f"Benchmark contra {args.base_url} (modelo {model}), {args.runs} execução(ões) "
        f"por caso, casos {','.join(args.cases)}\n"
    )
    print_selection(selection, cfg, args.cases)

    start = time.perf_counter()
    results = asyncio.run(run_cases(args, selection, cfg))
    elapsed = time.perf_counter() - start

    print()
    print_results(results)
    passed = sum(r.verdict == PASSED for r in results)
    print(f"\n{passed}/{len(results)} caso(s) passaram | tempo total {elapsed:.0f}s")
    if args.json:
        save_json(args.json, args, cfg, model, selection, results)
        print(f"Resultados brutos em {args.json}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
