# Dr.DocBench — Benchmark de extração de estrutura

> Documentação em português brasileiro também disponível: [versão pt-BR](drbench.pt-br.md)

Dr.DocBench é a shared task de referência usada para avaliar provedores de
extração de estrutura documental (Docling, MinerU, etc.) dentro do pipeline
Acessilia. Este documento descreve o fluxo, os scripts e os resultados do
ciclo de comparação **Docling vs MinerU**.

## Visão geral

```
página (imagem) → Toolbox capability document.structure.extract (provider)
                → provider payload → árvore canônica (scripts/bench/core.py)
                → docstruct.export.markdown → predictions/<item>.md
                → docstruct.evaluation (métricas) → report.json, pages.jsonl, drilldown.csv
```

O fluxo roda pelo harness de benchmark (`python -m scripts.bench`, ver
[bench.md](bench.md)). O provedor é selecionado por `--provider` (ex.: `docling`,
`mineru`) e repassado ao `ToolboxStructureClient` do SDK (via `make_toolbox_client`). A Toolbox roteia para o
provider registrado em `providers-config.yaml` (endpoints `docling-serve` e
`mineru-serve`).

## Métricas

As métricas ficam em `docstruct.evaluation.metrics` e seguem o contrato EvalAI
do Dr.DocBench:

| Métrica | Escopo | Escala |
|---|---|---|
| `text_ed` | Levenshtein normalizado do texto da página | 0–1 (menor = melhor) |
| `reading_order` | Edit distance de sequência de blocos | 0–100 |
| `teds` | Similaridade de árvore (Zhang-Shasha) de tabelas HTML | 0–100 |
| `cdm` | F1 token-based de fórmulas LaTeX display | 0–100 |
| `overall` | Média dos componentes disponíveis × 100 | 0–100 |

Componentes sem objetos dos dois lados (ex.: página sem tabelas) são
**non-scorable** (`None`) e ficam de fora do overall — comportamento idêntico
ao EvalAI.

## Como rodar

```bash
uv run python -m scripts.bench download --dataset drdocbench --split dev --limit 100
uv run python -m scripts.bench run --dataset drdocbench --split dev --provider mineru --run mineru
uv run python -m scripts.bench run --dataset drdocbench --split dev --provider docling --run docling
uv run python -m scripts.bench score --dataset drdocbench --split dev --run mineru
```

Saídas em `var/bench/drdocbench/dev/<run>/`: `report.json` (agregado),
`pages.jsonl` e `drilldown.csv` (por página, piores primeiro). Em cluster
Slurm, `scripts/bench/slurm/bench.sbatch` sobe o provider e a Toolbox dentro do
job. Os scripts que produziram os resultados abaixo (`scripts/drbench/`) estão
na tag `drbench-2026-snapshot`; ver [drbench/experiments/CODE.md](drbench/experiments/CODE.md).

## Resultados do ciclo Docling vs MinerU (2026-09-15)

Amostra: 10 páginas do split `dev` com GT local (`adf0ea9c…_p32`–`p41`,
livro de arquitetura — texto corrido, sem tabelas/fórmulas).

| Métrica | MinerU | Docling | Δ |
|---|---|---|---|
| text_ed | 77.58 | 80.89 | −3.31 |
| reading_order | 78.11 | 81.42 | −3.31 |
| **overall** | **77.84** | **81.15** | **−3.31** |

Por página (overall):

| Página | MinerU | Docling | Melhor |
|---|---|---|---|
| p32 | 88.23 | 93.04 | docling |
| p33 | 90.97 | 89.36 | **mineru** |
| p34 | 55.66 | 71.71 | docling |
| p35 | 0.00 | 0.00 | empate (investigar GT) |
| p36 | 97.52 | 98.60 | docling |
| p37 | 96.97 | 96.49 | **mineru** |
| p38 | 94.30 | 91.88 | **mineru** |
| p39 | 82.99 | 82.82 | **mineru** |
| p40 | 95.60 | 96.25 | docling |
| p41 | 76.18 | 91.37 | docling |

### Leitura dos resultados

- **MinerU é comparável ao Docling** (gap de ~3 pontos no overall), vencendo em
  4 de 10 páginas.
- Falhas pontuais graves em p34 (−16.1) e p41 (−15.2): o MinerU descarta
  elementos que o Docling preserva (títulos curtos, legendas de figura,
  numeração de página) — ver comparação de árvores no notebook.
- `teds` e `cdm` ficaram **non-scorable**: a amostra não contém tabelas nem
  fórmulas. Para exercitá-las, ampliar a amostra com páginas do dataset que
  contenham esses objetos.
