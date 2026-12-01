# Piloto do planejamento causal: fórmulas (#934, PRs 2 e 3a)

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
- o digest do texto do problema e o digest de todas as referências de capacidade que o snapshot ofereceu, compostas ou não (não é hash do catálogo inteiro: providers e a decisão de disponibilidade são um gate da #1012);
- o id, a revisão e o digest do manifesto: a projeção não é injetiva, então dois manifestos podem gerar o mesmo texto de problema;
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

## Planejamento (#934 PR 3a)

`planning.causal_engine.CausalPlanningEngine` planeja este problema com o Fast Downward, o único backend do perfil. Os perfis e seus backends são nomeados uma só vez, em `planning.profiles` (`obligations@2.4`, `causal@1`). O planejador interno, ou `both`, é recusado na construção do engine (`UnsupportedPlanningProfile`), sem fallback.

- **A execução.** `planning.fast_downward.run_fast_downward` é a chamada única que os dois perfis compartilham. Ela passa os limites globais de tempo e memória do driver e lê o último arquivo de plano e as estatísticas da busca. No timeout, encerra todo o grupo de processos do planejador e guarda as estatísticas parciais. A busca padrão é `astar(blind())`, a do backend 2.4, para que a comparação controlada da ADR-0037 use a mesma busca; é uma baseline controlada, não uma escolha de desempenho. Os limites (60 s, 2 GB) são provisórios; a #1009 fixa a configuração definitiva. O backend 2.4 mantém o comportamento: só aceita saída 0 com plano, e um timeout ou uma falha ao iniciar levanta a exceção original.
- **Resultados**, segundo os códigos de saída documentados do Fast Downward:
  - `solved`: saída 0 com plano;
  - `solved-at-limit`: saídas 1–3 com plano, que só portfolios devolvem. O plano é validado, mas não é declarado ótimo;
  - `unsolvable`: o problema foi provado insolúvel. São as saídas 10 e 11, ou a saída 12 quando uma busca sabidamente completa (`COMPLETE_SEARCHES`, sem alias) relatou o espaço de estados esgotado;
  - `search-incomplete`: as saídas 12 e 13 nos demais casos. A busca terminou sem plano, e isso não é prova;
  - `resource-limit`: saídas 20–24, ou o timeout do processo;
  - `invalid-plan`: uma saída que não é plano válido do problema;
  - `error`: qualquer outro caso, inclusive as saídas 30–37 (por exemplo, limite de memória no macOS) e um planejador que não inicia.

  Um plano só é devolvido com `solved` ou `solved-at-limit`, depois do validador. Um erro de uso ou de configuração levanta exceção: um backend não suportado, um planejador ausente ou um snapshot inválido. O resultado cronometra separadamente a compilação, a busca e a validação.
- **O contrato.** `planning.causal_plan.CausalPlan` (`schemas/causal_plan.schema.json`, `urn:a11y-devs:schema:causal-plan:1.0.0`). Cada passo nomeia a ação, os ids dos elementos que ela transforma, seu vínculo e seu custo. O vínculo é sempre explícito: `capacidade@versão`, ou `null` para uma ação simbólica, tirado de `ComposedDomain.bindings`. O plano traz a identidade do seu contexto:
  - o perfil;
  - o id, a revisão e o digest do manifesto, como o `CausalProblem` os registra ao ser compilado;
  - o domínio composto e cada referência de fragmento;
  - o digest do snapshot, que cobre todas as referências de capacidade oferecidas, não só as compostas;
  - o nome e o digest do problema;
  - a configuração do planejador.

  `plan_sha256` é o digest do plano concreto, tudo menos o momento em que foi escrito, e `plan_id` é sua forma curta. Duas ordens válidas das mesmas ações são dois planos. O `NominalPlan` continua sendo o contrato do 2.4.
- **O validador independente.** `validate_causal_plan` é a fronteira de confiança de que o executor vai depender. Seja qual for a origem do objeto do plano, ele confere de novo o contrato: o schema, o perfil, os índices, o total e o digest do plano. Depois confere que a identidade é a do problema, e que os textos do domínio e do problema batem com seus digests. Em seguida, lê os dois textos (`planning.causal_pddl`) e reproduz o plano: vínculo, tipos dos argumentos, pré-condições, efeitos (remoções, depois adições) e custo de cada passo, e por fim a meta e o total.
- **O que o leitor aceita.** Ele aceita o subconjunto de `planning/domain-fragment@1` que uma composição validada emite, e a forma de problema que o compilador emite, e confere de novo suas invariantes: requisitos, uma hierarquia de tipos sem ciclos, assinaturas tipadas, seções únicas e uma meta de átomos positivos ground. Rejeita qualquer outra construção, e texto malformado, com `CausalPddlError`. Não é um validador PDDL genérico.

## Ainda não

- O ciclo fechado (#934 PR 3b): executar as ações do plano pelos seus vínculos, confirmar cada efeito por uma nova projeção do manifesto observado, o replanejamento limitado e os resultados da execução.
- A identidade de checkpoint, a migração e o rollback de perfil, e a ligação opt-in ao runtime com o catálogo fail-closed no caminho de produção (#934 PR 3c, #1012). Seus gates, registrados na #1012:
  - o contexto de variáveis: a projeção lê as variáveis do manifesto, e a construção canônica, as do payload entregue;
  - a revisão de conteúdo: a validade de um resultado depende da invalidação #840 do executor, não de uma revisão guardada na sua proveniência;
  - as fórmulas `unresolved`, deixadas de fora aqui, precisam ficar pendentes para revisão humana;
  - a capacidade de renderização de que um recorte precisa (`pdf.render`), a identidade do catálogo inteiro e os efeitos observados de cada ação;
  - as alternativas legadas (fallback visual, revisão humana) como fragmentos ou como exceções listadas.
- Tentativas esgotadas como evidência para degradar (ciclo fechado, #934 PR 3b).
- A validação diferencial contra o perfil 2.4 e o caso `math-reference` (#934 PR 4, #1010).
