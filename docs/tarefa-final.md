# Projeto Final: Aplicação Web de Resumo de Documentos (3ª Avaliação)

- **Entrega e apresentação:** 09/12/2026, presencial
- **Apresentação:** protótipo funcional demonstrado em 20 minutos
- **Entrega:** os artefatos pedidos vão no campo de resposta da tarefa. Só o responsável da equipe responde.
- **Fonte:** `projeto_final_TCA.pdf`, transcrito aqui

## Descrição da tarefa

Desenvolver uma aplicação web segura para gerenciar e analisar documentos PDF. Usuários autenticados poderão enviar arquivos de até 50 MB, ver os documentos armazenados e pedir resumos individuais ou consolidados de vários arquivos, gerados por modelos de LLM. A implementação inclui autenticação completa, dashboard personalizado e perfil de usuário. A hospedagem é na AWS, com VPC dedicada, instância EC2 e configurações de segurança adequadas. A entrega também inclui documentação técnica e repositório de código versionado com o protótipo funcional.

## 1. Visão geral

- **Objetivo:** protótipo de aplicação web para gerenciar e analisar documentos PDF, com geração de resumos individuais e integrados usando LLM.
- **Escopo:** sistema completo com autenticação de usuários, upload de arquivos, processamento de documentos e dashboard principal.

## 2. Especificações funcionais

### 2.1 Autenticação e autorização

**RF-001: registro e login de usuários**

- Campos obrigatórios: nome completo, username, senha, email
- Campos opcionais: imagem de perfil, descrição
- Data de criação do usuário registrada automaticamente
- Proteção de dados sensíveis e controle de acesso

### 2.2 Gerenciamento de arquivos

**RF-002: upload de documentos PDF**

- Tamanho máximo: 50 MB por arquivo
- Validação do formato (.pdf)
- Armazenamento seguro, com controle de acesso por usuário

**RF-003: listagem e seleção de arquivos**

- Seleção individual e múltipla de documentos
- Opcional: interface para ver todos os arquivos do usuário

### 2.3 Processamento de documentos

**RF-004: resumo de um arquivo**

- Seleção de um arquivo PDF
- Geração do resumo com LLM
- Armazenamento do resumo gerado

**RF-005: resumo integrado de vários arquivos**

- Seleção de vários arquivos PDF
- Geração de um resumo consolidado
- Armazenamento do resumo integrado

### 2.4 Dashboard do usuário

**RF-006: interface principal depois do login**

- Menu de navegação
- Edição do perfil do usuário
- Acesso rápido ao upload e à listagem de arquivos
- Visualização de documentos e resumos

## 3. Especificações técnicas

### 3.1 Arquitetura

- **Backend:** tecnologia livre (Python, Node.js ou Java), com o framework web correspondente e integração com serviços de LLM.
- **Frontend:** framework moderno (React, Vue.js ou Angular) ou template engine. Opcional: interface responsiva e intuitiva.

### 3.2 Integração com LLM

**RF-TEC-001: integração com modelo de linguagem**

- LLM de livre escolha (OpenAI GPT, Google Gemini, Anthropic Claude ou outros)
- Framework ou API adequados (LangChain, OpenAI SDK, Google Generative AI etc.)
- Tratamento de erros

### 3.3 Armazenamento de dados

**RF-TEC-002: persistência**

- Banco de dados para usuários e metadados dos arquivos
- Armazenamento seguro dos PDFs
- Gestão dos resumos gerados

## 4. Infraestrutura AWS

### 4.1 Rede e segurança

**INF-001: VPC**

- VPC dedicada para a aplicação
- Subnets públicas e privadas, conforme a necessidade
- Tabelas de rotas configuradas

**INF-002: grupos de segurança**

- Regras de entrada e saída restritivas
- Acesso HTTP e HTTPS (portas 80 e 443)
- Acesso SSH restrito, para administrar o servidor da aplicação

### 4.2 Computação

**INF-003: instância EC2**

- Tipo de instância adequado à carga esperada
- Aplicação acessível pela internet

## 5. Critérios de aceitação

### 5.1 Funcionais

- [ ] O usuário consegue se registrar e fazer login
- [ ] O upload de PDF de até 50 MB funciona
- [ ] A listagem mostra os documentos do usuário
- [ ] A geração de resumo individual funciona
- [ ] A geração de resumo de vários arquivos funciona
- [ ] O dashboard fica acessível depois do login
- [ ] A edição de perfil funciona

### 5.2 Técnicos

- [ ] Aplicação implantada na AWS EC2
- [ ] VPC configurada corretamente
- [ ] Grupos de segurança implementados
- [ ] Acesso pela internet funcionando
- [ ] Integração com LLM operacional

## 6. Entregáveis

### 6.1 Código e documentação

- Repositório Git com o código completo
- README.md com instruções de instalação e deploy
- Documentação técnica da arquitetura (opcional)

### 6.2 Apresentação

- Protótipo funcional demonstrado (20 minutos)
- Descrição dos passos de implementação
- Detalhamento da colaboração da equipe
- Link do repositório compartilhado

## 7. Métricas de sucesso

- Tempo de resposta para gerar resumos: **menos de 30 segundos**
