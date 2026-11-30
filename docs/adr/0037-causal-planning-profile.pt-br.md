# 0037. Um perfil de planejamento causal: o domínio decide a composição

Inglês: [versão em inglês](0037-causal-planning-profile.md).

- **Status:** Proposta
- **Data:** 2026-11-30
- **Componentes:** core, Toolbox
- **Issues:** [#934](https://github.com/A11yDevs/acessilia/issues/934), [#640](https://github.com/A11yDevs/acessilia/issues/640), [#735](https://github.com/A11yDevs/acessilia/issues/735), [#619](https://github.com/A11yDevs/acessilia/issues/619)
- **Emenda:** [ADR-0029](0029-symbolic-core-every-step-planned.pt-br.md) (granularidade das ações, semântica dos fatos, aceite)

## Contexto

A ADR-0029 decidiu que todo passo semântico é planejado. Desde a #640, os passos de enriquecimento são passos do plano, mas o plano não os compõe. O [inventário causal](../architecture/causal-planning-inventory.pt-br.md) mostra que o Python ainda decide quais metas intermediárias existem, como dependem umas das outras e quais métodos podem atendê-las. O domínio (2.4) apenas executa essa decomposição, com três ações genéricas.

A mesma ordem e as mesmas alternativas são ditas em Python e repetidas como fatos PDDL. Acrescentar uma estratégia exige mudar modelos em Python, não o domínio. O Fast Downward recebe um problema cuja estrutura causal já está resolvida, e o planejador interno padrão não consegue rodar outro domínio.

## Decisão

### Um perfil separado e versionado

- A composição causal é um novo **perfil de domínio**, versionado à parte do domínio 2.4. O perfil 2.4 continua sendo o padrão e continua sem mudanças (`test_domain_identity`) até o novo perfil cumprir os critérios de aceite abaixo.
- O perfil faz parte da identidade do plano e dos checkpoints. Um plano ou checkpoint de um perfil nunca é retomado no outro. Um job que muda de perfil replaneja a partir do seu estado observado, com a migração já existente de estados salvos (`pipeline/retired_checkpoints.py`, #977).
- O planejador interno recusa explicitamente o novo perfil; não há alternativa silenciosa. O Fast Downward é o backend de referência do novo perfil, com o CI fixado da #790.

### Granularidade das ações

- Uma ação é uma transformação semântica de uma representação do documento. Ela é vinculada a uma capacidade da Toolbox, por id e versão exata, ou é simbólica (registrar, `human-review`, concluir). Uma capacidade composta é uma ação, e suas operações internas não são ações (ADR-0029).
- As ações são tipadas e parametrizadas pelo elemento que transformam. Suas pré-condições e efeitos nominais são predicados de representação, não "a obrigação está satisfeita". Por exemplo: LaTeX disponível, MathML disponível, fala disponível.
- Métodos deixam de ser objetos escolhidos numa lista. Uma alternativa é outra ação, com suas próprias pré-condições e custo.

### Semântica dos fatos

- O core projeta o estado inicial a partir do manifesto observado. Cada fato precisa estar apoiado em evidência que o core possa verificar de novo:
  - **proveniência** do resultado, como a proveniência das conversões da ADR-0036;
  - **revisão de conteúdo**, sob a invalidação de conteúdo derivado da #840.

  A presença de uma chave de metadados, ou uma obrigação satisfeita, não é um fato por si só.
- As metas dizem o que é entregue, não os passos. Um exemplo de meta é "a fórmula está acessível": fala disponível, ou a entrega degradada que a `delivery-policy` permite. As políticas ficam no Python e se expressam como metas e restrições.
- Percepção (detectores), avaliação e aceite de resultados, admissão, orçamentos e verificação ficam no Python (classificações *política*, *projeção* e *verificação* do inventário). Só as responsabilidades *causais*, e a parte causal das *mistas*, migram para o domínio.

### Propriedade dos fragmentos

- As ações de uma capacidade pertencem a um fragmento versionado com essa capacidade (ADR-0029). A composição de fragmentos é a #640 PR 2.
- O piloto não constrói um segundo mecanismo de composição. Se a #640 PR 2 não estiver disponível, o fragmento do piloto é curado no core, no mesmo schema, declarado como essa dependência, e vai para a Toolbox quando a Toolbox servir fragmentos.

### Piloto e aceite

O piloto é a cadeia de fórmulas (#934 PR 2): reconhecimento, conversão para MathML e verbalização. Ela foi escolhida porque o baseline mostra sua lacuna: a construção canônica faz chamadas a `math.verbalize` que nenhum plano contém (`canonical-math`). O novo perfil substitui o padrão 2.4 para uma família só quando, nos casos diferenciais e no caso `math-reference`:

- todo plano passa num validador independente de pré-condições, efeitos, metas, custos e vínculos;
- os documentos entregues são semanticamente equivalentes aos do perfil 2.4. Os planos não precisam ser textualmente iguais;
- as chamadas de capacidade não aumentam, e as chamadas fora do executor para essa família caem a zero ou são justificadas;
- o tempo de planejamento fica em até o dobro do tempo de compilação e busca do perfil 2.4 por caso. Aqui, tempo de planejamento é a medida do simulador de `scripts/bench/causal_planning.py`;
- uma rota nova, introduzida por um fragmento e um contrato de capacidade, muda o plano sem mudanças na busca nem em código Python de ordenação (#934 PR 4).

### Compatibilidade

- Kinds aposentados e a migração de checkpoints continuam sendo uma projeção do problema (`retired-kinds`), nunca uma reescrita da estrutura do domínio.
- As regras causais em Python só são removidas depois que uma família passa no aceite e tem plano de rollback (#934 PR 5).

## Consequências

- As responsabilidades causais do inventário são a lista de trabalho. Sua remoção é medida contra o baseline (`causal-planning-baseline-0.3.43.json`), em comportamento e manutenção, não só em linhas. Parte da complexidade vai para o domínio, os contratos e o validador.
- O perfil 2.4 e seu planejador interno ficam como perfil legado suportado. Rodar os dois perfis sobre os mesmos casos é a comparação de que a #619 precisa, entre planejar obrigações pré-decompostas e planejar por estados e metas.
- Trabalho seguinte:
  - #934 PR 2: o piloto de fórmulas e seu fragmento;
  - #934 PR 3: planejador e executor no ciclo fechado;
  - #934 PR 4: validação diferencial e extensibilidade;
  - #934 PR 5: expansão para outras famílias e remoção do Python substituído.
- Conformidade: o teste do inventário (`tests/test_causal_planning_baseline.py`) amarra cada responsabilidade a símbolos reais, e a ferramenta de baseline recusa uma árvore de trabalho diferente da revisão medida. Os critérios de aceite acima são verificados nos PRs que trocam uma família.
