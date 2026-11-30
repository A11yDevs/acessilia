# Piloto do planejamento causal: fórmulas (#934, PR 2)

Inglês: [versão em inglês](causal-planning-formulas.md).

A primeira família planejada no perfil causal da [ADR-0037](../adr/0037-causal-planning-profile.pt-br.md). O domínio é composto de fragmentos curados ([ADR-0038](../adr/0038-domain-fragment-contract.pt-br.md)), e o problema é projetado das fórmulas observadas. **Ainda não está ligado ao runtime** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): o domínio 2.4 continua padrão, e só o Fast Downward planeja este problema.

## O que muda em relação ao domínio 2.4

No domínio 2.4, `verbalize-formula` é uma obrigação por fórmula com dois métodos alternativos, `mathml` e `latex-verbalizer`. O plano produz um deles, e a construção canônica regenera o resto fora do plano (`canonical-math` no [inventário](causal-planning-inventory.pt-br.md)).

No piloto não há obrigação. A meta é a entrega de cada fórmula, e o planejador compõe os passos:

| Ação | Fragmento | Precisa de | Produz | Custo |
|---|---|---|---|---|
| `recognize-formula` | `math.recognize@1` | `has-region` | `has-latex` | 15 (`formula-recognizer`) |
| `convert-formula-to-mathml` | `math.convert@1` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@1` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
| `deliver-formula` | core, simbólica | `has-mathml`, `has-speech` | `formula-delivered` | 0 |
| `deliver-formula-degraded` | core, simbólica | `has-latex`, `degradation-allowed` | `formula-delivered` | 1000 |

- Conversão e verbalização são rotas independentes a partir do LaTeX, como nos contratos reais: `math.verbalize` lê LaTeX, não MathML.
- Os custos são os custos legados dos métodos (`DEFAULT_METHOD_COSTS`), então os dois perfis continuam comparáveis.
- A rota degradada é cara para nunca vencer uma rota acessível viável.

Os fragmentos são package data em `libs/core/src/acessilia_core/planning/domains/fragments/`. Eles ficam curados no core até a Toolbox servi-los ([acessilia-toolbox#221](https://github.com/A11yDevs/acessilia-toolbox/issues/221)).

## Fatos e sua evidência

`planning.causal_formulas.compile_formula_problem(manifest, offered=...)` é uma projeção pura: nenhuma chamada à Toolbox, nenhuma mudança no manifesto.

| Predicado | Evidência |
|---|---|
| `has-latex` | marcação LaTeX no texto, ou `metadata.latex_markup` |
| `has-region` | uma página numa fonte que pode ser renderizada, e nenhum reconhecimento registrado ainda |
| `has-mathml`, `has-speech` | um resultado não vazio que continua válido sob as variáveis do documento (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | política: o snapshot não pode oferecer `math.convert@1` e `math.verbalize@1`, e a fórmula mantém seu LaTeX |

Um resultado é válido quando este core o produziu e as variáveis que ele usou marcam o mesmo LaTeX que as variáveis atuais do documento. Um resultado de origem desconhecida (o extrator, um checkpoint legado) ou corrigido fora do core é mantido, como a ADR-0036 o mantém. A presença de uma chave, sozinha, não é evidência.

Uma fórmula classificada como `unresolved` fica de fora, como o passo de reconhecimento a deixa de fora: a classificação continua sendo percepção, no Python.

## Snapshot do catálogo e identidade

`offered` é obrigatório. Ele contém as referências `capacidade@versão` do snapshot. Um fragmento que o snapshot não oferece fica de fora, então suas ações não existem para o planejador. O resultado traz:

- o domínio composto, com as referências de fragmento e os vínculos das ações;
- o texto do problema e seu digest;
- o digest do snapshot;
- o mapa de objetos PDDL para ids de elementos.

## Resultados planejados

O job fixado do Fast Downward resolve problemas compilados de manifestos:

- uma fórmula sem LaTeX é reconhecida, convertida e verbalizada, e depois entregue;
- uma fórmula com LaTeX não é reconhecida;
- uma fórmula com todos os resultados válidos só é entregue;
- um resultado válido é reaproveitado, e só o desatualizado é refeito;
- sem `math.verbalize@1` no snapshot, a fórmula é entregue degradada;
- uma fórmula sem LaTeX e sem região não tem plano.

## Ainda não

- A ligação ao planejador, ao executor e aos checkpoints, e o catálogo fail-closed no caminho de produção (#1012, #934 PR 3).
- Tentativas esgotadas como evidência para degradar (ciclo fechado, #934 PR 3).
- A validação diferencial contra o perfil 2.4 e o caso `math-reference` (#934 PR 4, #1010).
