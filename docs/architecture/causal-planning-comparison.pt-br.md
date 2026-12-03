# Comparação dos perfis 2.4 e causal (#934 PR 4a, #1010)

Você também pode ler esta documentação em **inglês**: [English version](causal-planning-comparison.md)

A ADR-0037 ("Pilot and acceptance") só deixa o perfil causal substituir o padrão 2.4 numa família quando, em casos e políticas equivalentes:
- os documentos entregues são semanticamente equivalentes, sob um comparador e uma lista de campos voláteis fixados antes de comparar;
- as chamadas de capacidade, contadas por família, capacidade, tentativa e resultado aceito, não crescem;
- as chamadas da família fora do plano caem a zero, ou são exceções listadas.

Esta página é esse método. Ele está em `tests/differential/profiles.py`, e a CLI é `scripts/bench/profile_comparison.py`. O método **mede**; a decisão de ligar o perfil sai dos relatórios dele, na #934 PR 4c.

## O que ele reaproveita, sem mudar

O harness diferencial gravado (`tests/differential/runner.py`, `fake_toolbox.py`, `jsonio.py`) é reaproveitado, nunca editado: o digest dele faz parte de cada referência, então editá-lo obrigaria a gravar todas de novo. A comparação roda um caso como `runner.run_case` faz, com dois acréscimos:
- o orquestrador é montado para o perfil sob teste, com `planning_profile` e `fast_downward`;
- o fake é estendido por composição (`CatalogueToolbox`) para publicar um catálogo.

## Cenários

Os dois perfis rodam cada caso no mesmo cenário.

| Cenário | Gate de disponibilidade | Catálogo | Falhas |
|---|---|---|---|
| `offline` (controle) | `off` | nenhum | as do próprio caso |
| `catalogue` | `enforce` | o snapshot versionado da homologação (`libs/core/tests/fixtures/toolbox-contract.json`) | as do próprio caso |
| `unavailable` | `enforce` | o snapshot sem `math.convert` | as do próprio caso |
| `failing` | `enforce` | o snapshot completo | `math.verbalize` responde 503 |

`offline` é o controle que o baseline anterior usava. Sem catálogo, o estágio causal recua para a entrega do 2.4 (#1063). O documento é então o do 2.4 mais o aviso de recuo, e as chamadas são as mesmas.

## Campos voláteis e o que eles nunca podem alcançar

`tests/differential/profile_volatile.json` lista os campos que podem diferir sem mudar o que o leitor recebe. Cada entrada é um padrão de JSON pointer com uma justificativa. A lista é fixada antes de qualquer comparação; uma mudança é registrada num commit próprio, nunca feita depois de ver um resultado. Hoje ela tem uma entrada: `/metadata/pddl_causal_formulas`, o registro do próprio estágio causal sobre como entregou.

Uma entrada é **recusada** quando pode alcançar um campo que o leitor recebe (`PROTECTED`):
- as seções e seus blocos: texto, LaTeX, MathML, fala, alt text, estrutura e ordem;
- os avisos técnicos, as flags de acessibilidade, o título, o idioma, a auditoria, o schema e a verbosidade;
- nos metadados: as obrigações não satisfeitas e o resumo delas, as falhas visuais, `accessibility_verified`, o número de páginas e as páginas.

A verificação é conservadora: um padrão é recusado quando seu prefixo literal, antes de qualquer curinga, e um ponteiro protegido são prefixos um do outro. Por isso `/*` e `/meta*` também são recusados. Assim, a normalização nunca esconde uma diferença de acessibilidade.

## O comparador

`compare_profiles(reference, candidate, volatile)` reaproveita o comparador diferencial (`compare.differences`: blocos alinhados por id, JSON pointers). Ele devolve:
- `equivalent`: nenhuma diferença fora dos campos voláteis;
- `differences`: as que contam;
- `volatile`: as ignoradas, cada uma com sua justificativa.

A comparação é estrutural: os mesmos blocos, texto, LaTeX, MathML, fala, alt text, estrutura e avisos. Ela não afirma equivalência matemática.

## Contagem de chamadas

Cada chamada ao fake é marcada com:
- **A fase em que foi feita:** enriquecimento, executor, estágio causal ou build canônico.
- **Se foi aceita:** uma resposta 200.
- **A família:** `math.*` é `formulas`. `pdf.render` e `vlm` servem várias famílias, então contam como fórmulas dentro do estágio causal e como `shared` fora dele, onde a chamada sozinha não diz a família.

O relatório traz, por família, capacidade e fase, as tentativas e as chamadas aceitas, e as chamadas da família **fora do plano**. Essas são as chamadas fora do executor e do estágio causal: na prática, o build canônico. O build canônico do perfil 2.4 verbalizando fórmulas, que a ADR-0037 mediu, aparece ali.

"As chamadas não crescem" é julgado por família, entre os dois perfis no mesmo cenário. Uma família que cresce só passa com uma exceção cujo motivo é um de uma lista fechada:
- `strict-rederivation`: o modo de evidência estrita deriva de novo um resultado sem proveniência;
- `recovery`: uma rota alternativa depois de uma falha;
- `better-result`.

Qualquer outro motivo é recusado.

## Como rodar

```bash
uv run python -m scripts.bench.profile_comparison --fast-downward scripts/planning/fast_downward_docker.sh \
    --case formulas --scenario catalogue --out var/bench/profile-comparison.json
```

O perfil causal precisa do Fast Downward. O CI roda os cenários `catalogue`, `unavailable` e `failing` nos casos `formulas`, `inline-math` e `degraded`, no job `planning backends (Fast Downward)`, com a imagem fixada. Ele guarda os relatórios por caso como artefato (`var/test-results/profile-comparison/`), e uma comparação ausente ou pulada falha o job. As verificações do próprio método rodam offline (`tests/test_profile_comparison.py`): as regras dos campos voláteis, o comparador, a contagem, o cenário de catálogo do perfil 2.4 e o controle `offline`.

## Limites

- **Um simulador:** os números da Toolbox falsa contam chamadas; nunca são latência de produção nem qualidade de um provedor. O desempenho do planejamento é a #1009 (#934 PR 4b).
- **Três casos:** eles exercitam fórmulas, matemática inline e uma execução degradada. O caso `math-reference`, na Toolbox de homologação, e a matriz de estados de fórmula ficam para a #934 PR 4c.
- **Atribuição de família:** `pdf.render` e `vlm` fora do estágio causal ficam como `shared`, sem atribuição a uma família.
