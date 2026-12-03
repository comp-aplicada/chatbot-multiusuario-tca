# Resumo de Documentos (TCA, Equipe B)

Aplicação web em que usuários autenticados enviam PDFs de até 50 MB e pedem resumos individuais ou consolidados gerados por um LLM. É o projeto final da disciplina, com entrega em 09/12/2026: [enunciado](docs/tarefa-final.md), [spec](docs/prd-resumo-documentos.md) e [arquitetura](docs/arquitetura.md).

O projeto nasceu do chatbot multiusuário da 2ª avaliação, que fica preservado na tag `v1-chatbot`.

## Estrutura

| Pasta | Conteúdo | Dono |
|---|---|---|
| `backend/` | API FastAPI: autenticação, perfil, documentos, resumos e dashboard, com Postgres | Maria Eduarda e Eduardo |
| `backend/stub/` | API simulada em memória, para o front sem banco | Maria Eduarda |
| `frontend/` | Interface em React + Vite | Izaías |
| `infra/` | Terraform, Nginx, Docker e deploy na EC2 | Pedro |
| `scripts/` | Benchmark dos resumos, calibração do LLM, PDFs de teste e corpus | Eduardo e Pedro |
| `docs/` | Enunciado, spec, arquitetura e achados | Todos |

## API simulada (stub)

