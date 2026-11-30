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
| `eca-2019-mdh.pdf` | Estatuto da Criança e do Adolescente, edição de 2019 do Ministério dos Direitos Humanos: https://www.gov.br/mdh/pt-br/assuntos/noticias/2019/maio/governo-federal-lanca-nova-edicao-do-estatuto-da-crianca-e-do-adolescente-eca/ECA2019digital.pdf | Texto de lei, sem direito autoral (Lei 9.610/98, art. 8º, IV); edição do gov.br | 230 | 378133 | 126045 | B3 (5 trechos) |
| `estrategia-ia-mcti.pdf` | Estratégia Brasileira de Inteligência Artificial (EBIA), MCTI, 2021: https://www.gov.br/mcti/pt-br/acompanhe-o-mcti/transformacaodigital/ebia.pdf | CC BY-ND 3.0 (conteúdo do gov.br) | 52 | 135260 | 45087 | B2, B4, B5, B6 |
| `guia-nuvem-ppsi.pdf` | Guia Complementar de Segurança da Informação para Computação em Nuvem, PPSI 2.0 v1.1, MGI: https://www.gov.br/governodigital/pt-br/privacidade-e-seguranca/ppsi-2.0/arquivos/guianuvemppsi2-0-v1-1-110626.pdf | CC BY-ND 3.0 (conteúdo do gov.br) | 49 | 96765 | 32255 | B4, B5 |
| `pequeno.pdf` | Fascículo "Proteção de dados", cartilhas de segurança da informação da Polícia Federal: https://www.gov.br/pf/pt-br/assuntos/combate-a-crimes-ciberneticos/cartilhas-de-seguranca-da-informacao/fasciculo-protecao-de-dados-digital-policiafederal.pdf | CC BY-ND 3.0 (conteúdo do gov.br) | 26 | 12791 | 4264 | B1, B4, B5; smoke test (11.5) |

Baixados em 30/11/2026. Os 4 têm texto extraível, nenhum tem senha, e somam 5 MB.
O `text_chars` da tabela é o mesmo que o extrator da API (`app/documents/extract.py`)
calcula. No B5, o `estrategia-ia-mcti.pdf` (45 mil tokens) é o resumo mais
demorado entre os 3, e é ele que deve decidir o tempo.
