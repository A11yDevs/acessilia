# Comparação dos perfis 2.4 e causal (#934 PR 4a, #1010)

Você também pode ler esta documentação em **inglês**: [English version](causal-planning-comparison.md)

A ADR-0037 ("Pilot and acceptance") só deixa o perfil causal substituir o padrão 2.4 numa família quando, em casos e políticas equivalentes, duas condições valem:
- os documentos entregues são semanticamente equivalentes, sob um comparador e uma lista de campos voláteis fixados antes de comparar;
- as chamadas de capacidade, contadas por família, capacidade, tentativa e resultado, não crescem; as chamadas da família fora do plano caem a zero ou são exceções listadas.

Esta página é o método. Ele está em `tests/differential/profiles.py`, e a CLI fica em `scripts/bench/profile_comparison.py`. Ele **mede** e nunca liga um perfil. A decisão de trocar sai dos relatórios dele, na #934 PR 4c.

## O que ele reaproveita, sem mudar

O harness diferencial gravado (`tests/differential/runner.py`, `fake_toolbox.py`, `jsonio.py`) é reaproveitado e nunca editado: o digest dele faz parte de cada referência. Um caso roda como `runner.run_case` o roda, com duas mudanças:
- o orquestrador é montado por patch para o perfil sob teste, com `planning_profile` e `fast_downward`;
- o fake é **estendido por subclasse**, não editado (`CatalogueToolbox`), para publicar um catálogo e registrar cada chamada.

## Cenários

Os dois perfis rodam cada caso no mesmo cenário.

| Cenário | Gate de disponibilidade | Catálogo | Falhas |
|---|---|---|---|
| `offline` (controle) | `off` | nenhum | as do próprio caso |
| `catalogue` | `enforce` | o snapshot versionado da homologação (`libs/core/tests/fixtures/toolbox-contract.json`) | as do próprio caso |
| `unavailable` | `enforce` | o snapshot sem `math.convert` | as do próprio caso |
| `failing` | `enforce` | o snapshot completo | `math.verbalize` responde 503 |

## Experimento válido

Um relatório diz se o perfil causal **de fato rodou** (`experiment`):

| `causal_result` | Válido | Significado |
|---|---|---|
| `completed` | sim | O estágio planejou e o ciclo dele completou. |
| `incomplete` | sim | O ciclo terminou sem completar (um limite, nenhum plano). É o resultado do próprio perfil causal num cenário adverso: o estágio recua por desenho. |
| `fallback` | não | O estágio não pôde rodar: não havia catálogo, como no `offline`. |
| `error` | não | Um erro de infraestrutura, um defeito de handler ou um checkpoint não confiável. |
| `skipped` | não | Um dry run. |
| `missing` | não | Não há registro do estágio causal. |

O documento de um experimento inválido é o documento do perfil 2.4 e não diz nada sobre o causal, então nunca conta para a aceitação. O controle `offline` é inválido por desenho. `eligible` só é verdadeiro para `completed`: uma execução `incomplete` é um resultado **negativo** válido e nunca, sozinha, um motivo para trocar uma família.

## Campos voláteis

`tests/differential/profile_volatile.json` lista os campos que podem diferir sem mudar o que o leitor recebe. A lista é fixada antes de qualquer comparação; qualquer mudança vai num commit próprio, nunca depois de ver um resultado. Cada entrada é um `Volatile` e é verificada **sempre que é construída**, não só quando o arquivo é lido, então nenhum chamador consegue contornar a verificação. Uma entrada precisa:
- nomear **um ponteiro de metadado técnico** (`/metadata/...`, sem curingas) da lista fechada de ponteiros revisados (`REVIEWED_VOLATILE`). Qualquer outro metadado, como o status de execução, `validation_only`, o registro de disponibilidade ou o veredito da comparação de planejadores, é comparado. Um ponteiro novo entra nessa lista numa mudança própria e revisada, antes de ser usado;
- ter uma justificativa;
- não alcançar um campo que o leitor recebe (`PROTECTED`).

`PROTECTED` cobre as seções e seus blocos (texto, LaTeX, MathML, fala, alt text, estrutura, ordem), os avisos técnicos, as flags de acessibilidade, o título, o idioma, a auditoria, o schema e a verbosidade, e estes campos dos metadados: as obrigações não satisfeitas e o resumo delas, as falhas visuais, `accessibility_verified`, o número de páginas e as páginas. Hoje a lista tem uma entrada: `/metadata/pddl_causal_formulas`, o registro do próprio estágio causal.

O harness já descarta alguns ponteiros próprios antes de qualquer comparação (`runner.VOLATILE_POINTERS`: o caminho da fonte, os ids de plano, execução e manifesto, e o custo esperado). Cada relatório os registra como `inherited_volatile`, com a justificativa.

## O comparador

`compare_profiles` reaproveita `compare.differences`, que alinha os blocos por id e reporta JSON pointers. Ele devolve três campos:
- `equivalent`;
- `differences`, as diferenças que contam;
- `volatile`, as diferenças ignoradas, cada uma com sua justificativa.

