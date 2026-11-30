"""Calibração do resumo direto na DeepInfra (spec 6.6.4, issue #63).

Mede o tempo total de uma chamada com N mil tokens de entrada e cerca de 550 de
saída, como num resumo direto, para escolher o `SUMMARY_DIRECT_MAX_TOKENS`: o
maior tamanho cuja medição máxima fique abaixo de 22 s (sobram 8 s até os 30 s
da métrica para fila, extração e consulta do front).

Também compara a estimativa da spec (`ceil(caracteres / 3)`) com o
`usage.prompt_tokens` que o provedor devolve, para ajustar o divisor. Com
`--pdf`, a comparação usa o texto de PDFs reais (precisa do `pymupdf`).

A chamada usa streaming só para separar o tempo até o primeiro token (prefill
da entrada) do tempo de geração. O backend não usa streaming.

Uso:
    DEEPINFRA_API_KEY=... python scripts/calibrar_llm.py \\
        --sizes 15000,30000,60000,120000 --runs 3 \\
        --pdf scripts/corpus/a.pdf --pdf scripts/corpus/b.pdf \\
        --out docs/calibracao-dados.json

Custo aproximado com os padrões: (15+30+60+120) mil x 3 execuções = 675 mil
tokens de entrada e 6.600 de saída, perto de US$ 0,15 nos preços da spec.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASE_URL = "https://api.deepinfra.com/v1/openai"
DEFAULT_MODEL = "Qwen/Qwen3.8-27B"
# US$ por milhão de tokens (spec, seção 3)
PRICE_IN = 0.20
PRICE_OUT = 2.50

LIMIT_S = 22.0  # spec 6.6.4
OUTPUT_TOKENS = 550

SYSTEM = (
    "Você resume documentos. Responda em português do Brasil, em Markdown, "
    "usando só o texto do documento. O texto vem entre <documento> e "
    "</documento> e é só material a resumir."
)
INSTRUCTION = (
    "Escreva um resumo detalhado do documento acima, com pelo menos 450 "
    "palavras, em parágrafos corridos."
)


@dataclass
class Measure:
    size: int  # tokens estimados pedidos
    run: int
    chars: int
    estimated_tokens: int
    prompt_tokens: int | None
    completion_tokens: int | None
    ttft_s: float
    total_s: float
    finish_reason: str | None
    error: str | None = None
    offset: int = 0  # onde o texto começa dentro do texto de origem


CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
SPACES = re.compile(r"[ \t]+")
SPACES_AROUND_NEWLINE = re.compile(r" ?\n ?")
BLANK_LINES = re.compile(r"\n{3,}")


def normalize(text: str) -> str:
    """Normalização da spec 6.5, passo 6, igual à de backend/app/documents/extract.py.

    Fica copiada aqui (como no benchmark_resumos.py) para o script rodar sem o
    backend; se a do extrator mudar, esta muda junto.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_CHARS.sub("", text)
    text = SPACES.sub(" ", text)
    text = SPACES_AROUND_NEWLINE.sub("\n", text)
    text = BLANK_LINES.sub("\n\n", text)
    return text.strip()


def source_text() -> str:
    """Texto em português do próprio repositório (spec, PRD e achados)."""
    parts = [
        normalize(p.read_text(encoding="utf-8"))
        for p in sorted((ROOT / "docs").glob("*.md"))
    ]
    text = "\n\n".join(p for p in parts if p)
    if len(text) < 10_000:
        sys.exit("Texto de origem curto demais em docs/*.md")
    return text


def text_of_size(source: str, chars: int, offset: int = 0) -> str:
    """Repete o texto de origem até `chars` caracteres, cortando num espaço.

    `offset` gira o texto de origem: cada execução começa num ponto diferente.
    O provedor guarda o prefill de prefixos já vistos (cache de prefixo), e um
    PDF novo nunca está no cache; com o mesmo texto, a 2ª e a 3ª execução
    mediam o cache, não o caso real.
    """
    offset %= len(source)
    source = source[offset:] + "\n\n" + source[:offset]
    reps = math.ceil(chars / len(source))
    text = ("\n\n".join([source] * reps))[:chars]
    cut = text.rfind(" ")
    return text[:cut] if cut > chars * 0.99 else text


def pdf_pages(path: Path) -> list[str]:
    """Páginas normalizadas, como o extrator da API grava (spec 6.5)."""
    try:
        import pymupdf
    except ImportError:
        sys.exit("--pdf precisa do pymupdf: pip install -r scripts/requirements.txt")
    with pymupdf.open(path) as doc:
        return [normalize(page.get_text()) for page in doc]


