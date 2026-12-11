# Baseline de desempenho — fatia de viabilidade do Core 0.3.0

> English version: [performance.md](performance.md).

Este é o registro da fase 0 da [issue #370](https://github.com/A11yDevs/acessilia/issues/370),
limitado à fatia de viabilidade do Core 0.3.0. Ele acrescenta
**instrumentação e um método reproduzível**: o serviço passa a registrar o
tempo de cada fase de um job, o repositório registra quais documentos um
baseline mede, e os comandos abaixo repetem a medição. Não há mudança de
comportamento: o mesmo pipeline roda, com registros a mais no arquivo de log.

As escolhas que a issue deixou abertas ficam assim:

| Decisão | Escolha | Motivo |
|---|---|---|
| Onde os números ficam | Linhas de log estruturadas para os números por estágio e de cache; `GET /api/v1/metrics` para fila e chamadas de modelo | O endpoint já existe e pertence ao [ADR-0034](../adr/0034-model-call-admission-metrics.md); estágio e cache não têm superfície maior que o próprio log |
| Onde o corpus mora | Metadados (identificador, hash, páginas) neste repositório | Nenhum documento de usuário e nenhuma cópia do dataset é armazenada aqui |
| SLOs | Nenhum | A meta só é definida depois de existir baseline, e isso é trabalho posterior (#238) |
| Otimização, campanhas de carga, profiling | Fora de escopo | Esta fatia apenas torna a medição repetível |

Este documento não amplia o ADR-0034: ele lê o endpoint que aquele ADR define.
O workstream mais amplo continua em #238, e o lado de alertas compartilha esta
instrumentação com a [#349](https://github.com/A11yDevs/acessilia/issues/349).

## O que é registrado

`acessilia_core.telemetry` escreve um objeto JSON por linha no log que o
serviço já tem (`acessilia_core.logger`), em `DEBUG`: o sink diário em arquivo
mantém `DEBUG` sempre, então o baseline é medido a partir de
`logs/bot_<data>.log` sem elevar o nível que um operador vê no stderr. Não há
contador, função pública nem estado em código de produção.

| `event` | Escrito por | Campos |
|---|---|---|
| `stage` | `backend/service.py` (`job`, `cache_lookup`, `pipeline`, `canonical`, `cache_store`) e `backend/api/worker.py` (`export`, `audit`, `audio`, `package`) | `stage`, `duration_ms`, `outcome` (`ok`, `error`, `cancelled`, `skipped`), `task_id`, e os campos próprios da fase: `bytes`, `page_count`, `provider`, `cache_hit`, `format` |
| `cache` | `backend/services/cache.py`, por leitura e por gravação | `phase`, `layer` (`processing` para um documento, `region` para uma imagem de região), `outcome` (`hit`, `miss`, `expired`, `error`, `stored`, `failed`), `cache_hit`, `lookup_ms` ou `store_ms`, `bytes` |

Um registro omite o campo que não conhece em vez de adivinhar: um `stage` que
falhou antes de o pipeline saber a contagem de páginas não leva `page_count`.

Por job, o vocabulário pedido pela issue fica completo: `task_id` em todo
`stage`, `stage` e `duration_ms` em todo `stage`, `page_count` e `bytes` nos
registros `pipeline` e `job`, `provider` em `pipeline` e `job`, e `cache_hit`
em `cache_lookup`, `cache` e `job`.

### Fila e chamadas de modelo

Os números de fila e de chamadas de modelo **não** são duplicados no log. O
serviço os exporta em `GET /api/v1/metrics`, protegido pelo token de
observabilidade, como o ADR-0034 define:

| Grupo | O que responde |
|---|---|
| `queue` | Jobs esperando, ativos e concluídos, os desfechos (`failed`, `cancelled`, `interrupted`), itens cancelados antes de começar e os totais monotônicos de espera e de execução em segundos |
| `model_calls` | Workers e capacidade pendente, chamadas submetidas e admitidas, desfechos do provedor, expirações, rejeições por capacidade e por encerramento, chamadas abandonadas/canceladas/fechadas e o uptime do dono |
| `admission` | Retentativas de admissão e sua recuperação, passos de método adiados e objetos deixados degradados por `admission_rejected` |
| `capacity` | Os workers, o orçamento pendente, a concorrência da fila e a concorrência de visão que o processo realmente executa |

Esses contadores são locais ao processo e zeram com ele, e não trazem percentil
por job: a análise os reporta como estão, com as duas médias que os totais da
fila permitem.

### O que esta instrumentação não vê

| Observação | Situação | Motivo |
|---|---|---|
| As fases internas do core (inspeção de mídia, manifesto, enriquecimento, planejamento, execução) como tempos separados | Não registradas | Medi-las exige chamadas dentro de `pipeline/orchestrator.py`, que está no limite de tamanho de módulo (`tests/fixtures/module_size_allowlist.json`, decisão D4). O serviço registra o pipeline inteiro como um `pipeline` |
| Retentativas | Não contadas no log | As decisões de retry ficam nos agentes e no transporte do SDK; o endpoint reporta as retentativas de admissão que o Core informa por suas portas (ADR-0034) |
| Latência por capacidade da Toolbox | Não registrada pelo core | O transporte é do SDK; o serviço enxerga o `export` e o pipeline como um todo |
| Captura de scanner | Não existe no corpus | O dataset não tem digitalização; os renders degradados fazem esse papel e estão marcados no corpus |

## O corpus

Quinze documentos de [A11yDevs/acessilia-dataset](https://github.com/A11yDevs/acessilia-dataset),
fixados na revisão `05da99a139795a265895dfe6eda22e52b78872a9`. O registro é
[`performance/corpus.json`](performance/corpus.json): identificador, nome do
arquivo, SHA-256, tamanho em bytes, contagem de páginas e as categorias que cada
documento cobre. Nenhum documento é armazenado neste repositório — um documento
que também é fixture de teste aparece com a cópia local, para que o hash possa
ser verificado sem o clone.

| ID | Arquivo | Categoria | Páginas | Bytes | SHA-256 |
|---|---|---|---:|---:|---|
| 001 | `java-oo-3pgs.pdf` | text-only | 3 | 193.244 | `2ec8bda39e8d…` |
| 002 | `java-oo-369pgs.pdf` | mixed | 369 | 10.429.830 | `0cdfa28247fc…` |
| 003 | `java-oo-caps-9-11-39pgs.pdf` | mixed | 39 | 978.279 | `822dbccf6ffe…` |
| 004 | `java-oo-tables-pg26.pdf` | table-heavy | 1 | 358.314 | `b5dbe02e17dd…` |
| 005 | `sunset-skyline.jpeg` | image-heavy | 1 | 130.493 | `efe4501b2bf0…` |
| 006 | `grandezas-e-medidas-42pgs.pdf` | mixed | 42 | 2.260.430 | `ce9874fd3219…` |
| 007 | `grandezas-e-medidas-pg3-42.pdf` | formula-heavy | 1 | 648.946 | `965a50c5055c…` |
| 008 | `grandezas-e-medidas-pg7-42.pdf` | image-heavy | 1 | 642.162 | `6480e5093b89…` |
| 021 | `simples_limpa.pdf` | formula-heavy | 1 | 11.890 | `36284f5a095c…` |
| 022 | `simples_degradada.pdf` | formula-heavy, proxy de scan | 1 | 4.928 | `7a403815d6a9…` |
| 023 | `bhaskara_limpa.pdf` | formula-heavy | 1 | 52.087 | `8534407e604d…` |
| 025 | `integral_limpa.pdf` | formula-heavy | 1 | 49.109 | `c541e310084c…` |
| 031 | `maxwell_limpa.pdf` | formula-heavy | 1 | 63.738 | `cd57c234de7b…` |
| 035 | `grafico_barras.png` | image-heavy | 1 | 9.489 | `d1d0ea0d3bcc…` |
| 036 | `velocidade-instantanea.pdf` | formula-heavy, table-heavy | 5 | 53.109 | `ab72d5c0b524…` |

Cobertura das categorias que a issue nomeia, como o corpus registra: text-only
(001, 002, 003), table-heavy (002, 003, 004, 008, 036), image-heavy (005, 006,
007, 008, 035), formula-heavy (006, 007, 021, 022, 023, 025, 031, 036) e
scanned (022, como render degradado). Cada documento roda nas duas
configurações de fusão de `corpus.json` (`single` e `dual`).

## Reproduzir

```bash
# 1. Materialize o corpus na revisão fixada e confira contra os metadados
#    versionados: 15/15 documentos verificados.
git clone https://github.com/A11yDevs/acessilia-dataset.git tests/dataset
git -C tests/dataset checkout 05da99a139795a265895dfe6eda22e52b78872a9
uv run python scripts/performance_baseline.py verify --root tests/dataset --strict

# 2. Rode o serviço sobre o corpus e envie cada documento uma vez, esperando o
#    job chegar a um estado terminal antes do próximo:
#      curl -F document_file=@tests/dataset/input/001.pdf \
#           -F source=benchmark http://localhost:8000/api/v1/jobs
#    Repita para cada documento de corpus.json, uma vez com FUSION_MODE=single e
#    uma vez com FUSION_MODE=dual (reinicie o serviço para valer a configuração).
#    Limpe o cache (var/temp/cache) antes de cada sequência fria e guarde o log de
#    cada sequência: logs/bot_<data>.log tem todos os registros, porque o sink em
#    arquivo é sempre DEBUG. Envie um documento por vez: QUEUE_MAX_CONCURRENT
#    acima de um misturaria fila e execução no mesmo conjunto de registros.

# 3. Guarde o snapshot do endpoint no fim da sequência (ADR-0034).
curl -H "Authorization: Bearer $OBSERVABILITY_API_TOKEN" \
     http://localhost:8000/api/v1/metrics > var/perf/metrics-<configuracao>.json

# 4. Converta o log e o snapshot nas tabelas do baseline (texto, Markdown e
#    formato legível por máquina).
uv run python scripts/performance_baseline.py analyze logs/bot_<data>.log \
    --metrics var/perf/metrics-<configuracao>.json \
    --markdown --json var/perf/baseline-<configuracao>.json
```

`analyze` imprime a duração por estágio (p50, p95 e máximo; o JSON também traz
a contagem de páginas de cada execução), a taxa de acerto por camada de cache
com o tempo de leitura e gravação e os bytes armazenados, e — a partir do
snapshot — os contadores da fila com a espera e a execução médias por job
concluído, e os contadores de chamadas de modelo com suas razões sobre
`submitted`. Os percentis são de posto mais próximo, então todo valor impresso
é um valor medido.

Uma execução só conta como registro do baseline com o ambiente escrito ao lado:
o commit do core, as versões da Toolbox e dos provedores, as configurações
`TOOLBOX_*` e `AI_CLIENT`, a quantidade de CPUs e a memória da máquina, e se o
cache estava frio.

## O registro

### Verificação da instrumentação

Os registros funcionam de ponta a ponta. Uma execução local de
`service.process` sobre dois documentos de fixture, cada um uma vez com cache
frio e uma vez quente, 22 registros, analisada pelo comando acima, na revisão
que adiciona este documento (macOS, Python 3.12.13, um processo). O pipeline é
um stub nessa execução — devolve um payload pequeno em vez de extrair um
documento — então as linhas `pipeline` e `job` medem o custo do próprio serviço
em volta dele, e **não** são um baseline de documento.

| Estágio | Desfecho | Execuções | p50 (ms) | p95 (ms) | máximo (ms) |
|---|---|---:|---:|---:|---:|
| `cache_lookup` | ok | 4 | 3,7 | 5,5 | 5,5 |
| `cache_store` | ok | 2 | 4,6 | 6,2 | 6,2 |
| `canonical` | ok | 4 | 0,2 | 3,4 | 3,4 |
| `job` | ok | 4 | 8,4 | 19,1 | 19,1 |
| `pipeline` | ok | 2 | 1,5 | 3,4 | 3,4 |

| Camada | Fase | Contagem | Taxa de acerto | Desfechos | p50 (ms) | p95 (ms) | Bytes |
|---|---|---:|---:|---|---:|---:|---:|
| processing | lookup | 4 | 0,5 | `{"hit": 2, "miss": 2}` | 0,7 | 1,4 | 497 |
| processing | store | 2 | — | `{"stored": 2}` | 2,1 | 2,6 | 497 |

A taxa de acerto de cache por job é 0,5, como as duas execuções quentes
implicam. Os grupos de fila e de chamadas de modelo do endpoint não foram lidos
nesta verificação.

### Baseline de documento

**Não registrado nesta fatia.** Produzi-lo exige uma Toolbox e um provedor de
modelo acessíveis a partir do ambiente de medição; a implementação da fase 0
foi entregue sem um, e um número inventado aqui seria pior do que a lacuna. As
tabelas são preenchidas executando §Reproduzir e colando a saída `--markdown` de
cada configuração ao lado do registro de ambiente; a forma legível por máquina
vai para `var/perf/baseline-<configuracao>.json`.

Até então, os números acima são a única evidência medida, e cobrem as fases do
próprio serviço e o cache, não a extração.

## Limites do registro

- Uma medição é uma execução em uma máquina: o corpus e os comandos a tornam
  repetível, não estatisticamente significativa. Tamanho de amostra e variância
  são trabalho posterior (#238).
- A configuração `dual` exige dois provedores de estrutura saudáveis na Toolbox;
  sem eles, os registros dessa configuração descrevem uma execução degradada, e
  seus campos `outcome` devem ser lidos antes dos tempos.
- O cache é um cache de arquivos compartilhado pelo processo; uma execução
  quente mede o cache, uma fria mede o pipeline. As duas são úteis e são
  registradas separadamente.
- Os contadores do endpoint são locais ao processo: um restart os zera, e
  `model_calls.uptime_seconds` é como um dono substituto é reconhecido. Uma
  implantação com várias réplicas agrega por instância; este documento não
  pretende um total entre réplicas.
- Nenhum SLO decorre deste documento. Um limiar definido sobre os números de uma
  máquina não sobreviveria em outra.
