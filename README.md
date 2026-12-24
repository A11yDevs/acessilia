# acessilia

[![CI](https://github.com/A11yDevs/acessilia/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/A11yDevs/acessilia/actions/workflows/ci.yml)
[![Delivery](https://github.com/A11yDevs/acessilia/actions/workflows/delivery.yml/badge.svg?branch=main)](https://github.com/A11yDevs/acessilia/actions/workflows/delivery.yml)

**acessilia** is an open-source project that extracts, classifies, and makes documents (PDF, DOCX, images, etc.) accessible using LLMs (Ollama, OpenRouter) and a modular pipeline.

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](README.pt-br.md)

## Architecture

The project follows the *Domain → Application → Interface* layering:

- **backend** – domain logic (agents, AI clients, pipeline, exporters) plus the **REST API** (the core).
- **frontend** – the API's clients: web panel, Telegram bot, and CLI.
- **tests** – unit test suite covering most modules.

TXT, HTML, Pandoc AST and benchmark Markdown serialization share the pure
`docstruct.export.walk` traversal, with a visitor for each format's current
selection and rendering policy. The Toolbox renders every
delivered format: TXT and HTML through `document.export.canonical@1`, without a
local fallback, and DOCX and PDF/UA through their own capabilities. See the
[export architecture](docs/architecture.md#2-canonical-document--export-pipeline-libscoresrcacessilia_corepipeline-libscoresrcacessilia_coreexport).


Format metadata is shared by export dispatch, the worker and download surfaces.
`docstruct.export.formats.FormatSpec` owns pure identity; the Core catalogue owns
delivery roles and public filenames; the worker owns execution order and flags.
Legacy PDF downloads and internal benchmark output keep their distinct roles.
See [ADR 0025](docs/adr/0025-format-catalogue-ownership.md).

The accessible-document JSON Schema ships in the docstruct wheel. Consumers
can validate explicitly with an injected engine. Core 0.2.0 also requires schema
conformance after normalization/audit and before profile selection or rendering
([breaking validation change](libs/core/CHANGELOG.md)). The root schema is a checked, generated copy of
the packaged source. See the [schema API](libs/docstruct/README.md#canonical-schema-docstructschemas-docstructvalidation).

The legacy `CanonicalDocument` and `CanonicalSection` dataclasses are deprecated
since docstruct 0.5.3 and retained for compatibility. New document trees use the
builder's schema-defined dictionaries. See the
[migration note](libs/docstruct/README.md#legacy-canonical-dataclasses-deprecated-since-053).

### Standalone API

The **API** (`http://localhost:8000`) is the core: it receives files, enqueues them, processes them with LLMs, exports the accessible formats (TXT, DOCX, PDF/UA, HTML, MP3, ZIP), and makes downloads available via a token. All frontends (web, Telegram, CLI) consume it over HTTP using the shared client `frontend.clients.api_client.ApiClient`.

Main endpoints (`/api/v1`):

| Method | Route | Description |
|---|---|---|
| `POST` | `/jobs` | Submits a file to the queue (returns `task_id` and position) |
| `GET` | `/jobs/{task_id}` | Task status/progress |
| `POST` | `/jobs/{task_id}/cancel` | Cancels the task |
| `GET` | `/download/{token}` | Lists formats available for a token |
| `GET` | `/download/{token}/{format}` | Downloads the file (txt/docx/pdf/pdf_ua/html/mp3/zip) |
| `GET` | `/history?limit=20` | Conversion history |
| `GET` | `/stats` | Aggregated statistics |
| `GET` | `/health` | Server and AI model status |

> **Note:** the queue and task state live in memory inside the API; jobs are lost if the API restarts. Download tokens and the history persist in SQLite.

## Installation

### Using uv (recommended)

The repository pins Python 3.12 in `.python-version`, the same version the Docker image uses. `uv` reads that file, and downloads the interpreter if needed.

```bash
uv lock --check
uv sync --locked
cp .env.example .env   # configure the keys (AI, SMTP, Telegram)
```

After pulling, `uv run python scripts/sync_env.py` appends the keys added to `.env.example` since your `.env` was created and lists the keys of your `.env` that look deprecated (`--check` only reports).

## Running It

### Everything in one command (API + web + Telegram)

```bash
uv run python -m frontend.run
# or: uv run acessilia
```

Starts the interfaces listed in `ENABLED_INTERFACES` (default: `api,telegram,web`):
- API on `http://localhost:8000`
- web panel on `http://localhost:8001`
- Telegram (requires `BOT_TOKEN`; setup, testing and group use in [docs/telegram.md](docs/telegram.md))

### Standalone API (for multi-process deploys)

```bash
uv run python -m backend.api.run
```

Afterward, the web panel and Telegram point at `API_BASE_URL` (default `http://localhost:8000`).

### Web only or Telegram only

Edit `ENABLED_INTERFACES` in `.env`, e.g. `api,web`. The API must always be enabled (or running as another process) for the clients to work.

## Internationalization (i18n)

The project is internationalized in `en_US` (default) and `pt_BR` using **Babel** (`babel` in `pyproject.toml`). User-facing strings, Telegram bot command responses, e-mails, and server-side log lines are variablized through per-locale strings files (`libs/core/src/acessilia_core/i18n/locales/<locale>/LC_MESSAGES/messages.po`), and the runtime-selected locale decides which strings file is used for variable substitution — adding a new supported locale requires only one new strings file (minimal code changes).

- The active server locale is negotiated from `LOCALE`/`LANGUAGE` in the environment against the supported locales, falling back to `en_US`; the Telegram bot additionally detects each user's language and replies in the user's own locale when it is offered by `I18N_LOCALES_ACTIVE` in `.env` (bottom section: `LOCALE`, `I18N_LOCALES_ACTIVE`).
- Code looks up strings through `t()` in [libs/core/src/acessilia_core/i18n/__init__.py](libs/core/src/acessilia_core/i18n/__init__.py) using canonical English message ids defined as `MSG_*`/`LOG_*`/`EXE_*` constants; if a translation is missing for the active locale, Babel falls back to the English msgid unchanged.
- Portuguese slash commands (`/ativar`, `/ajuda`, ...) keep working in every locale, each with a US English alias (`/activate`, `/help`, ...) — command listings and responses render in the user's locale.

Full documentation — where the i18n files live, how to add a new string, how to internationalize an existing file, and how to add and activate a new locale — is in [docs/i18n.md](docs/i18n.md). (Brazilian Portuguese: [português brasileiro](docs/i18n.pt-br.md))

## Tests

Install the development dependencies:

```bash
uv lock --check
uv sync --locked --extra dev
```

Run the non-E2E core, docstruct and SDK suites:

```bash
make test-all
```

GitHub Actions repeats this validation on Python 3.12 for every pull request targeting `main`, `develop`, or `release/**`. Failures, errors, and skipped tests are all rejected. See the [contribution guide](CONTRIBUTING.md) to set up the environment and learn the review flow.

## Interactive Notebooks

The [`docs/notebooks/`](docs/notebooks/) directory contains Jupyter notebooks that demonstrate and diagnose the pipeline interactively:

- **[PDDL Pipeline Diagnostic](docs/notebooks/diagnose_pipeline_pddl.ipynb)** — walks through each stage of the PDDL pipeline (dataset retrieval via Toolbox, structure extraction, manifest building, visual detection, image enrichment, text rendering, and cache inspection). The notebook fetches sample images from the `acessilia-dataset` through the Toolbox dataset API — no hardcoded local paths required.

To run the notebooks:

```bash
uv lock --check
uv sync --locked --extra dev
uv run --with jupyter jupyter notebook docs/notebooks/
```

Or open them directly in VS Code and execute cells with the built-in notebook support.

## Docker

### Using the ready-made images

Once CI on `main` passes, GitHub Actions automatically publishes the `main` Linux amd64 image to the GitHub Container Registry. The image holds no Docling, OCR or formula model: structural extraction, OCR and formula recognition run on the Toolbox.

```bash
docker pull ghcr.io/a11ydevs/acessilia:main
docker run --rm \
        --env-file .env \
        -p 8000:8000 \
        -p 8001:8001 \
        -v "$PWD/var:/app/var" \
        ghcr.io/a11ydevs/acessilia:main
```

To reproduce an exact version, use `sha-<commit>`, as shown by the **Delivery** workflow run.

For a producion server that updates main automatically use:

```bash
./scripts/setup-producao.sh
```

The complete promotion, validation, and rollback procedure is in [docs/producao-systemd.md](docs/producao-systemd.md).

### Building locally

```bash
docker compose up -d --build
```

The container exposes `8000` (API) and `8001` (web), persists everything under `./var`, and runs its health check at `/api/v1/health`.

### Benchmarking the pipeline

`scripts/benchmark_pipelines.py` runs the PDDL pipeline on one file and writes a report with its timing, a structure summary and the exported files:

```bash
python scripts/benchmark_pipelines.py tests/fixtures/tutorials/java-oo-3pgs.pdf \
        -o temp/output/benchmark/java-oo-3pgs \
        --export-formats txt,pdf,pdf_ua
```

## Contributing

1. Fork the repository.
2. Create a feature branch.
3. Write tests for new functionality.
4. Run `make test-all` and fix any failures, errors, or skipped tests.
5. Open a pull request.

Detailed rules live in [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

Report vulnerabilities privately through the repository's Security tab; do not open a public issue. See [SECURITY.md](SECURITY.md) for supported versions and the process.

## License

MIT © 2026 Jhonata Fernandes Cordeiro
