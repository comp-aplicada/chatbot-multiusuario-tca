# Arquitetura

Documentação técnica do Resumo de Documentos, o projeto final da Equipe B. Este documento resume como o sistema está montado e por quê, e mostra onde cada proteção está no código. Os detalhes completos ficam na [spec](prd-resumo-documentos.md) (seções 3, 4, 5 e 8), e as medições e os problemas encontrados no caminho ficam em [achados](achados.md).

Situação em 02/12/2026: autenticação, perfil, documentos e dashboard estão na `main`. O resumo individual está no PR #115 (issue #68), e o consolidado é a #69. A infraestrutura (VPC, EC2, Compose e Nginx) é das issues #72 a #75.

## 1. Visão geral

```mermaid
flowchart TB
    browser["Navegador<br/>React + Vite"]
    llm["DeepInfra<br/>Qwen/Qwen3.8-27B"]

    subgraph vpc["VPC 10.0.0.0/16"]
        subgraph pub["Subnet pública 10.0.1.0/24"]
            subgraph ec2["EC2 · Docker Compose"]
                web["web: Nginx<br/>/ → build do React<br/>/api/* → api:8000"]
                api["api: Uvicorn, 1 worker<br/>FastAPI"]
                extract["subprocesso de extração<br/>PyMuPDF, um por upload"]
                db[("db: PostgreSQL 17<br/>sem porta publicada")]
                files[("volume uploads<br/>pdfs/ · avatars/ · tmp/")]
            end
        end
        priv["Subnet privada 10.0.101.0/24<br/>só rota local, reservada"]
    end

    browser -- "HTTPS · cookie HttpOnly" --> web
    web --> api
    api --> db
    api --> files
    api -- "timeout e limite de memória" --> extract
    api -- "HTTPS, pelo Internet Gateway" --> llm
    extract ~~~ priv
```

- **Um processo da API.** O Uvicorn roda com 1 worker (spec 3.1): os resumos rodam como tarefas dentro do processo, e o bloqueio de tentativas de login fica em memória. A carga é quase toda espera de rede (o LLM), que o asyncio atende bem; a parte de CPU (ler o PDF) vai para um subprocesso. Para escalar, os resumos iriam para uma fila com workers separados.
- **Só o Nginx fala com a internet.** A API e o Postgres não publicam porta. O Security Group abre 80 e 443 para todos e 22 só para os IPs da equipe.
- **A subnet privada fica vazia** de propósito: com tudo na EC2, nada precisa dela hoje. Ela existe com tabela de rotas própria para receber um banco gerenciado (RDS) numa evolução, sem NAT Gateway.

## 2. A API por dentro

| Pasta ou arquivo (`backend/app/`) | O que faz |
|---|---|
| `main.py` | Monta o app; o lifespan cria a engine do banco, o extrator, a pasta de arquivos, o bloqueio de login e a limpeza horária |
| `config.py` | Todas as variáveis da seção 6.1, lidas do `.env` |
| `errors.py` | Catálogo de erros (7.9 e 7.10) e os handlers que dão a todo erro o formato `{"error": {"code", "message"}}` |
| `security.py` | Token e cookie da sessão, checagem de `Origin` (CSRF) e bloqueio de tentativas de login |
| `db/models.py`, `db/session.py` | As tabelas da seção 5 e a sessão do banco por requisição |
| `auth/` | Cadastro, login e logout; senhas em Argon2id; dependência `current_user` |
| `users/` | Perfil, troca de senha e foto (validada e regravada pelo Pillow) |
| `documents/` | Upload, listagem, arquivo e exclusão; a extração de texto roda em `extract.py`, num subprocesso |
| `summaries/` | Estratégias de resumo (`pipeline.py`); as rotas e a execução em segundo plano chegam com o #115 |
| `llm/` | Cliente do LLM com retry e timeout, e os prompts de resumo |
| `dashboard/` | Os números e os itens recentes da tela inicial |
| `schemas.py` | Os objetos de resposta da seção 7, usados por todas as rotas |
| `migrations/` (em `backend/`) | Alembic; a migração `0001` cria todas as tabelas |

**Caminho de uma requisição:**

