# acessilia

[![CI](https://github.com/A11yDevs/acessilia/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/A11yDevs/acessilia/actions/workflows/ci.yml)
[![Delivery](https://github.com/A11yDevs/acessilia/actions/workflows/delivery.yml/badge.svg?branch=main)](https://github.com/A11yDevs/acessilia/actions/workflows/delivery.yml)

**acessilia** é um projeto de código-aberto que extrai, classifica e torna documentos (PDF, DOCX, imagens, etc.) acessíveis usando LLMs (Ollama, OpenRouter) e um pipeline modular.

Leia esta documentação também em [inglês](README.md).

## Arquitetura

O projeto segue a camada *Domínio → Aplicação → Interface*:

- **backend** – lógica de domínio (agentes, clientes de IA, pipeline, exportadores) e a **API REST** (núcleo).
- **frontend** – clientes da API: painel web, bot do Telegram e CLI.
- **tests** – suíte de testes unitários cobrindo a maioria dos módulos.

A serialização de TXT, HTML, AST Pandoc e Markdown de benchmark compartilha a
travessia pura `docstruct.export.walk`, com um visitor para a política atual de
seleção e renderização de cada formato. A Toolbox renderiza todos os
formatos entregues: TXT e HTML por `document.export.canonical@1`, sem fallback
local, e DOCX e PDF/UA por suas próprias capacidades. Veja a
[arquitetura de exportação](docs/architecture.pt-br.md#2-pipeline-de-documento-canônico-e-exportação-libscoresrcacessilia_corepipeline-libscoresrcacessilia_coreexport).


Os metadados de formatos são compartilhados entre despacho, worker e downloads.
`docstruct.export.formats.FormatSpec` define a identidade pura; o catálogo do Core
define os papéis de entrega e nomes públicos; o worker define ordem e flags.
Downloads de PDF legado e benchmark interno mantêm seus papéis distintos.
Veja o [ADR 0025](docs/adr/0025-format-catalogue-ownership.pt-br.md).

O JSON Schema de documento acessível acompanha o wheel da docstruct. Os
consumidores podem validar com motor injetado. O Core 0.2.0 também exige
conformidade após normalização/auditoria e antes da seleção/renderização
([mudança incompatível](libs/core/CHANGELOG.pt-br.md)). O schema da raiz é uma cópia gerada e
conferida da fonte empacotada. Veja a
[API de schema](libs/docstruct/README.pt-br.md#schema-canônico-docstructschemas-docstructvalidation).

As dataclasses legadas `CanonicalDocument` e `CanonicalSection` estão
descontinuadas desde a docstruct 0.5.3 e são mantidas por compatibilidade. Novas
árvores de documento usam os dicionários do builder definidos pelo schema. Veja
a [nota de migração](libs/docstruct/README.pt-br.md#dataclasses-canônicas-legadas-descontinuadas-desde-053).

### API standalone

A **API** (`http://localhost:8000`) é o núcleo: recebe o arquivo, coloca na fila, processa com o LLM, exporta os formatos acessíveis (TXT, DOCX, PDF/UA, HTML, MP3, ZIP) e disponibiliza o download via token. Os frontends (web, Telegram, CLI) consomem tudo por HTTP usando o cliente compartilhado `frontend.clients.api_client.ApiClient`.

Principais endpoints (`/api/v1`):

| Método | Rota | Descrição |
|---|---|---|
| `POST` | `/jobs` | Envia arquivo para a fila (retorna `task_id` e posição) |
| `GET` | `/jobs/{task_id}` | Status/progresso da tarefa |
| `POST` | `/jobs/{task_id}/cancel` | Cancela a tarefa |
| `GET` | `/download/{token}` | Lista formatos disponíveis de um token |
| `GET` | `/download/{token}/{format}` | Baixa o arquivo (txt/docx/pdf/pdf_ua/html/mp3/zip) |
| `GET` | `/history?limit=20` | Histórico de conversões |
| `GET` | `/stats` | Estatísticas agregadas |
| `GET` | `/health` | Status do servidor e do modelo de IA |

> **Nota:** a fila e o estado das tarefas vivem em memória na API; jobs são perdidos se a API reiniciar. Tokens de download e histórico persistem em SQLite.

## Instalação

### Usando uv (recomendado)

O repositório fixa o Python 3.12 em `.python-version`, a mesma versão usada pela imagem Docker. O `uv` lê esse arquivo e baixa o interpretador se for preciso.

```bash
uv lock --check
uv sync --locked
cp .env.example .env   # configure as chaves (IA, SMTP, Telegram)
```

Depois de um `git pull`, `uv run python scripts/sync_env.py` acrescenta as chaves adicionadas ao `.env.example` desde a criação do seu `.env` e lista as chaves do seu `.env` que parecem depreciadas (`--check` apenas relata).

## Execução

### Tudo em um comando (API + web + Telegram)

```bash
uv run python -m frontend.run
# ou: uv run acessilia
```

Inicia as interfaces listadas em `ENABLED_INTERFACES` (padrão: `api,telegram,web`):
- API em `http://localhost:8000`
- Painel web em `http://localhost:8001`
- Telegram (requer `BOT_TOKEN`; configuração, testes e uso em grupos em [docs/telegram.pt-br.md](docs/telegram.pt-br.md))

### API isolada (para deploy de múltiplos processos)

```bash
uv run python -m backend.api.run
```

Depois, o painel web e o Telegram apontam para `API_BASE_URL` (padrão `http://localhost:8000`).

### Somente web ou somente Telegram

Edite `ENABLED_INTERFACES` em `.env`, ex.: `api,web`. A API deve sempre estar habilitada (ou rodando em outro processo) para os clientes funcionarem.

## Internacionalização (i18n)

O projeto é internacionalizado em `en_US` (padrão) e `pt_BR` usando **Babel** (`babel` no `pyproject.toml`). Os textos visíveis ao usuário, as respostas aos comandos do bot do Telegram, os e-mails e as linhas de log do servidor são variabilizados por meio de arquivos de strings por locale (`libs/core/src/acessilia_core/i18n/locales/<locale>/LC_MESSAGES/messages.po`), e o locale escolhido em runtime decide qual arquivo de strings é usado para a substituição de variáveis — adicionar um novo locale suportado exige apenas um novo arquivo de strings (mudanças mínimas de código).

- O locale do servidor ativo é negociado a partir de `LOCALE`/`LANGUAGE` no ambiente contra os locales suportados, caindo no padrão `en_US`; o bot do Telegram ainda detecta o idioma de cada usuário e responde no próprio locale do usuário quando ele é oferecido por `I18N_LOCALES_ACTIVE` no `.env` (seção no rodapé: `LOCALE`, `I18N_LOCALES_ACTIVE`).
- O código busca as strings por meio de `t()` em [libs/core/src/acessilia_core/i18n/__init__.py](libs/core/src/acessilia_core/i18n/__init__.py) usando ids de mensagens canônicos em inglês definidos como constantes `MSG_*`/`LOG_*`/`EXE_*`; se uma tradução estiver ausente para o locale ativo, o Babel recorre ao msgid original em inglês sem modificação.
- Os comandos portugueses (`/ativar`, `/ajuda`, ...) continuam funcionando em qualquer locale, cada um com um alias em inglês (`/activate`, `/help`, ...) — as listagens de comandos e as respostas são renderizadas no locale do usuário.

A documentação completa — onde ficam os arquivos de i18n, como adicionar uma nova string, como internacionalizar um arquivo já escrito e como adicionar e ativar um novo locale — está em [docs/i18n.md](docs/i18n.md). (Inglês: [documentation in English](docs/i18n.md))

## Testes

Instale as dependências de desenvolvimento:

```bash
uv lock --check
uv sync --locked --extra dev
```

Execute as suítes do core sem E2E, da docstruct e do SDK:

```bash
make test-all
```

O GitHub Actions repete essa validação em Python 3.12 para todo pull request direcionado à `main`, à `develop` ou a `release/**`. Falhas, erros e testes pulados são rejeitados. Consulte o [guia de contribuição](CONTRIBUTING.md) para preparar o ambiente e entender o fluxo de revisão.

## Notebooks Interativos

O diretório [`docs/notebooks/`](docs/notebooks/) contém notebooks Jupyter que demonstram e diagnosticam o pipeline de forma interativa:

- **[Diagnóstico do Pipeline PDDL](docs/notebooks/diagnose_pipeline_pddl.ipynb)** — percorre cada etapa do pipeline PDDL (obtenção de dataset via Toolbox, extração de estrutura, construção do manifesto, detecção visual, enriquecimento de imagens, renderização de texto e inspeção de cache). O notebook busca imagens de exemplo do `acessilia-dataset` através da API de datasets da Toolbox — sem caminhos locais fixos.

Para executar os notebooks:

```bash
uv lock --check
uv sync --locked --extra dev
uv run --with jupyter jupyter notebook docs/notebooks/
```

Ou abra-os diretamente no VS Code e execute as células com o suporte nativo a notebooks.

## Docker

### Usando a imagem pronta

Quando a CI da `main` passa, o GitHub Actions publica automaticamente a imagem Linux amd64 `main` no GitHub Container Registry. A imagem não traz Docling nem modelos de OCR ou de fórmulas: a extração estrutural, o OCR e o reconhecimento de fórmulas rodam na Toolbox.

```bash
docker pull ghcr.io/a11ydevs/acessilia:main
docker run --rm \
        --env-file .env \
        -p 8000:8000 \
        -p 8001:8001 \
        -v "$PWD/var:/app/var" \
        ghcr.io/a11ydevs/acessilia:main
```

Para reproduzir uma versão exata, use `sha-<commit>`, mostrada na execução do workflow **Delivery**.

Para um servidor de producao com atualizacao automatica da `main`, use:

```bash
./scripts/setup-producao.sh
```

O procedimento completo de promocao, validacao e rollback esta em [docs/producao-systemd.md](docs/producao-systemd.md).

### Construindo localmente

```bash
docker compose up -d --build
```

O container expõe `8000` (API) e `8001` (web), persiste tudo em `./var` e roda o healthcheck em `/api/v1/health`.

### Medindo o pipeline

`scripts/benchmark_pipelines.py` executa o pipeline PDDL sobre um arquivo e grava um relatório com o tempo, um resumo da estrutura e os arquivos exportados:

```bash
python scripts/benchmark_pipelines.py tests/fixtures/tutorials/java-oo-3pgs.pdf \
        -o temp/output/benchmark/java-oo-3pgs \
        --export-formats txt,pdf,pdf_ua
```

## Contribuindo

1. Fork o repositório.
2. Crie uma branch de feature.
3. Escreva testes para a nova funcionalidade.
4. Rode `make test-all` e corrija falhas, erros ou skips.
5. Envie um pull request.

As regras detalhadas estão em [CONTRIBUTING.md](CONTRIBUTING.md).

## Segurança

Relate vulnerabilidades em privado pela aba Security do repositório; não abra issue pública. Veja [SECURITY.pt-br.md](SECURITY.pt-br.md) para versões suportadas e o processo.

## Licença

MIT © 2026 Jhonata Fernandes Cordeiro

