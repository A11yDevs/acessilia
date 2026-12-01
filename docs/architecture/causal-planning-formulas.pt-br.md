# Piloto do planejamento causal: fórmulas (#934, PR 2)

Inglês: [versão em inglês](causal-planning-formulas.md).

A primeira família planejada no perfil causal da [ADR-0037](../adr/0037-causal-planning-profile.pt-br.md). O domínio é composto de fragmentos curados ([ADR-0038](../adr/0038-domain-fragment-contract.pt-br.md)), e o problema é projetado das fórmulas observadas. **Ainda não está ligado ao runtime** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): o domínio 2.4 continua padrão, e só o Fast Downward planeja este problema.

## O que muda em relação ao domínio 2.4

No domínio 2.4, `verbalize-formula` é uma obrigação por fórmula com dois métodos alternativos, `mathml` e `latex-verbalizer`. O plano produz um deles, e a construção canônica regenera o resto fora do plano (`canonical-math` no [inventário](causal-planning-inventory.pt-br.md)).

No piloto não há obrigação. A meta é a entrega de cada fórmula, e o planejador compõe os passos:

| Ação | Fragmento | Precisa de | Produz | Custo |
|---|---|---|---|---|
| `recognize-formula` | `math.recognize@1` | `has-region` | `has-latex`; remove `has-region`, `has-mathml`, `has-speech` | 15 (`formula-recognizer`) |
| `convert-formula-to-mathml` | `math.convert@1` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@1` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
| `deliver-formula` | core, simbólica | `has-mathml`, `has-speech` | `formula-delivered` | 0 |
| `deliver-formula-degraded` | core, simbólica | `has-latex`, `degradation-allowed` | `formula-delivered` | 1000 |

- Conversão e verbalização são rotas independentes a partir do LaTeX, como nos contratos reais: `math.verbalize` lê LaTeX, não MathML.
- O reconhecimento espelha seu handler: o novo LaTeX remove o MathML e a fala do conteúdo antigo (`invalidate_derived_results`), e um reconhecimento é registrado uma única vez. Um plano nunca reaproveita um resultado que o reconhecimento substitui.
- Os custos são os custos legados dos métodos (`DEFAULT_METHOD_COSTS`), então os dois perfis continuam comparáveis.
- Com os custos do piloto, a rota degradada nunca vence uma rota acessível viável. Isso é uma preferência, não a autorização, que é política (`degradation-allowed`).

Os fragmentos são package data em `libs/core/src/acessilia_core/planning/domains/fragments/`. Eles ficam curados no core até a Toolbox servi-los ([acessilia-toolbox#221](https://github.com/A11yDevs/acessilia-toolbox/issues/221)).

## Fatos e sua evidência

`planning.causal_formulas.compile_formula_problem(manifest, offered=..., allow_degraded_delivery=...)` é uma projeção pura: nenhuma chamada à Toolbox, nenhuma leitura de arquivo, nenhuma mudança no manifesto.

| Predicado | Evidência |
|---|---|
| `has-latex` | texto não vazio com marcação LaTeX, ou com `metadata.latex_markup` (`manifest.builder.formula_has_latex`) |
| `has-region` | sem LaTeX, sem reconhecimento registrado, e o manifesto mostra que um recorte é possível (`enrichment.common.formula_crop_evidence`): um recorte salvo, ou uma página de recorte e uma caixa de proveniência utilizável numa fonte renderizável. Uma falha registrada (`formula_recognition_failure`) o mantém, como o passo tenta de novo |
| `has-mathml`, `has-speech` | um resultado de texto não vazio que continua válido sob as variáveis do documento (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | política: quem chama permite a entrega degradada (`allow_degraded_delivery`, como a `delivery-policy` legada) e o snapshot não pode oferecer a rota plena. Não depende do LaTeX inicial: o reconhecimento pode produzi-lo no mesmo plano, e a ação degradada continua exigindo `has-latex` |

Um resultado é válido quando este core o produziu e as variáveis que ele usou marcam o mesmo LaTeX que as variáveis atuais do documento. Um resultado de origem desconhecida (o extrator, um checkpoint legado) ou corrigido fora do core é mantido, como a ADR-0036 o mantém. A presença de uma chave, sozinha, não é evidência.

Uma fórmula classificada como `unresolved` fica de fora, como o passo de reconhecimento a deixa de fora: a classificação continua sendo percepção, no Python.

## Snapshot do catálogo e identidade

`offered` é obrigatório. Ele contém as referências `capacidade@versão` do snapshot. Um fragmento que o snapshot não oferece, ou oferece em outra versão, fica de fora, então suas ações não existem para o planejador. A rota plena (os fragmentos cujas ações produzem MathML ou fala) é derivada dos fragmentos. O resultado traz:

- o domínio composto, com as referências de fragmento e os vínculos das ações;
- o digest do texto do problema e o digest das referências do snapshot (nenhum dos dois é hash do manifesto ou do catálogo inteiro);
- o mapa de objetos PDDL para ids de elementos.

## Resultados planejados

O job fixado do Fast Downward resolve problemas compilados de manifestos:

- uma fórmula sem LaTeX é reconhecida, convertida e verbalizada, e depois entregue;
- uma fórmula com LaTeX não é reconhecida;
- uma fórmula com todos os resultados válidos só é entregue;
- um resultado válido é reaproveitado, e só o desatualizado é refeito;
- sem `math.verbalize@1` no snapshot, a fórmula é entregue degradada;
- um resultado que o reconhecimento substitui é refeito, não reaproveitado;
- sem a rota plena, uma fórmula sem LaTeX é reconhecida e depois entregue degradada; com uma política restritiva, ela não tem plano;
- uma fórmula sem LaTeX e sem recorte possível não tem plano;
- um documento sem fórmulas tem um plano vazio.

## Ainda não

- A ligação ao planejador, ao executor e aos checkpoints, e o catálogo fail-closed no caminho de produção (#1012, #934 PR 3). Seus gates, registrados na #1012:
  - o contexto de variáveis: a projeção lê as variáveis do manifesto, e a construção canônica, as do payload entregue;
  - a revisão de conteúdo: a validade de um resultado depende da invalidação #840 do executor, não de uma revisão guardada na sua proveniência;
  - as fórmulas `unresolved`, deixadas de fora aqui, precisam ficar pendentes para revisão humana;
  - a capacidade de renderização de que um recorte precisa (`pdf.render`), a identidade do catálogo inteiro e os efeitos observados de cada ação;
  - as alternativas legadas (fallback visual, revisão humana) como fragmentos ou como exceções listadas.
- Tentativas esgotadas como evidência para degradar (ciclo fechado, #934 PR 3).
- A validação diferencial contra o perfil 2.4 e o caso `math-reference` (#934 PR 4, #1010).