1. O middleware de `Origin` recusa com 403 qualquer `POST`, `PUT`, `PATCH` ou `DELETE` em `/api/*` cuja origem não seja a do site.
2. A rota declara o que precisa:
   - `CurrentUser` lê o cookie `tca_session`, calcula o SHA-256 do token e busca a sessão válida no banco. Sem sessão válida, responde 401.
   - `DbSession` abre uma sessão do banco e faz commit antes de a resposta sair, ou rollback se a rota levantar erro (achado 32).
3. Toda consulta a documento ou resumo filtra pelo usuário do cookie. O ID de outro usuário responde 404, igual a um ID que não existe.
4. Os erros esperados viram o formato do contrato. Um erro inesperado vira 500 sem detalhe na resposta. Com o banco fora do ar, a resposta é 503 e o log ganha uma linha só, sem traceback (achado 33).

## 3. Fluxos principais

### Sessão de login

```mermaid
sequenceDiagram
    participant N as Navegador
    participant A as API
    participant B as Postgres
    N->>A: POST /api/auth/login {login, password}
    A->>A: bloqueado por (ip, login)? → 429 com Retry-After
    A->>B: busca o usuário por username ou email
    A->>A: Argon2id (hash fixo se o usuário não existe)
    A->>B: grava auth_sessions com o SHA-256 de um token novo
    A-->>N: 200 + Set-Cookie: tca_session (HttpOnly, SameSite=Lax, Path=/api)
    N->>A: GET /api/users/me (o navegador manda o cookie)
    A->>B: sessão com esse hash e expires_at > agora?
    A-->>N: 200 {user} ou 401
```

O token sai só no cookie, e o banco guarda só o hash dele: quem lê o banco não consegue entrar como o usuário. Logout e troca de senha apagam as sessões na hora, coisa que um JWT não permitiria sem lista de revogação.

### Upload de um PDF

```mermaid
sequenceDiagram
    participant N as Navegador
    participant A as API
    participant S as Subprocesso (PyMuPDF)
    participant B as Postgres
    N->>A: POST /api/documents (multipart, campo file)
    A->>A: copia para tmp/ em blocos de 1 MiB, com tamanho e SHA-256 → 413 acima de 50 MB
    A->>B: cota de 500 MB → 409
    A->>A: nome .pdf e conteúdo começando com %PDF- → 415
    A->>S: python -m app.documents.extract (timeout, limite de memória, ambiente vazio)
    S-->>A: JSON com o texto de cada página → 422 se protegido ou ilegível
    A->>A: move para pdfs/<user_id>/<id>.pdf com permissão 0600
    A->>B: documents + document_texts numa transação
    A-->>N: 201 {document}
```

O nome que o usuário mandou nunca vira caminho em disco: o caminho só tem UUIDs, e o nome fica no banco para exibir.

### Pedido de resumo (PR #115)

```mermaid
sequenceDiagram
    participant N as Navegador
    participant A as API
    participant R as Runner (tarefa em segundo plano)
    participant L as LLM
    N->>A: POST /api/summaries {document_ids}
    A->>A: validações e limites (3 ativos, 50 por dia, teto global de tokens)
    A-->>N: 202 {summary: pending}
    A->>R: agenda a tarefa
    R->>R: marca processing e lê o texto numa sessão curta do banco
    R->>L: direto, ou map-reduce com os trechos em paralelo
    R->>R: done com o Markdown, ou failed com o código do erro
    loop até done ou failed
        N->>A: GET /api/summaries/{id}
    end
```

A tarefa não segura conexão com o banco enquanto espera o LLM. No restart, todo resumo que estava rodando vira `failed` com `interrupted`.

## 4. Modelo de dados

```mermaid
erDiagram
    users ||--o{ auth_sessions : "tem"
    users ||--o{ documents : "envia"
    users ||--o{ summaries : "pede"
    users ||--o{ summary_requests : "conta o limite diário"
    users ||--o{ llm_calls : "conta o teto global"
    documents ||--|| document_texts : "texto por página"
    summaries ||--|{ summary_sources : "documentos, na ordem"
    documents |o--o{ summary_sources : "NULL se excluído"
```

- Chaves UUID v4 geradas pela aplicação; datas em `timestamptz` UTC.
- Excluir um usuário apaga tudo dele em cascata.
- Excluir um documento apaga o texto dele, mas mantém os resumos: a fonte fica com `document_id = NULL` e guarda o nome.
- `summary_requests` e `llm_calls` só recebem inserções: excluir um resumo não devolve o pedido ao limite diário.

