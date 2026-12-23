# Inventário causal e baseline do planejamento (#934, PR 1)

Inglês: [versão em inglês](causal-planning-inventory.md).

Este é o primeiro passo da [#934](https://github.com/A11yDevs/acessilia/issues/934): levar a composição causal dos workflows do Python do core para o domínio simbólico PDDL. Ele registra quais regras Python decidem a composição hoje, o que elas são e quanto pesam, antes que qualquer uma delas mude de lugar. As decisões que decorrem disso estão na [ADR-0037](../adr/0037-causal-planning-profile.pt-br.md).

## Arquivos

Estes arquivos são a fonte de verdade, e esta página os resume:

| Arquivo | Papel |
|---|---|
| [`causal-planning-inventory.json`](causal-planning-inventory.json) | O inventário **vivo**: as responsabilidades curadas, cada uma apontando para símbolos reais do código (`caminho::Nome.qualificado`). Ele muda conforme as regras mudam de lugar; um teste recusa um símbolo que não existe no `HEAD`. |
| [`causal-planning-inventory-0.3.43.json`](causal-planning-inventory-0.3.43.json), [`causal-planning-inventory-0.3.34.json`](causal-planning-inventory-0.3.34.json) | Snapshots **congelados**, um por baseline. Nunca são editados. |
| [`causal-planning-baseline-0.3.43.json`](causal-planning-baseline-0.3.43.json) | O baseline atual, no Core 0.3.43 (`ee453806`), medido com o snapshot 0.3.43. |
| [`causal-planning-baseline-0.3.34.json`](causal-planning-baseline-0.3.34.json) | O baseline histórico, no Core 0.3.34 (`61229c78`), medido com o snapshot 0.3.34. Mantido para comparação. |

Cada baseline registra os digests do seu inventário, da sua ferramenta ([`scripts/bench/causal_planning.py`](../../scripts/bench/causal_planning.py)) e da métrica AST (`scripts/architecture_metrics.py`). Um teste verifica que todo baseline arquivado aponta, pelo digest, para o seu snapshot congelado e que as contagens por fase fecham. Os tempos não são comparados.

| Baseline | Revisão | Inventário | Versão da ferramenta |
|---|---|---|---|
| 0.3.34 | `61229c78` | `causal-planning-inventory-0.3.34.json` | `6055d8ac:scripts/bench/causal_planning.py` (schema 1) |
| 0.3.43 | `ee453806` | `causal-planning-inventory-0.3.43.json` | o commit que gravou o baseline por último (`git log -1 -- docs/architecture/causal-planning-baseline-0.3.43.json`), schema 2 |

Quando uma migração remove um símbolo, o inventário vivo é atualizado e registra para onde a regra foi. Os snapshots e os baselines arquivados ficam como estão.

## Como um baseline é gerado

A ferramenta mede uma revisão. Ela se recusa a rodar quando o runtime difere dessa revisão, em qualquer um dos sentidos:

- **Arquivos:** uma mudança rastreada ou um arquivo não rastreado nas fontes do runtime (`libs/*/src`, `backend`, `tests/differential`, os `pyproject.toml` e o `uv.lock`).
- **Imports:** `acessilia_core`, `acessilia_sdk` ou `docstruct` carregados de outro lugar que não o `libs/*/src` deste checkout (um wheel ou outro checkout), ou um arquivo de domínio fora dele.

Os arquivos de medição (a ferramenta, a métrica, o inventário) podem ser mais novos que a revisão. O runtime não pode. O pin do Fast Downward é lido da revisão medida e registrado como informativo, porque o backend interno não o executa.

Procedimento:

```bash
git worktree add ../measure <revisão>
cd ../measure
uv sync --frozen                    # instalação editável de libs/* a partir do uv.lock
# copie a ferramenta, a métrica e o snapshot do inventário se forem mais novos que <revisão>
uv run python scripts/bench/causal_planning.py --revision <revisão> \
  --inventory docs/architecture/causal-planning-inventory-<versão>.json \
  --out docs/architecture/causal-planning-baseline-<versão>.json
```

Só a parte estática pode ser reproduzida para qualquer revisão, porque ela lê as fontes do Git e não executa nada:

```bash
uv run python scripts/bench/causal_planning.py --static-only --revision 61229c78 \
  --inventory docs/architecture/causal-planning-inventory-0.3.34.json
```

Isso reproduz exatamente os números estáticos do baseline 0.3.34.

## Onde a composição é decidida hoje

O domínio (2.4) tem três ações genéricas: `start-job`, `execute-obligation` e `complete-job`. Um método é um objeto, e o efeito nominal de uma ação é "a obrigação está satisfeita". Todo o resto é decidido em Python antes de o problema chegar a um planejador:

- **Detectores e modelos** criam as obrigações. São as metas intermediárias, por exemplo `verbalize-formula` para cada fórmula ou `recognize-formulas` para o documento.
- **Regras de reconciliação e de cobertura** declaram as dependências entre elas.
- **Uma lista de métodos por kind** fixa as alternativas, cada uma com um custo (`method-costs`).
- O compilador mantém o fecho das metas selecionadas por essas arestas declaradas (`problem-closure`) e o projeta. O planejador padrão (`InternalReferencePlanner`) o ordena topologicamente e escolhe localmente o método executável mais barato. O Fast Downward resolve o mesmo problema, mas recebe a decomposição já feita.

## As responsabilidades, classificadas

O inventário vivo tem 28 responsabilidades curadas, não uma contagem exaustiva de regras. Um símbolo do código pode ter mais de um papel. Os `roles` opcionais de uma regra nomeiam as partes de um símbolo misto ou com vários papéis; só a parte causal deve migrar, não todo o código do símbolo.

| Classificação | Responsabilidades | O que é | Destino na #934 |
|---|---|---|---|
| **causal** | `base-needs`, `type-reclassification`, `document-causality` | O Python decide quais metas intermediárias existem, sua ordem e suas alternativas | Vira estrutura do domínio: ações tipadas, pré-condições e efeitos (ADR-0037) |
| **mista** | `text-needs`, `layout-needs`, `fusion-needs`, `formula-recognition`, `formula-methods`, `canonical-math`, `problem-closure`, `degraded-release` | Percepção, política, verificação ou um algoritmo local misturados a escolhas causais | Separada pelos `roles`: percepção, política e avaliação ficam no Python; a parte causal migra |
| **projeção** | `need-materialization`, `availability`, `problem-projection`, `planning-seam`, `retired-kinds` | Monta fatos, identidades e o problema a partir do estado observado | Fica no Python; projeta fatos novos em vez de cadeias prontas |
| **política** | `bootstrap`, `document-coverage`, `delivery-policy`, `replan-policy`, `method-costs` | Admissão, criticidade, preferências, orçamentos, metas | Fica no Python como política, dita como metas, restrições e custos de ações |
| **verificação** | `nominal-validation`, `derived-invalidation`, `observed-execution`, `checkpoint-identity` | Verificações independentes de planos, resultados e estados retomados | Fica; também valida a semântica do novo perfil |
| **operacional** | `local-runtime-debt` | Execução local; a composição no SDK (`formula-sdk`) foi removida na #639 | #804, não a #934 |
| **busca legada** | `reference-search` | A busca especializada do planejador interno | Referência só para o domínio 2.4; o novo perfil não roda nela |

Revisões depois da primeira revisão do PR #1008:

- `problem-closure` foi separada de `problem-projection`. `_dependency_closure` decide quais submetas são relevantes pelas arestas declaradas, o que é causal, e recusa ciclos e dependências desconhecidas, o que é verificação. `_resolve_roots` fica em `problem-projection`: ela lê a seleção de metas do job e não decide ordem.
- `degraded-release` foi separada de `document-causality`. `_release_exhausted` aplica uma decisão de política (um passo não crítico pode ser degradado) reescrevendo arestas, o que é causal.
- `method-costs` (`DEFAULT_METHOD_COSTS`) foi acrescentada como política: uma preferência entre alternativas que vira custo de ações no novo perfil.
- `need-materialization` e `formula-methods` ganharam `roles`, separando as partes de projeção, política, causal, verificação e operacional.

## Regras duplicadas entre Python e PDDL

- **Dependências:** `document-causality` declara em Python as arestas entre passos do documento, e o compilador as projeta como fatos PDDL. A ordem é dita uma vez em Python e repetida no PDDL, nunca inferida pelo planejador.
- **Alternativas:** `base-needs`, `method-costs` e `formula-methods` dão a cada kind sua lista de métodos e custos. No domínio, as alternativas são apenas fatos `admissible` sobre essas listas.
- **Prontidão:** `reference-search` e `nominal-validation` derivam de novo, cada uma, qual obrigação está pronta, a partir dos mesmos fatos de dependência.

Essas duplicações são a medida do trabalho: no novo perfil, cada uma deve ser dita uma única vez, como estrutura do domínio.

## Escopo já entregue por outras issues

| Issue | Entregue | O que a #934 reaproveita |
|---|---|---|
| #640 | Passos de enriquecimento levados para o plano (M1–M4b); ciclo fechado com replanejamentos de falha e descoberta e orçamentos; retomada a partir de checkpoints; metas do job separadas da seleção do plano (#883); predecessores declarados dos passos (#865) | O executor, os checkpoints, os orçamentos de replanejamento e o harness diferencial. A composição de fragmentos (#640 PR 2) é uma dependência e não é reimplementada |
| #804 | Restam 16 métodos transitórios. `norm-fix` foi migrado; `latex-normalizer` (#977), `rep-guard` (#988) e `pandoc-code` (#997) foram aposentados depois da auditoria anterior à migração | O mecanismo de aposentadoria (`manifest/retired.py`, `pipeline/retired_checkpoints.py`) e a política de auditoria em `toolbox-runtime-placement` |
| #735 | A Toolbox como executor operacional único; separação do SDK operacional; transporte MCP | Vínculos de capacidade por id e versão exata |
| #871 | As conversões de fórmula carregam proveniência e são invalidadas seletivamente (ADR-0036) | Um fato do piloto sobre uma conversão precisa carregar a mesma proveniência |

## Baseline (Core 0.3.43, `ee453806`)

Peso estático das responsabilidades curadas. As linhas não vazias dos trechos de função e dos módulos inteiros são **limites superiores** de manutenção, não LOC causal a remover: o trecho de um símbolo misto não é todo causal, e um módulo contém muito mais que os símbolos curados.

Os dois inventários diferem, então a comparação separa a coorte comum do que foi acrescentado:

| | 0.3.34 | 0.3.43 |
|---|---|---|
| Coorte comum: as 24 responsabilidades da 0.3.34 (incluindo as partes separadas como `problem-closure` e `degraded-release`), linhas não vazias dos trechos de função | 1.804 | 1.865 |
| Acrescentada na 0.3.43: `retired-kinds` (#977) | — | 55 |
| Acrescentada na 0.3.43: `method-costs`, uma declaração (43 linhas não vazias, fora dos trechos de função) | — | — |
| Todos os trechos de função curados, sem duplicatas | 1.804 | 1.920 |
| Linhas dos módulos do core (não vazias, módulos que as contêm) | 7.348 | 7.906 |
| Funções do core nesses módulos | 296 | 316 |
| Métodos locais transitórios | 19 | 16 |

A maior mudança na coorte é `derived-invalidation`, de 29 para 85 linhas, que é a invalidação seletiva da #871.

Por família na 0.3.43 (linhas não vazias dos trechos de função; um trecho compartilhado por duas responsabilidades conta nas duas):

| Família | Responsabilidades | Linhas |
|---|---|---|
| formulas | 4 | 516 |
| document | 6 | 369 |
| planning | 5 | 258 |
| recovery | 2 | 180 |
| execution | 1 | 132 |
| fusion | 1 | 84 |
| capabilities | 3 | 82 |
| text | 1 | 76 |
| layout | 1 | 63 |
| lifecycle | 1 | 55 |
| delivery | 1 | 49 |
| bootstrap | 1 | 48 |
| output | 1 | 8 |

Pipeline inteiro por caso diferencial, só no **backend interno**. É um simulador offline de contratos: sem rede, sem a latência real dos provedores, com o gate de catálogo desligado e uma Toolbox falsa que não falha, então chamadas equivalem a tentativas.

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

As chamadas são contadas como a Toolbox as recebe, por fase. Elas não correspondem uma a uma às ações. As "chamadas fora do executor" são o bootstrap (extração e inspeção de mídia), que é legítimo, e a construção canônica. Uma chamada fora do executor não é, por si só, uma violação. Em `formulas`, porém, a construção canônica faz 3 chamadas a `math.verbalize` que o plano não contém (`canonical-math`, ADR-0036). Um perfil causal que diz planejar todo passo semântico precisa dar conta delas.

As medianas de tempo de relógio estão no JSON. Elas variam entre execuções do simulador e não são comparadas aqui. Elas medem o backend interno e não são a referência do critério de desempenho da ADR-0037, que compara iguais com iguais no Fast Downward (#1009).

### Entre a 0.3.34 e a 0.3.43

Oito dos nove casos mantêm a mesma saída canônica; suas chamadas diferem só em `document.text.normalize`, depois que o `norm-fix` foi para a Toolbox (#804). Em `dual-provider`, a saída canônica muda e `math.convert` cai de 5 para 4 chamadas. É a mudança que a #871 pretendia e registrou nas referências diferenciais (`intended.json`, "core 0.3.40 (#871)"): a conversão da fórmula da página roteada agora é preservada em vez de refeita. A descrição do caso agora diz o mesmo, com a #1005 resolvida; os dois baselines não são equivalentes na saída, e a diferença está explicada, não escondida.

## Limites

- O inventário é curado, não exaustivo, e seus números de LOC são limites superiores.
- Só o backend interno padrão é medido. O Fast Downward é validado à parte pelo CI fixado (#790); sua instrumentação e uma referência comparável são a #1009.
- O harness é offline (a #1010 planeja o cenário de catálogo, disponibilidade e falhas e o comparador semântico).
- Cada caso roda num processo novo, e seu número de memória inclui os imports.