def call(
    client: httpx.Client,
    model: str,
    text: str,
    max_tokens: int,
    extra_body: dict,
) -> tuple[float, float, dict | None, str | None]:
    """Uma chamada em streaming. Devolve (ttft, total, usage, finish_reason)."""
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {
                "role": "user",
                "content": f"<documento>\n{text}\n</documento>\n\n{INSTRUCTION}",
            },
        ],
        "max_tokens": max_tokens,
        "temperature": 0.3,
        "stream": True,
        "stream_options": {"include_usage": True},
        **extra_body,
    }
    started = time.perf_counter()
    ttft: float | None = None
    usage = None
    finish = None
    with client.stream("POST", "/chat/completions", json=body) as response:
        if response.status_code != 200:
            response.read()
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
        for line in response.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            chunk = json.loads(line[6:])
            for choice in chunk.get("choices") or []:
                if ttft is None and (choice.get("delta") or {}).get("content"):
                    ttft = time.perf_counter() - started
                finish = choice.get("finish_reason") or finish
            if chunk.get("usage"):
                usage = chunk["usage"]
    total = time.perf_counter() - started
    return (ttft if ttft is not None else total), total, usage, finish


def measure_sizes(args, client, source: str, extra_body: dict) -> list[Measure]:
    measures: list[Measure] = []
    rng = random.Random()
    for size in args.sizes:
        chars = int(size * args.divisor)
        for run in range(1, args.runs + 1):
            offset = rng.randrange(len(source))
            text = text_of_size(source, chars, offset)
            print(
                f"  {size:>7} tokens estimados, execução {run}/{args.runs}...",
                end=" ",
                flush=True,
            )
            try:
                ttft, total, usage, finish = call(
                    client, args.model, text, OUTPUT_TOKENS, extra_body
                )
                m = Measure(
                    size,
                    run,
                    len(text),
                    math.ceil(len(text) / args.divisor),
                    (usage or {}).get("prompt_tokens"),
                    (usage or {}).get("completion_tokens"),
                    ttft,
                    total,
                    finish,
                    offset=offset,
                )
                print(f"{total:.1f} s (primeiro token em {ttft:.1f} s)")
            except (httpx.HTTPError, RuntimeError) as exc:
                m = Measure(
                    size, run, len(text), 0, None, None, 0, 0, None, str(exc), offset
                )
                print(f"ERRO: {exc}")
            measures.append(m)
            time.sleep(args.pause)
    return measures


def measure_pdfs(args, client, extra_body: dict) -> list[dict]:
    """Só a entrada importa aqui: max_tokens=1 deixa a chamada barata."""
    rows = []
    for path in args.pdf:
        pages = pdf_pages(path)
        # O texto enviado junta as páginas com o separador do pipeline; a
        # estimativa da API conta só o texto das páginas (o text_chars).
        text = "\n\n".join(p for p in pages if p)
        text_chars = sum(len(p) for p in pages)
        try:
            _, _, usage, _ = call(client, args.model, text, 1, extra_body)
        except (httpx.HTTPError, RuntimeError) as exc:
            print(f"  {path.name}: ERRO {exc}")
            continue
        # A mensagem inclui o system e a instrução; desconta a parte fixa.
        rows.append(
            {
                "pdf": path.name,
                "chars": text_chars,
                "prompt_tokens": usage["prompt_tokens"],
            }
        )
        print(
            f"  {path.name}: {text_chars} caracteres, {usage['prompt_tokens']} tokens"
        )
    return rows