A comparação é estrutural. Ela não afirma equivalência matemática.

## Contagem de chamadas

Cada chamada é registrada **uma vez**, sob o lock do fake, com a fase em que o pipeline estava quando ela chegou e a resposta do transporte. As fases são enriquecimento, executor, estágio causal e build canônico. As chamadas registradas são conferidas com a contagem do próprio fake, então uma chamada perdida ou duplicada falha a execução em vez de distorcê-la. O harness roda um caso e um estágio de cada vez, então as chamadas concorrentes de um estágio compartilham a fase dele.

- **Família:** `math.recognize`, `math.convert`, `math.verbalize`, e tudo o que o estágio causal chama, contam como `formulas`. É uma lista explícita: uma capacidade nova é classificada quando é acrescentada, nunca pelo nome. `pdf.render` e `vlm` fora do estágio causal ficam como `unattributed`: a chamada sozinha não diz a qual família serve, e isso nunca é adivinhado. O relatório também traz os totais por capacidade e o total geral, para que um custo deslocado de uma família para outra fique visível.
- **`transport_ok`:** o fake respondeu 200. **Não** é se o core aceitou o resultado, o que o simulador não consegue observar. Nunca é usado sozinho para aceitação.
- **Fora do plano:** uma chamada em qualquer fase que não seja o executor nem o estágio causal, inclusive o enriquecimento.

## Os critérios de chamadas

O relatório dá cada critério em separado:
- `grew`: o crescimento bruto, seja o que for que o explique;
- `do_not_grow`: se todo crescimento está explicado;
- `outside_plan_zero_or_listed`.

O crescimento é julgado **por família e capacidade**, como a ADR-0037 conta por família. Os totais por capacidade e o total geral são diagnósticos. Uma chamada deslocada entre famílias com o total da capacidade inalterado, como o `pdf.render` contado como fórmula dentro do estágio causal e como não atribuído fora dele, é marcada como `reallocated`; é crescimento de uma família, nunca escondido pelo total.

Uma **exceção de crescimento** nomeia a família, a capacidade, o caso e o cenário, um motivo de uma lista fechada, o maior delta que ela permite (um inteiro positivo, nunca um booleano), uma justificativa e a evidência (texto não vazio). Ela explica só aquele delta, para aquela família e capacidade, naquele caso e cenário. Uma entrada incompleta, com tipo errado ou desconhecida é recusada. Os motivos são:
- `strict-rederivation`: o modo estrito deriva de novo um resultado sem proveniência;
- `recovery`: uma rota alternativa depois de uma falha;
- `better-result`.

Uma **exceção fora do plano** segue a ADR-0037. Ela traz família, capacidade, **a fase que cobre** (uma fora do plano), um escopo (a descrição dela), justificativa, dono e critério de saída. Ela lista só aquela fase: uma exceção para o build canônico não cobre a mesma capacidade no enriquecimento. Os critérios são reportados aqui; se passam é julgado na 4c.

## Identidade de um relatório

Cada relatório registra:
- o commit e a versão do core;
- a identidade do harness (`runner.identity()`) e o digest do caso;
- o cenário e a definição dele;
- os digests da lista de voláteis e do catálogo, mais os ponteiros voláteis herdados;
- o backend de cada perfil: `internal` para o 2.4; para o perfil causal, o Fast Downward com seu driver e sua busca `astar(blind())`.

Isso identifica o experimento. Não é o protocolo de latência, que é a #1009 (PR 4b).

## Como rodar

```bash
uv run python -m scripts.bench.profile_comparison --fast-downward scripts/planning/fast_downward_docker.sh \
    --case formulas --scenario catalogue --out var/bench/profile-comparison.json
```

O CI roda `catalogue`, `unavailable` e `failing` em `formulas`, `inline-math` e `degraded`, no job `planning backends (Fast Downward)`, com a imagem fixada, e trata os resultados assim:
- Cada teste exige um experimento válido e grava o relatório antes das asserções, então uma execução que falha ainda deixa a evidência.
- O passo de verificação confere os nove relatórios JSON (caso, cenário, schema, experimento válido, nenhuma chamada sem tratamento), não só os nomes no JUnit.
- O job comum do app desseleciona esses testes (`not fast_downward`); não os coleta para depois pular.
- As verificações do próprio método rodam offline (`tests/test_profile_comparison.py`).

## Limites, e o que a #1010 ainda precisa

- **Simulador:** a Toolbox falsa conta chamadas e respostas do transporte. Ela não dá latência de produção, qualidade de provedor nem aceitação de resultado.
- **Vínculo das chamadas:** uma chamada é ligada a uma fase, não a um passo do plano nem a uma operação.
- **Itens pendentes da #1010:**
  - a #934 PR 4b (#1009) cobre os requisitos PDDL, a validação de fragmentos, o crescimento do grounding e o protocolo de latência;
  - a #934 PR 4c cobre o caso `math-reference` na Toolbox de homologação e a matriz de estados de fórmula.

  A #1010 continua aberta até esses itens serem entregues.