- p35 pontua 0 nos dois providers — suspeita de problema no GT, não nos
  providers.

### Comparação de árvores canônicas

A árvore canônica de cada provider pode ser inspecionada lado a lado:

```python
from scripts.bench.core import payload_to_canonical
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from backend.config.core_config import core_config_from_settings
from acessilia_core.toolbox.toolbox_client import make_toolbox_client

toolbox = core_config_from_settings().toolbox
client = make_toolbox_client(ToolboxStructureClient, toolbox, provider="mineru")  # ou "docling"
try:
    result = await client.extract_structure(file_path=page_image)
finally:
    await client.close()
canonical = payload_to_canonical(result)
```

The full experiment is reproduced with the benchmark harness:
[Benchmark harness](bench.md) (`python -m scripts.bench download|run|score`).
The old onboarding and comparison notebooks were retired together with the
`scripts/drbench` pipeline and `ToolboxClient` they imported; `docs/bench.md` is
the maintained entry point.

## Integração do MinerU na Toolbox

O provider `mineru` roda como serviço separado (`mineru-serve`, porta 5002) e
a Toolbox o consome via HTTP — sem runtime de ML na Toolbox:

- Config: `MINERU_SERVE_URL` no `.env.local` da Toolbox (resolvido por
  `expand_env()` em `providers-config.yaml`).
- Adapter: `acessilia_toolbox/providers/mineru.py` (chama `POST /file_parse`)
  + `mineru_document.py` (facade `middle_json` → contrato do normalizer:
  `iterate_items()`, `prov` com page_no 1-based, `pages` como dict).

## What became standard in Acessilia

The benchmark work produced capabilities that are now standard in the product.
The rule is: **deterministic with evidence of gain becomes a default; anything
that consumes a model only enters when the Toolbox exposes the capability.**

| Capability | Where it lives | Default |
|---|---|---|
| Verse/record chunking | `docstruct.fusion.verse` | on (`verse_chunk` 300) |
| Marginal line numbers | `docstruct.fusion.line_numbers` | on |
| Provider flood guard | `docstruct.fusion.flood` | on |
| Tail-join (`tj3`) | `docstruct.fusion.tailjoin` | on (`end/50/3/hdr`) |
| Repetition guard | `docstruct.fusion.repetition` | on |
| Header/footer at the end | `docstruct.fusion.hf_end` | on |
| Text normalization | `docstruct.text.norm_fix` | on |
| Upscale before OCR | `docstruct.imaging.policy` | off (no caller) |
| Orientation correction | `docstruct.imaging.policy` | off (no caller) |
| Pairwise VLM judge | `docstruct.fusion.judge` | off (consumes a model) |
| Page selection/fusion | `docstruct.fusion.page_select` | off (consumes a model) |
| Table specialist | `docstruct.fusion.table_specialist` | off (consumes a model) |
| Tune/holdout discipline | `docstruct.evaluation.holdout` | always applied |

The capabilities are also first-class obligations in the PDDL v2.3 domain
(`adjudicate-page`, `fuse-providers`, `chunk-verse`, `join-tail-blocks`, ...).
They were also exposed as Agno agent tools (`FusionAgent`, `AdjudicationAgent`,
`PageLevelAgent`, `OrderAdjudicationAgent`, `TableSpecialistAgent`); all five
were retired, the other four first (#1138) and `FusionAgent` last, once the
Core migrations of #1119 and #1130 moved its remaining call sites onto the
deterministic capabilities directly (#1137).

**Method caveat:** the best submission, `hyb-v29-judge2-televm-adf-tj3`
(EvalAI 71.01, beyond the paper's method), scored 87.33 on dev: a 16.3-point
dev->test gap. Within the paper's method the best is `differ-v15-hyb` (EvalAI
70.37, gap ~8), and its TEDS did not transfer (dev +5.9 -> test +0.2). No
benchmark preset is a default. Both results are frozen in
[`scripts/drbench/`](../scripts/drbench/README.md). See
[`docs/drbench/experiments/RUNBOOK.md`](drbench/experiments/RUNBOOK.md).

## Relacionados

- [Benchmark harness](bench.md) — download, run and score Dr.DocBench
- [Architecture](architecture.md) — pipeline canônico
- [The PDDL pipeline](pddl_pipeline.md) — orquestração
- [Runbook de reprodução](drbench/experiments/RUNBOOK.md) — retomar os testes de performance
- [Algoritmos do docstruct](docstruct_algorithms.md) — as políticas determinísticas