## 5. Decisões técnicas

Escolhas da seção 3 da spec, com o motivo de cada uma:

| Decisão | Escolha | Por quê |
|---|---|---|
| Backend | Python 3.12 + FastAPI, do chatbot | Já testado na 2ª avaliação; assíncrono, bom para esperar o LLM; Swagger automático |
| Banco | PostgreSQL 17 em container | Unicidade, chaves estrangeiras com `ON DELETE` e `timestamptz`; custo zero na mesma EC2. RDS custaria perto de US$ 15/mês a mais; SQLite sofre com escrita concorrente dos resumos |
| ORM e migrações | SQLAlchemy 2.0 assíncrono, asyncpg e Alembic | Migrações versionadas; a mesma conexão assíncrona da API |
| Arquivos | Volume Docker no EBS criptografado | Simples e sem custo; os PDFs só saem pela API autenticada. S3 exigiria IAM e URLs assinadas |
| Extração de texto | PyMuPDF num subprocesso | Rápido, e o subprocesso isola um PDF malicioso: timeout, limite de memória e nada do ambiente da API |
| Sessão | Token opaco em cookie `HttpOnly`, hash no banco, senhas em Argon2id | O JavaScript não lê o token; logout e troca de senha revogam na hora |
| LLM | Qwen3.8-27B na DeepInfra, pelo SDK da OpenAI | Contexto de 262 mil tokens; trocar de provedor é mudar o `.env` |
| Resumo longo | Direto até 60 mil tokens estimados; acima, map-reduce em paralelo | Uma chamada é mais rápida e coerente; o map-reduce em paralelo segura o tempo nos PDFs enormes. O limite saiu da calibração (achado 37) |
| Execução do resumo | Tarefa em segundo plano e consulta periódica do front | Um resumo pode passar do timeout de uma requisição; o status fica no banco |
| Infraestrutura | Terraform, 1 subnet pública e 1 privada | VPC, subnets, rotas e Security Group reproduzíveis e revisáveis no repositório |

Decisões que vieram da implementação e estão nos achados:

- **Commit antes da resposta** (achado 32): o `get_db` usa `Depends(..., scope="function")`. No escopo padrão do FastAPI, um commit que falhasse devolveria 200.
- **Banco fora do ar vira 503 com uma linha de log** (achado 33).
- **Teste próprio para os `CHECK` do banco** (achado 34): o Alembic não compara essas restrições.
- **Testes só em banco terminado em `_test`**, sugestão do Pedro na revisão do #110: os testes apagam o esquema inteiro.
- **Foto com limite de pixels de verdade** (achado 38): o Pillow só avisa, sem recusar, entre 1x e 2x do limite.

## 6. Segurança