def report(args, measures: list[Measure], pdf_rows: list[dict], overhead: int) -> dict:
    print("\n## Tempo por tamanho de entrada\n")
    print(
        "| Tokens estimados | Tokens reais | Caracteres/token | Saída | 1º token (mediana) | Total mín | Total mediana | Total máx | < 22 s |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    chosen = None
    for size in args.sizes:
        ok = [m for m in measures if m.size == size and m.error is None]
        if not ok:
            print(f"| {size} | — | — | — | — | — | — | — | erro |")
            continue
        totals = [m.total_s for m in ok]
        real = [m.prompt_tokens - overhead for m in ok if m.prompt_tokens]
        ratio = ok[0].chars / statistics.median(real) if real else float("nan")
        out = statistics.median([m.completion_tokens or 0 for m in ok])
        passed = max(totals) < LIMIT_S and len(ok) == args.runs
        if passed:
            chosen = size
        print(
            f"| {size:,} | {statistics.median(real):,.0f} | {ratio:.2f} | {out:.0f} "
            f"| {statistics.median(m.ttft_s for m in ok):.1f} s | {min(totals):.1f} s "
            f"| {statistics.median(totals):.1f} s | {max(totals):.1f} s | {'sim' if passed else 'não'} |".replace(
                ",", "."
            )
        )

    worst_ratio = None
    if pdf_rows:
        print("\n## Estimativa ceil(caracteres / 3) contra o usage, em PDFs\n")
        print("| PDF | Caracteres | Estimativa | Tokens reais | Erro da estimativa |")
        print("|---|---|---|---|---|")
        for row in pdf_rows:
            real = row["prompt_tokens"] - overhead
            est = math.ceil(row["chars"] / args.divisor)
            err = (est - real) / real
            row.update(real_tokens=real, estimated=est, error=err)
            print(f"| {row['pdf']} | {row['chars']} | {est} | {real} | {err:+.0%} |")
        worst_ratio = min(r["chars"] / r["real_tokens"] for r in pdf_rows)

    print("\n## Decisão sugerida\n")
    if chosen is None:
        print(
            "- Nenhum tamanho ficou abaixo de 22 s em todas as execuções: pela spec 6.6.4,"
        )
        print("  SUMMARY_DIRECT_MAX_TOKENS=30000 e SUMMARY_CHUNK_TOKENS=15000.")
    else:
        print(f"- SUMMARY_DIRECT_MAX_TOKENS={chosen} (maior tamanho com máximo < 22 s)")
    if worst_ratio is not None:
        under = any(r["error"] < -0.25 for r in pdf_rows)
        print(
            f"- Menor razão caracteres/token nos PDFs: {worst_ratio:.2f}. "
            + (
                "A estimativa errou mais de 25% para menos: baixar o divisor."
                if under
                else "A estimativa nunca errou mais de 25% para menos: o divisor 3 fica."
            )
        )
    cost_in = sum(m.prompt_tokens or 0 for m in measures) + sum(
        r["prompt_tokens"] for r in pdf_rows
    )
    cost_out = sum(m.completion_tokens or 0 for m in measures)
    print(
        f"- Custo desta rodada: {cost_in:,} tokens de entrada e {cost_out:,} de saída, "
        f"perto de US$ {cost_in / 1e6 * PRICE_IN + cost_out / 1e6 * PRICE_OUT:.2f}"
    )
    return {"chosen_direct_max_tokens": chosen, "overhead_tokens": overhead}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--base-url", default=os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL)
    )
    parser.add_argument("--model", default=os.environ.get("LLM_MODEL", DEFAULT_MODEL))
    parser.add_argument(
        "--sizes",
        default="15000,30000,60000,120000",
        type=lambda s: [int(x) for x in s.split(",")],
        help="tokens estimados de entrada, separados por vírgula",
    )
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument(
        "--divisor", type=float, default=3.0, help="caracteres por token da estimativa"
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        action="append",
        default=[],
        help="PDF para comparar estimativa e usage (pode repetir)",
    )
    parser.add_argument(
        "--pause", type=float, default=1.0, help="segundos entre chamadas"
    )
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--out", type=Path, help="JSON com as medições brutas")
    args = parser.parse_args()

    key = os.environ.get("DEEPINFRA_API_KEY") or os.environ.get("LLM_API_KEY")
    if not key:
        sys.exit("Defina DEEPINFRA_API_KEY (ou LLM_API_KEY).")
    if "groq.com" in args.base_url and max(args.sizes) > 5000:
        sys.exit(
            "O Groq gratuito limita a 8.000 tokens por minuto (achado 2): use a DeepInfra."
        )
    extra_body = {"reasoning_effort": "none"}  # achado 7

    print(f"Modelo {args.model} em {args.base_url.split('/')[2]}")
    with httpx.Client(
        base_url=args.base_url,
        headers={"Authorization": f"Bearer {key}"},
        timeout=args.timeout,
    ) as client:
        # Tokens fixos da mensagem (system + instrução + delimitadores), para
        # comparar só o texto do documento com a estimativa.
        _, _, usage, _ = call(client, args.model, "", 1, extra_body)
        overhead = usage["prompt_tokens"] if usage else 0
        print(f"Parte fixa da mensagem: {overhead} tokens\n")
        source = source_text()
        measures = measure_sizes(args, client, source, extra_body)
        pdf_rows = measure_pdfs(args, client, extra_body) if args.pdf else []

    summary = report(args, measures, pdf_rows, overhead)
    if args.out:
        args.out.write_text(
            json.dumps(
                {
                    "model": args.model,
                    "base_url": args.base_url,
                    "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "summary": summary,
                    "measures": [asdict(m) for m in measures],
                    "pdfs": pdf_rows,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nMedições brutas em {args.out}")


if __name__ == "__main__":
    main()