`backend/stub/` responde o contrato da seção 7 da spec com estado em memória, sem Postgres e sem LLM (issue #57). Ele serviu para o front navegar por todas as telas antes da API real e continua útil para trabalhar no front sem subir o banco. A API real está em `backend/app/` (seção "Backend: como rodar e testar").

```bash
cd backend && .venv/bin/python -m uvicorn stub.main:app --port 8000 --no-access-log
```

Com o stub na porta 8000, `cd frontend && npm run dev` abre o front em `http://localhost:5040`.

- Usuária de teste: `demo`, senha `demo12345`. O cadastro também funciona.
- Já vem com 4 PDFs (um sem texto) e 4 resumos: prontos, com falha e consolidado.
- Tudo fica na memória do processo: reiniciar o servidor volta aos dados de exemplo.
- Um resumo passa por `pending`, `processing` e `done` em cerca de 6 segundos. `STUB_PROCESSING_DELAY_S` e `STUB_COMPLETION_DELAY_S` mudam esses tempos.
- PDF com `erro` no nome termina em `failed`; com `scan` no nome fica sem texto.
- O stub não extrai texto: cada página enviada conta 1.800 caracteres, e a `strategy` sai dos tokens estimados, como na API real.
- No `curl`, os métodos que mudam dados precisam do cabeçalho `Origin` (403 `forbidden_origin` sem ele).

## API

> **Esta seção ainda descreve a API do chatbot** (tag `v1-chatbot`) e é reescrita na #71. O contrato da API atual está na [seção 7 da spec](docs/prd-resumo-documentos.md#7-contrato-da-api), e o Swagger da API rodando (`/api/docs`) mostra todas as rotas.

| Ambiente | Base URL | Swagger |
|---|---|---|
| Produção | `https://fundos.dev.br` | <https://fundos.dev.br/api/docs> |
| Local | `http://localhost:8000` | <http://localhost:8000/api/docs> |

Todas as rotas ficam sob `/api`, recebem e devolvem JSON em UTF-8, e as datas vêm em ISO 8601 UTC (`2026-11-15T16:45:27Z`). O OpenAPI fica em `/api/openapi.json`. O contrato completo está na [seção 5 do PRD](docs/prd-chatbot-multiusuario.md#5-contrato-da-api).

| Método | Rota | O que faz | Sucesso | Erros |
|---|---|---|---|---|
| `GET` | `/api/health` | Estado da API, sessões ativas e modelo em uso | 200 | |
| `POST` | `/api/sessions` | Conectar: cria uma sessão com ID único | 201 | 422 |
| `GET` | `/api/sessions/{session_id}` | Histórico da sessão | 200 | 404 |
| `POST` | `/api/sessions/{session_id}/messages` | Pergunta ao chatbot e devolve a resposta | 200 | 404, 422, 503, 504 |
| `DELETE` | `/api/sessions/{session_id}` | Encerra a sessão | 204 | 404 |

Os exemplos abaixo foram rodados em sequência num terminal bash ou zsh. Para usar contra produção, troque só a primeira linha. As respostas foram formatadas para leitura; a API devolve cada JSON numa linha só.

```bash
BASE=http://localhost:8000
```

### 1. Health

```bash
curl -s "$BASE/api/health"
```

```json
{"status": "ok", "active_sessions": 0, "model": "Qwen/Qwen3.8-27B"}
```

### 2. Conectar (criar sessão)

O corpo é opcional: sem corpo, a persona é `geral`. As personas são `geral` e `juridico`. O comando abaixo mostra a resposta e guarda o ID em `SID` para os próximos passos.

```bash
SID=$(curl -s -X POST "$BASE/api/sessions" \
  -H 'Content-Type: application/json' \
  -d '{"persona": "geral"}' \
  | tee /dev/stderr | python3 -c 'import json, sys; print(json.load(sys.stdin)["session_id"])')
```

```json
{"session_id": "20d23dc0-ee0a-42b6-b162-6fe4863ae1e9", "persona": "geral", "created_at": "2026-11-15T16:45:27Z"}
```

Resposta `201`. O ID é um UUID v4 gerado no servidor e funciona como token: só quem o conhece acessa a conversa, e não existe rota que liste sessões.

### 3. Perguntar

```bash
curl -s -X POST "$BASE/api/sessions/$SID/messages" \
  -H 'Content-Type: application/json' \
  -d '{"content": "O que é computação em nuvem? Responda em uma frase."}'
```

```json
{
  "session_id": "20d23dc0-ee0a-42b6-b162-6fe4863ae1e9",
  "reply": {
    "role": "assistant",
    "content": "Computação em nuvem é o fornecimento de serviços de TI, como servidores, armazenamento e bancos de dados, pela internet sob demanda.",
    "created_at": "2026-11-15T16:45:29Z"
  }
}
```

O `content` aceita de 1 a 2000 caracteres, contados depois de tirar os espaços das pontas. O servidor manda para o LLM as últimas 20 mensagens da sessão (`HISTORY_WINDOW`), então o chatbot lembra o que foi dito antes.

### 4. Histórico

```bash
curl -s "$BASE/api/sessions/$SID"
```

```json
{
  "session_id": "20d23dc0-ee0a-42b6-b162-6fe4863ae1e9",
  "persona": "geral",
  "created_at": "2026-11-15T16:45:27Z",
  "last_activity": "2026-11-15T16:45:29Z",
  "messages": [
    {"role": "user", "content": "O que é computação em nuvem? Responda em uma frase.", "created_at": "2026-11-15T16:45:27Z"},
    {"role": "assistant", "content": "Computação em nuvem é o fornecimento de serviços de TI, como servidores, armazenamento e bancos de dados, pela internet sob demanda.", "created_at": "2026-11-15T16:45:29Z"}
  ]
}
```

Ler o histórico não renova a sessão. Ela expira depois de 30 minutos sem perguntas (`SESSION_TTL_MIN`).

### 5. Encerrar

```bash
curl -s -i -X DELETE "$BASE/api/sessions/$SID"
```

```
HTTP/1.1 204 No Content
date: Sun, 15 Nov 2026 16:46:13 GMT
server: uvicorn
```

O `-i` mostra o status e os headers, porque o `204` não tem corpo.

Depois disso, qualquer rota com esse ID responde `404`.

### Erros

Todo erro vem no mesmo formato, e o `message` é o texto que o front mostra para o usuário:

```bash
curl -s "$BASE/api/sessions/$SID"
```

```json
{"error": {"code": "session_not_found", "message": "Sessão não encontrada ou expirada."}}
```

| HTTP | `code` | Quando | `message` |
|---|---|---|---|
| 404 | `session_not_found` | ID inexistente, expirado ou encerrado | Sessão não encontrada ou expirada. |
| 422 | `invalid_request` | `content` vazio ou só com espaços | Requisição inválida: content não pode ficar vazio. |
| 422 | `invalid_request` | `content` com mais de 2000 caracteres | Requisição inválida: content deve ter no máximo 2000 caracteres. |
| 422 | `invalid_request` | Corpo sem `content` | Requisição inválida: content é obrigatório. |
| 422 | `invalid_request` | Persona diferente de `geral` e `juridico` | Requisição inválida: persona deve ser 'geral' ou 'juridico'. |
| 422 | `invalid_request` | Corpo que não é JSON | Requisição inválida: o corpo não é um JSON válido. |
| 503 | `llm_unavailable` | Rate limit ou erro do provedor depois dos retries, chave inválida ou resposta vazia | O modelo está indisponível no momento. Tente novamente. |
| 504 | `llm_timeout` | Uma tentativa passou de 20 s (`LLM_TIMEOUT_S`) ou a pergunta inteira passou de 60 s (`LLM_TOTAL_TIMEOUT_S`) | O modelo demorou demais para responder. Tente novamente. |
| 500 | `internal_error` | Erro inesperado | Erro interno do servidor. |

Uma pergunta que termina em erro não entra no histórico: o servidor grava a pergunta e a resposta juntas, só quando a resposta chega. Por isso dá para reenviar o mesmo texto sem duplicar nada.

## Backend: como rodar e testar

A API fica em `backend/app/`: FastAPI com Postgres, migrações no Alembic e extração de texto dos PDFs num subprocesso. A [arquitetura](docs/arquitetura.md) explica as peças e as decisões; o contrato das rotas está na [seção 7 da spec](docs/prd-resumo-documentos.md#7-contrato-da-api).

**Pré-requisitos:**
- [Python 3.12](https://www.python.org/downloads/), de preferência pelo [`uv`](https://docs.astral.sh/uv/getting-started/installation/), que baixa o Python certo sozinho;
- [Docker](https://docs.docker.com/get-docker/), para o Postgres;
- Node 22.22+, 24.15+ ou 26+, só para o front (veja o [README do front](frontend/README.md)).

Os comandos partem da **raiz do repositório**, depois do `git clone`.

### 1. Ambiente virtual e dependências

```bash
uv venv --python 3.12 backend/.venv
```

```bash
uv pip install --python backend/.venv/bin/python -r backend/requirements-dev.txt
```

Sem o `uv`: `python3.12 -m venv backend/.venv` e `backend/.venv/bin/pip install -r backend/requirements-dev.txt`. O `requirements-dev.txt` traz as dependências da API e as dos testes.

### 2. Postgres local

Um container com o banco de desenvolvimento (`app`) e o de testes (`app_test`), publicado só em `127.0.0.1:5433`, para não brigar com um Postgres que já esteja na 5432:

```bash
docker run -d --name tca-postgres -e POSTGRES_USER=app -e POSTGRES_PASSWORD=app -e POSTGRES_DB=app -p 127.0.0.1:5433:5432 postgres:17-alpine
```

Espere o banco aceitar conexões antes de criar o de testes. Na primeira vez, a imagem sobe um servidor provisório e reinicia; o `-h 127.0.0.1` espera o servidor definitivo:

```bash
until docker exec tca-postgres pg_isready -q -h 127.0.0.1 -U app; do sleep 1; done
```

```bash
docker exec tca-postgres createdb -U app app_test
```

Nos dias seguintes, basta `docker start tca-postgres`.

### 3. Configuração (`.env`)

O `.env` fica na **raiz do repositório** e nunca é versionado. O `.env.example` traz os valores de **produção**; não copie ele para rodar local. Os padrões do código já apontam para o container acima e para o front na porta 5040, então o `.env` local precisa de pouco:

```bash
printf 'COOKIE_SECURE=false\nUPLOAD_DIR=./data\n' > .env
```

- `UPLOAD_DIR=./data`: pasta dos PDFs e das fotos, relativa a `backend/` e ignorada pelo git. Sem ela, a API tenta criar `/data`, que no Mac e no Linux sem permissão de root não sobe.
- `COOKIE_SECURE=false`: sem HTTPS, nem todo navegador devolve um cookie `Secure`.
- `LLM_API_KEY=...`: só para gerar resumos com o modelo de verdade. A chave da equipe circula no grupo, nunca no repositório.

### 4. Migrações

O esquema do banco é criado pelo Alembic:

```bash
cd backend && .venv/bin/alembic upgrade head
```

Ao mudar `app/db/models.py`, gere uma migração nova, revise o arquivo em `migrations/versions/` e rode o `upgrade` de novo. Uma migração que já entrou na `main` nunca é editada.

```bash
cd backend && .venv/bin/alembic revision --autogenerate -m "descricao curta"
```

### 5. Subir a API

```bash
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
```

- `curl http://localhost:8000/api/health` responde `{"status":"ok","database":"ok","model":"..."}`, ou 503 com `"database":"error"` se o Postgres estiver fora do ar.
- O Swagger fica em <http://localhost:8000/api/docs>.
- Com a API na 8000, `cd frontend && npm install && npm run dev` abre o front em <http://localhost:5040>: o Vite repassa `/api` para a API.
- Pelo `curl`, guardando o cookie da sessão (os métodos que mudam dados exigem o `Origin` do front):

```bash
curl -s -c /tmp/tca.txt -H "Origin: http://localhost:5040" -F full_name="Maria Eduarda" -F username=maria -F email=maria@exemplo.com -F password=senha-forte-123 http://localhost:8000/api/auth/register
```

```bash
curl -s -b /tmp/tca.txt http://localhost:8000/api/users/me
```

```bash
curl -s -b /tmp/tca.txt -H "Origin: http://localhost:5040" -F "file=@scripts/corpus/pequeno.pdf" http://localhost:8000/api/documents
```

### 6. Rodar os testes

```bash
cd backend && .venv/bin/python -m pytest
```

Os testes de rota e de banco usam o Postgres de verdade, no banco `app_test` do container acima (ou em `TEST_DATABASE_URL`). O LLM é sempre simulado: nenhum teste usa a rede nem a chave.

- No começo, o esquema é recriado pela migração do Alembic, o que também testa a migração. Antes de cada teste, as tabelas são esvaziadas com `TRUNCATE ... CASCADE`.
- Os testes apagam o esquema inteiro, então **só rodam num banco cujo nome termina em `_test`**. Uma `TEST_DATABASE_URL` apontando para produção por engano falha antes de tocar em qualquer tabela.
- Sem a variável e sem o container no ar, os testes de banco são pulados com o motivo. Com a variável definida, como no CI, banco fora do ar é falha.

| Arquivo | O que cobre |
|---|---|
| `test_db.py` | Migração igual aos modelos, índices, restrições e cascatas da seção 5, commit e rollback do `get_db` |
| `test_auth.py`, `test_auth_routes.py`, `test_passwords.py` | Sessão por cookie, cadastro, login, bloqueio na 6ª tentativa, logout, Argon2id e logs sem dados sensíveis |
| `test_profile.py`, `test_avatar.py` | Edição de perfil, troca de senha e foto regravada em WebP sem EXIF |
| `test_documents.py`, `test_extract.py` | Upload (limite, cota, formato, extração isolada), listagem, arquivo, exclusão e IDOR |
| `test_pipeline.py`, `test_llm_client.py`, `test_prompts.py` | Estratégias do resumo, cliente do LLM e prompts |
| `test_dashboard.py` | Contadores e itens recentes, sem dados de outro usuário |
| `test_origin.py`, `test_health.py`, `test_errors.py`, `test_schemas.py`, `test_config.py` | CSRF, health, catálogo de erros, objetos do contrato e variáveis |
| `test_stub.py`, `test_conftest.py` | API simulada e a proteção do banco de teste |

**Fixtures para as próximas rotas** (`tests/conftest.py`):

- `client`: cliente anônimo, já com o `Origin` aceito;
- `make_user(username, **campos)`: grava um usuário direto no banco;
- `logged_client(user)`: cliente com o cookie de uma sessão criada direto no banco;
- `clock`: relógio da API, que o teste adianta com `clock.advance(hours=12)`;
- `db`: sessão do SQLAlchemy para o teste conferir ou preparar dados.

```python
async def test_perfil(make_user, logged_client):
    client = await logged_client(await make_user("maria"))

    response = await client.get("/api/users/me")

    assert response.json()["user"]["username"] == "maria"
```

### Problemas comuns

| Sintoma | Causa e solução |
|---|---|
| `createdb: error: connection to server on socket ... failed` | O Postgres ainda estava subindo. Rode o `until ... pg_isready` do passo 2 e repita o `createdb`. |
| `docker: ... port is already allocated` | Outro serviço usa a 5433. Troque o `-p` (por exemplo, `127.0.0.1:5434:5432`) e ponha `DATABASE_URL=postgresql+asyncpg://app:app@127.0.0.1:5434/app` no `.env` e `TEST_DATABASE_URL=...5434/app_test` no ambiente dos testes. |
| `OSError: [Errno 30] Read-only file system: '/data'` ao subir a API | Falta `UPLOAD_DIR=./data` no `.env` (passo 3). |
| `ConnectionRefusedError` no `alembic upgrade head`, ou health com 503 | O container está parado: `docker start tca-postgres`. |
| 403 `forbidden_origin` num `POST` pelo `curl` | Faltou `-H "Origin: http://localhost:5040"`. |
| Testes de banco aparecem como `skipped` | O container está parado, e a mensagem do pulo diz onde ele procurou o banco. |

## Front-end: como rodar

A interface fica em `frontend/` e precisa do **Node 22.22.2 ou mais novo** (ou 24.15+, ou 26+). No Node 20 o build passa, mas o Vitest e o jsdom não rodam. Detalhes e scripts em [`frontend/README.md`](frontend/README.md).

### 1. Subir a API e o front

Com a API rodando em `http://localhost:8000` (seção anterior), em outro terminal:

```bash
cd frontend
npm ci
npm run dev
```

Abra <http://localhost:5173>. O Vite repassa tudo que começa com `/api` para a porta 8000, então o front usa URLs relativas e não precisa de CORS. Em produção, o Nginx faz o mesmo papel no mesmo domínio.

Para ver o multiusuário funcionando, abra duas ou mais abas: cada uma cria a própria sessão e mostra os 8 primeiros caracteres do ID no topo. Clicar no ID copia o ID completo.

### 2. Rodar os testes e as checagens

```bash
npm test            # Vitest com fetch mockado, sem precisar da API
npm run typecheck   # TypeScript em modo strict
npm run lint        # oxlint, com any proibido
npm run build       # gera frontend/dist, o que o Nginx serve
```

| Arquivo | O que cobre |
|---|---|
| `tests/client.test.ts` | Cliente da API: formato de erro da API, exceção de rede e 502 em HTML viram erros padronizados |
| `tests/chatReducer.test.ts` | Estado da conversa: envio, resposta, erro, "Tentar de novo", sessão expirada e nova conversa |
| `tests/startSession.test.tsx` | Criar sessão, ID no `sessionStorage`, badge, copiar o ID, F5 e "Nova conversa" |
| `tests/sendMessage.test.tsx` | Envio, input desabilitado enquanto aguarda, Enter e Shift+Enter, contador de 2000 caracteres |
| `tests/markdown.test.tsx` | Markdown nas respostas e HTML do modelo exibido como texto, sem executar |
| `tests/errors.test.tsx` | 404 ao recarregar e no chat, 422, 503, 504, 500, rede e 502 do Nginx, com "Tentar de novo" |

### Como o front trata sessão e erros

- O `session_id` fica no `sessionStorage`: cada aba é um usuário diferente e o F5 recarrega o histórico com `GET /api/sessions/{id}`. O "Duplicar aba" do navegador copia o `sessionStorage`, então a aba duplicada continua a mesma sessão; para outro usuário, abra uma aba nova e digite a URL.
- Se o navegador bloquear o `sessionStorage`, o chat funciona normalmente e só perde a recarga do histórico no F5.
- Se a sessão sumiu (expirou ou a API reiniciou), o 404 apaga o ID e volta para a tela inicial com "Sua sessão expirou".
- `src/api/client.ts` é o único lugar com `fetch`. Toda falha vira um `ApiError`: erros da API mostram a `message` dela, e rede fora ou 502 do Nginx mostram "Não foi possível falar com o servidor. Tente novamente.", sempre com "Tentar de novo", que reenvia o mesmo texto.
- As respostas do assistente são renderizadas com `react-markdown` sem `rehype-raw`, então HTML vindo do modelo aparece como texto e nunca executa.

## Documentos

- [Enunciado do trabalho](docs/tarefa.md)
- [PRD / spec técnica](docs/prd-chatbot-multiusuario.md)
- [Plano do front-end](docs/plano-frontend.md)
- [Roteiro do bloco do front e da demo](docs/apresentacao-frontend.md)
- [Regras para agentes e commits](AGENTS.md)
- [Achados e aprendizados](docs/achados.md): problemas e descobertas do desenvolvimento, para estudar para a apresentação

## Modelo LLM

### Provedores e IDs

| Fase | Provedor | `LLM_BASE_URL` | `LLM_MODEL` | `LLM_EXTRA_BODY` |
|---|---|---|---|---|
| Desenvolvimento | Groq (gratuito) | `https://api.groq.com/openai/v1` | `qwen/qwen3.8-27b` | `{"reasoning_effort":"none"}` |
| Demo (24/11 em diante) | DeepInfra (pago) | `https://api.deepinfra.com/v1/openai` | `Qwen/Qwen3.8-27B` | `{"reasoning_effort":"none"}` |

O Groq desligou o `qwen/qwen3-32b` em 17/07/2026 ([deprecações](https://console.groq.com/docs/deprecations)). No Groq, o único Qwen disponível hoje é o `qwen/qwen3.8-27b`, ainda em *preview*. A demo usa o mesmo modelo na DeepInfra (`Qwen/Qwen3.8-27B`), que na comparação de 14/11 foi mais rápido e mais correto que o `Qwen/Qwen3-32B` ([escolha do modelo](docs/escolha-do-modelo.md)). Nos dois provedores o `LLM_EXTRA_BODY` leva `reasoning_effort: none`. Na DeepInfra ele é obrigatório: sem ele, o modelo ignora o `/no_think`, raciocina escondido, gasta o `max_tokens` e devolve a resposta cortada. Trocar de provedor é só mudar essas três variáveis no `.env` (modelo em `.env.example`).

### Limites do Groq para o `qwen/qwen3.8-27b`

| Requisições por minuto | Requisições por dia | Tokens por minuto | Tokens por dia |
|---|---|---|---|
| 30 | 1.000 | 8.000 | 200.000 |

Conferido em **Settings > Limits** no painel do Groq com a chave da equipe em 14/11/2026 (plano gratuito). Os valores batem com a página de [Rate Limits do Groq](https://console.groq.com/docs/rate-limits).

Há também um limite de **1.000 tokens de saída por minuto** que não aparece no painel. Cada chamada reserva de 440 a 512 tokens dele antes de responder, então duas ou três respostas longas seguidas dão 429, e o Groq pede de 8 a 12 s de espera. No desenvolvimento isso pode aparecer como 503 de vez em quando; na demo, com a DeepInfra, não acontece.

### Decisão do teste de concorrência

O teste de concorrência (`scripts/concurrency_test.py`) faz 2 mensagens por usuário. As requisições cabem com folga nas 30 por minuto; o limite apertado é o de tokens por minuto. O Groq desconta do limite uma estimativa feita na hora da chamada, que cresce com o `max_tokens`: com `max_tokens=1024`, uma chamada de 30 tokens reais consumiu cerca de 360 do limite.

Medição em 14/11/2026, chamando o Groq direto com a persona `geral`, `max_tokens=1024` e os mesmos dois passos do script (nome e pergunta do nome), todos os usuários em paralelo:

| Usuários | Requisições | Respostas certas | 429 | Menor saldo de tokens no minuto |
|---|---|---|---|---|
| 10 | 20 | 19 | 1 (limite de tokens de saída) | ~5.200 |
| 5 | 10 | 10 | 0 | ~5.200 |

Com 10 usuários, uma chamada bateu no limite. O `LLMClient` tentaria de novo depois de 1 s e provavelmente passaria, mas a demo não deve depender disso.

Por isso:

- **No Groq:** `--users 5`.
- **Na DeepInfra (demo):** `--users 10`.