O mapa de ameaças da seção 8 da spec, com o lugar de cada controle no código e o teste que o cobre. As linhas marcadas como **infra** dependem da EC2, do Nginx e do Security Group (issues #72 a #75) e são conferidas com `nmap` e `curl -I` (spec 11.5).

| Ameaça | Controle | Onde | Teste |
|---|---|---|---|
| Vazamento de senha | Argon2id; o hash nunca sai em resposta nem em log | `auth/passwords.py`, `schemas.py` | `test_passwords.py`; `test_auth.py` (resposta sem hash); `test_auth_routes.py` (logs) |
| Roubo do token por XSS | Cookie `HttpOnly`; nenhum token no `localStorage` | `security.py` | `test_auth.py` (flags do cookie) |
| Sessão interceptada | HTTPS com HSTS; cookie `Secure` | `security.py`; **infra** (Nginx) | `test_auth_routes.py` (`Secure` ligado) |
| CSRF | `SameSite=Lax` e checagem de `Origin` (com `Referer` como reserva) | `security.py` | `test_origin.py` |
| Força bruta no login | Bloqueio por (IP, login) na 6ª tentativa; `limit_req` no Nginx | `security.py` (`LoginThrottle`); **infra** | `test_auth_routes.py` |
| Enumeração de usuários | Mesma resposta, e o hash fixo é conferido mesmo sem usuário | `auth/routes.py`, `auth/passwords.py` | `test_auth_routes.py`, `test_passwords.py` |
| Acesso a dados de outro usuário (IDOR) | Filtro por `user_id` em toda consulta; 404 igual a inexistente | `documents/routes.py`, `dashboard/routes.py`, `users/routes.py` (só `/me`) | `test_documents.py` (GET, arquivo e DELETE), `test_dashboard.py` |
| Arquivo que não é PDF | Assinatura `%PDF-` e abertura real pelo PyMuPDF (`is_pdf`) | `documents/routes.py`, `documents/extract.py` | `test_documents.py` (415), `test_extract.py` (PNG renomeado) |
| PDF malicioso (bomba, parser travado) | Subprocesso com timeout, limite de memória, fila e ambiente vazio | `documents/extraction.py`, `documents/extract.py` | `test_extract.py` (lento, saída gigante, fila cheia) |
| Path traversal pelo nome | Caminho só com UUIDs; nome saneado só para exibir | `documents/storage.py` | `test_documents.py` (nome com caminho) |
| Disco cheio | 50 MB por arquivo, 500 MB por usuário, `tmp/` limpo no startup | `documents/routes.py`, `documents/storage.py` | `test_documents.py` (413, cota, uploads interrompidos) |
| Imagem maliciosa ou com GPS | Pillow, limite de 25 milhões de pixels, regravação em WebP sem metadados | `users/avatar.py` | `test_avatar.py`, `test_profile.py` (EXIF removido) |
| Injeção de prompt pelo PDF | Documento delimitado e escapado; o system prompt manda tratá-lo como dado | `llm/prompts.py` | `test_prompts.py`; manual (achado 28) |
| XSS pela resposta do LLM ou pelo nome | Markdown sem HTML (`react-markdown` sem `rehype-raw`); nomes como texto | `frontend/src/components/MarkdownContent.tsx` | testes do front (11.2) |
| Custo descontrolado do LLM | 3 resumos ativos e 50 por dia por usuário; teto global diário de tokens; crédito pré-pago | rotas de resumo (#115) | `test_summaries.py` (#115) |
| Banco exposto | Postgres sem porta publicada; Security Group sem a 5432 | **infra** (Compose) | `nmap` (11.5) |
| SSH exposto | Porta 22 só para os IPs da equipe; login só por chave | **infra** (Security Group) | `nmap` de outro IP (11.5) |
| Segredos no repositório | `.env` no `.gitignore`; testes nunca apontam para um banco que não seja `_test` | `.gitignore`, `tests/conftest.py` | `test_conftest.py`; revisão de PR |
| Dados em repouso | EBS criptografado; arquivos com `0600`; container da API sem root | `documents/storage.py`, `users/avatar.py`; **infra** | `test_documents.py`, `test_avatar.py` (permissão 0600) |
| Metadados da instância (SSRF) | IMDSv2 obrigatório | **infra** (EC2) | console |

## 7. Limites que valem lembrar

| O quê | Valor | Variável |
|---|---|---|
| Tamanho de um PDF | 50 MB | `UPLOAD_MAX_BYTES` |
| Espaço por usuário | 500 MB | `USER_QUOTA_BYTES` |
| Foto de perfil | 2 MB e 25 milhões de pixels | `AVATAR_MAX_BYTES` |
| Validade da sessão | 12 h | `AUTH_SESSION_TTL_H` |
| Bloqueio de login | 5 falhas em 15 min bloqueiam por 15 min | `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MIN` |
| Extração de um PDF | 60 s, 1 GB de memória, 2 ao mesmo tempo | `PDF_EXTRACT_*` |
| Resumo direto | até 60 mil tokens estimados (`ceil(caracteres / 3)`) | `SUMMARY_DIRECT_MAX_TOKENS` |
| Maior documento resumível | 240 mil tokens estimados (até 8 trechos) | `SUMMARY_DOC_MAX_TOKENS` |
| Resumos por usuário | 3 ao mesmo tempo, 50 por dia | `SUMMARY_MAX_ACTIVE_PER_USER`, `SUMMARY_DAILY_LIMIT` |
| Teto global do LLM | 5 milhões de tokens por dia, perto de US$ 1,50 | `LLM_DAILY_TOKEN_BUDGET` |
