# Inventário causal e baseline do planejamento (#934, PR 1)

Inglês: [versão em inglês](causal-planning-inventory.md).

Este é o primeiro passo da [#934](https://github.com/A11yDevs/acessilia/issues/934): levar a composição causal dos workflows do Python do core para o domínio simbólico PDDL. Ele registra quais regras Python decidem a composição hoje, o que elas são e quanto pesam, antes que qualquer uma delas mude de lugar. As decisões que decorrem disso estão na [ADR-0037](../adr/0037-causal-planning-profile.pt-br.md).

Dois arquivos são a fonte de verdade, e esta página os resume:

- [`causal-planning-inventory.json`](causal-planning-inventory.json): as responsabilidades curadas. Cada uma aponta para símbolos reais do código (`caminho::Nome.qualificado`); um teste recusa um símbolo que não existe.
- [`causal-planning-baseline-0.3.43.json`](causal-planning-baseline-0.3.43.json): o baseline medido. Ele é gerado por [`scripts/bench/causal_planning.py`](../../scripts/bench/causal_planning.py) na revisão indicada no inventário. A ferramenta recusa uma árvore de trabalho cujo runtime difere dessa revisão.

[`causal-planning-baseline-0.3.34.json`](causal-planning-baseline-0.3.34.json) é a mesma medição no Core 0.3.34 (`61229c78`), mantida para comparação.

## Onde a composição é decidida hoje

O domínio (2.4) tem três ações genéricas: `start-job`, `execute-obligation` e `complete-job`. Um método é um objeto, e o efeito nominal de uma ação é "a obrigação está satisfeita". Todo o resto é decidido em Python antes de o problema chegar a um planejador:

- **Detectores e modelos** criam as obrigações. Elas são as metas intermediárias, por exemplo `verbalize-formula` para cada fórmula ou `recognize-formulas` para o documento.
- **Regras de reconciliação e cobertura** declaram suas dependências.
- **Uma lista de métodos por kind** fixa as alternativas, cada uma com um custo.
- O compilador projeta o fecho, já construído, das obrigações selecionadas. O planejador padrão (`InternalReferencePlanner`) o ordena topologicamente e escolhe localmente o método executável mais barato. O Fast Downward resolve o mesmo problema, mas recebe a decomposição já feita.

## As responsabilidades, classificadas

O inventário tem 25 responsabilidades curadas, não uma contagem exaustiva de regras. Um símbolo pode ter vários papéis.

| Classificação | Responsabilidades | O que é | Destino na #934 |
|---|---|---|---|
| **causal** | `base-needs`, `type-reclassification`, `document-causality` | O Python decide quais metas intermediárias existem, sua ordem e suas alternativas | Vira estrutura do domínio: ações tipadas, pré-condições e efeitos (ADR-0037) |
| **mista** | `text-needs`, `layout-needs`, `fusion-needs`, `formula-recognition`, `formula-methods`, `canonical-math` | Percepção ou algoritmo local entremeados com escolhas causais | Separar: percepção e avaliação ficam no Python; a parte causal migra |
| **projeção** | `need-materialization`, `availability`, `problem-projection`, `planning-seam`, `retired-kinds` | Constrói fatos, identidades e o problema a partir do estado observado | Fica no Python; projeta fatos novos em vez de cadeias prontas |
| **política** | `bootstrap`, `document-coverage`, `delivery-policy`, `replan-policy` | Admissão, criticidade, orçamentos, metas | Fica no Python como política, expressa em metas e restrições |
| **verificação** | `nominal-validation`, `derived-invalidation`, `observed-execution`, `checkpoint-identity` | Verificações independentes de planos, resultados e estado retomado | Fica; valida também a semântica do novo perfil |
| **operacional** | `local-runtime-debt`, `formula-sdk` | Execução local e composição no SDK | #804 e #639, não a #934 |
| **busca legada** | `reference-search` | A busca especializada do planejador interno | Referência só para o domínio 2.4; o novo perfil não roda nela |

## Regras duplicadas entre Python e PDDL

- **Dependências:** `document-causality` declara em Python as arestas entre passos de documento, e o compilador as projeta como fatos PDDL. A ordem é dita uma vez em Python e repetida em PDDL; o planejador nunca a deduz.
- **Alternativas:** `base-needs` e `formula-methods` dão a cada kind sua lista de métodos e custos. No domínio, as alternativas são só fatos `admissible` sobre essas listas.
- **Prontidão:** `reference-search` e `nominal-validation` deduzem de novo, a partir dos mesmos fatos de dependência, qual obrigação está pronta.

Essas duplicações medem o trabalho: no novo perfil, cada uma deve ser dita uma vez, como estrutura do domínio.

## Escopo já entregue por outras issues

| Issue | Entregue | O que a #934 reaproveita |
|---|---|---|
| #640 | Passos de enriquecimento dentro do plano (M1–M4b); ciclo fechado com replanejamento por falha e por descoberta e orçamentos; retomada por checkpoint; metas do job separadas da seleção do plano (#883); predecessores declarados entre passos (#865) | O executor, os checkpoints, os orçamentos de replanejamento e o harness diferencial. A composição de fragmentos (#640 PR 2) é dependência e não é reimplementada |
| #804 | Restam 16 métodos transitórios. O `norm-fix` foi migrado; o `latex-normalizer` (#977), o `rep-guard` (#988) e o `pandoc-code` (#997) foram aposentados depois da auditoria pré-migração | O mecanismo de aposentadoria (`manifest/retired.py`, `pipeline/retired_checkpoints.py`) e a política de auditoria em `toolbox-runtime-placement` |
| #735 | Toolbox como executor operacional único; separação do SDK operacional; transporte MCP | Vínculos com capacidades por id e versão exata |
| #871 | Conversões de fórmula com proveniência, invalidadas seletivamente (ADR-0036) | Um fato do piloto sobre uma conversão precisa da mesma proveniência |

## Baseline (Core 0.3.43, `ee453806`)

Peso estático das responsabilidades curadas. São limites superiores, não uma meta de remoção:

| | 0.3.34 | 0.3.43 |
|---|---|---|
| Responsabilidades curadas | 24 | 25 (`retired-kinds` acrescentada) |
| Linhas não vazias nos trechos de função curados | 1.804 | 1.920 |
| Linhas dos módulos do Core (não vazias, módulos envolvidos) | 7.348 | 7.906 |
| Funções do Core nesses módulos | 296 | 316 |
| Métodos locais transitórios | 19 | 16 |

Pipeline inteiro por caso diferencial. É um simulador do contrato, offline: sem rede e sem latência real de provider.

| Caso | Compilações | Buscas | Execuções | Chamadas de capacidade | Chamadas fora do executor |
|---|---|---|---|---|---|
| degraded | 2 | 2 | 2 | 17 | 3 |
| dual-provider | 2 | 2 | 2 | 23 | 10 |
| formulas | 2 | 2 | 2 | 19 | 5 |
| inline-math | 1 | 1 | 1 | 15 | 7 |
| mostly-visual | 2 | 2 | 2 | 6 | 2 |
| multi-page | 1 | 1 | 1 | 17 | 3 |
| tables | 1 | 1 | 1 | 6 | 2 |
| text-and-picture | 1 | 1 | 1 | 6 | 2 |
| text-normalization | 1 | 1 | 1 | 4 | 2 |

As "chamadas fora do executor" são o bootstrap (extração e inspeção de mídia) e a construção canônica. Em `formulas`, a construção canônica faz 3 chamadas a `math.verbalize` que o plano não contém (`canonical-math`, ADR-0036). Um perfil causal que diz planejar todo passo semântico precisa dar conta delas.

As medianas de tempo estão no JSON. Elas variam entre execuções do simulador e não são comparadas aqui.

## Limites

- O inventário é curado, não exaustivo, e seus números de linhas limitam módulos inteiros.
- O backend medido é o interno padrão; o Fast Downward é validado à parte pelo CI fixado (#790).
- Cada caso roda num processo novo, e o número de memória inclui os imports.
