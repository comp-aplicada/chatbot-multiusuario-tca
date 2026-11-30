# Corpus do benchmark de resumos

PDFs públicos usados pelo `scripts/benchmark_resumos.py` (spec do projeto final,
seção 11.6): documentos do governo e textos em domínio público. Cada PDF desta
pasta tem uma linha na tabela abaixo, com a origem e a licença.

## Faixas que o corpus precisa cobrir

Os casos são escolhidos pelos **tokens estimados**, não pelas páginas:
`tokens = ceil(text_chars / 3)`, com o `text_chars` calculado como a API calcula
(PyMuPDF e a normalização da seção 6.5, passo 6). Com os padrões da seção 6.1
(`SUMMARY_DIRECT_MAX_TOKENS = 60000`, `SUMMARY_CHUNK_TOKENS = 30000`,
`SUMMARY_DOC_MAX_TOKENS = 240000`):

| Caso | Faixa de tokens estimados | Perto de | Estratégia |
|---|---|---|---|
| B1 | até 10.000 | até 30 mil caracteres | `direct` |
| B2 e B6 | de 42.000 a 57.000 (70% a 95% do direto) | 126 a 171 mil caracteres | `direct` |
| B3 | de 60.001 a 216.000 (até 90% do teto), de preferência com 4 trechos ou mais | acima de 270 mil caracteres para 4 trechos | `map_reduce` |
| B4 e B5 | o PDF do B1, o do B2 e mais um de resumo direto (até 60.000) | | `consolidated` |

Em cada faixa, o script usa o PDF de mais tokens (o pior caso da faixa). Para
forçar outro, use `--file-b1`, `--file-b2`, `--file-b3` e `--files-multi`.

Requisitos de cada PDF: texto extraível (não digitalizado), sem senha, até
50 MB, de preferência em português. O PDF do B1 pode ser o `pequeno.pdf` que o
smoke test usa (seção 11.5).

## Como preencher

1. Copie os PDFs para esta pasta, com nomes curtos e sem espaços.
2. Rode, da raiz do repositório:
   ```bash
   uv run --no-project --python 3.12 --with httpx --with pymupdf \
       python scripts/benchmark_resumos.py --listar-corpus
   ```
   O script imprime a tabela abaixo já com páginas, `text_chars`, tokens
   estimados e o caso de cada PDF, e avisa se alguma faixa ficou sem PDF.
   As colunas de origem e licença já preenchidas aqui são mantidas.
3. Cole a tabela no lugar da de baixo e preencha a origem (URL de onde o PDF
   foi baixado) e a licença de cada um.
4. Se a calibração (seção 6.6.4) mudar o divisor ou os limites, rode de novo
   com `--chars-per-token`, `--direct-max-tokens`, `--chunk-tokens` e
   `--doc-max-tokens` e atualize a tabela.

## PDFs

| Arquivo | Origem (URL) | Licença | Páginas | text_chars | Tokens estimados | Caso |
|---|---|---|---:|---:|---:|---|
| `exemplo.pdf` (exemplo, apagar) | https://www.gov.br/... | Domínio público | 8 | 24065 | 8022 | B1, B4, B5 |
