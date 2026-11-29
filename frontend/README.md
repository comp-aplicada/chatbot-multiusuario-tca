# Front-end

Interface da aplicação de resumo de documentos em React + Vite + TypeScript, com componentes do shadcn/ui e ícones do Hugeicons. A spec completa está em [`docs/prd-resumo-documentos.md`](../docs/prd-resumo-documentos.md), seção 9.

## Requisitos

- Node 22.22.2 ou mais novo dentro da linha 22, ou 24.15+, ou 26+ (`engines.node` no `package.json`).

## Como rodar

```bash
cd frontend
npm ci
```

Há dois modos, e o código das telas é o mesmo nos dois.

| Modo | Comando | Para que serve |
|---|---|---|
| API simulada | `npm run dev:mock` | Trabalhar no front sem o backend. A API de `mock-api/` roda dentro do próprio Vite e segue o contrato da seção 7 da spec |
| API real | `npm run dev` | Integração: o Vite repassa `/api` para `http://localhost:8000`, então o backend precisa estar rodando nessa porta |

Os dois abrem em `http://localhost:5040`.

### API simulada

- Usuário de teste: `demo`, senha `demo12345`. Também dá para criar contas novas pelo cadastro.
- Para entrar com o seu email e outra senha, crie `frontend/.env.mock.local` (ignorado pelo git) com `MOCK_USER_EMAIL=` e `MOCK_USER_PASSWORD=`. O `dev:mock` roda no modo `mock` do Vite, que lê esse arquivo.
- Já vem com 4 PDFs (um deles sem texto) e resumos prontos, com falha e consolidado.
- Os dados ficam na memória do servidor do Vite: somem quando ele reinicia.
- Os resumos passam por `pending`, `processing` e `done` em alguns segundos, como na API real.
- Para testar estados específicos:
  - PDF com `erro` no nome: o resumo termina em `failed`.
  - PDF com `scan` no nome: o documento fica sem texto e não pode ser resumido.
- Cookie de sessão `HttpOnly`, checagem de `Origin`, bloqueio na 6ª tentativa de login, limites de 50 MB e de 500 MB e os códigos de erro seguem a spec.

### Demonstração estática (Railway)

- `npm run build:demo` gera um site 100% estático: a mesma API simulada roda no navegador, num service worker (`mock-api/serviceWorker.ts`), e o servidor só entrega arquivos.
- Os dados de cada visitante ficam no IndexedDB do próprio navegador e sobrevivem ao F5. Para zerar, limpe os dados do site.
- Como o service worker não vê cookies, a sessão vai num cabeçalho interno e a checagem de `Origin` fica desligada nesse modo.
- O `Dockerfile` e o `Caddyfile` desta pasta servem o `dist` com o Caddy. O `railway.json` liga o modo de dormir quando o site fica sem acesso.

## Telas

| Rota | Tela |
|---|---|
| `/login` | Entrar |
| `/signup` | Cadastro com foto opcional |
| `/` | Dashboard com contadores, cota e itens recentes |
| `/documents` | Upload com progresso, busca, paginação e seleção para resumo |
| `/documents/:id` | Visualizador do PDF, baixar, resumir, excluir e resumos do documento |
| `/summaries` | Lista de resumos com filtro por documento |
| `/summaries/:id` | Andamento do resumo, Markdown pronto, copiar, baixar `.md`, gerar de novo e excluir |
| `/profile` | Dados, foto e senha |

Rotas protegidas mandam para `/login?next=<rota>`. Um 401 no meio do uso volta para o login com o aviso de sessão expirada.

O botão de tema no cabeçalho (e no canto da tela de login) alterna entre claro, escuro e o tema do sistema. O tema escuro usa os mesmos tons do modo escuro do weektasks. A fonte é a Haffer.

Prints de todas as telas, nos dois temas, capturados com a API simulada, ficam em [`docs/frontend-screens/`](../docs/frontend-screens/).

| Documentos | Resumo pronto |
|---|---|
| ![Documentos](../docs/frontend-screens/documents.png) | ![Resumo pronto](../docs/frontend-screens/summary-done.png) |

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `src/api/` | `client.ts` (único lugar com `fetch` e `XMLHttpRequest`) e `types.ts` (contrato da seção 7 com zod) |
| `src/app/` | Rotas, guardas de sessão e o `QueryClient` |
| `src/pages/` | Uma tela por rota |
| `src/features/` | Partes de cada tela (documentos, resumos, perfil) |
| `src/components/ui/` | Componentes do shadcn/ui |
| `mock-api/` | API simulada usada pelo `dev:mock` e pelos testes |
| `tests/` | Testes do Vitest; `tests/support/` liga a mesma API simulada no `fetch` e no XHR |

## Scripts

| Comando | O que faz |
|---|---|
| `npm run dev` | Servidor de desenvolvimento com proxy para a API real |
| `npm run dev:mock` | Servidor de desenvolvimento com a API simulada |
| `npm run build` | Checa os tipos e gera o build estático em `dist/` |
| `npm run typecheck` | Só checa os tipos (TypeScript) |
| `npm run preview` | Serve o `dist/` localmente |
| `npm test` | Roda os testes uma vez (Vitest) |
| `npm run test:watch` | Roda os testes em modo watch |
| `npm run lint` | Lint com oxlint |

## Testes

`npm test` roda as suítes de sessão, login e cadastro, documentos, página do documento, resumos, dashboard e perfil. Elas usam a API simulada no lugar do `fetch` e do `XMLHttpRequest`, então não precisam de backend nem de rede.
