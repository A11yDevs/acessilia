# 0037. Um perfil de planejamento causal: o domínio decide a composição

Inglês: [versão em inglês](0037-causal-planning-profile.md).

- **Status:** Proposta
- **Disposição:** mantida como Proposta até a 0.4.0, por decisão do mantenedor de 2026-12-14 ([#1068](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7705518056)). É experimental, e o aceite exige o backend Fast Downward e critérios de aceitação. A versão 0.3.0 não depende dela.
- **Data:** 2026-11-30
- **Componentes:** core, Toolbox
- **Issues:** [#934](https://github.com/A11yDevs/acessilia/issues/934), [#640](https://github.com/A11yDevs/acessilia/issues/640), [#735](https://github.com/A11yDevs/acessilia/issues/735), [#619](https://github.com/A11yDevs/acessilia/issues/619), [#1009](https://github.com/A11yDevs/acessilia/issues/1009), [#1010](https://github.com/A11yDevs/acessilia/issues/1010)
- **Emendas propostas:** [ADR-0029](0029-symbolic-core-every-step-planned.pt-br.md) (backends por perfil, granularidade das ações, semântica dos fatos) e, de forma prospectiva e só para o perfil causal, [ADR-0036](0036-formula-conversion-invalidation.pt-br.md) (regeneração das conversões). Ver "Relação com ADRs anteriores".

## Contexto

A ADR-0029 decidiu que todo passo semântico é planejado. Desde a #640, os passos de enriquecimento são passos do plano, mas o plano não os compõe. O [inventário causal](../architecture/causal-planning-inventory.pt-br.md) mostra que o Python ainda decide quais metas intermediárias existem, como dependem umas das outras e quais métodos podem atendê-las. O domínio (2.4) apenas executa essa decomposição, com três ações genéricas.

A mesma ordem e as mesmas alternativas são ditas em Python e repetidas como fatos PDDL. Acrescentar uma estratégia exige mudar modelos em Python, não o domínio. O Fast Downward recebe um problema cuja estrutura causal já está resolvida, e o planejador interno padrão não consegue rodar outro domínio.

## Decisão

### Um perfil separado e versionado

- A composição causal é um novo **perfil de domínio**, versionado à parte do domínio 2.4. O perfil 2.4 continua sendo o padrão e continua sem mudanças (`test_domain_identity`) até o novo perfil cumprir os critérios de aceite abaixo.
- O perfil faz parte da identidade dos planos e dos checkpoints (ver "Perfis, checkpoints e migração"). Um plano ou checkpoint de um perfil nunca é retomado no outro.
- O planejador interno recusa explicitamente o novo perfil; não há alternativa silenciosa. O Fast Downward é o backend de referência do novo perfil, com o CI fixado da #790.

### Relação com ADRs anteriores

Enquanto esta ADR for uma proposta, as mudanças abaixo são emendas propostas; as ADRs anteriores continuam valendo como estão escritas.

**ADR-0029.** No aceite, estas cláusulas mudam, e o resto da ADR-0029 continua valendo:

- "O CI deve ... resolver um conjunto de problemas de fixture com o planejador interno e com o Fast Downward" vale só para o perfil 2.4. O perfil causal é validado pelo Fast Downward e pelo validador independente.
- "O planejador interno e o Fast Downward continuam intercambiáveis por trás [do `PlanningEngine`]": uma interface comum não significa que todo backend suporte todo perfil. O engine recusa um perfil que seu backend não suporta.
- A granularidade das ações e a semântica dos fatos são as descritas abaixo.

**ADR-0036.** Sua decisão continua aceita e implementada para o perfil 2.4; esta ADR não a reescreve. De forma prospectiva, e só para uma família que tenha mudado para o perfil causal:

- A parte determinística continua sendo uma projeção: a invalidação seletiva, a leitura de evidências e a preparação dos fatos (decisões 2–5 da ADR-0036).
- A regeneração das conversões afetadas (`math.convert`, `math.verbalize`), que a decisão 1 da ADR-0036 mantém fora do plano, passa a ser ações planejadas.
- Toda chamada de capacidade que continuar fora do plano numa família migrada é uma exceção. Ela informa seu escopo (família e capacidade), a justificativa, o responsável e o critério de saída, e é listada no PR que migra a família. Uma exceção em aberto não pode substituir a migração.

Quando a família de fórmulas mudar, o PR de aceite registra que a decisão 1 da ADR-0036 deixa de valer para esse perfil, por uma nova ADR ou pelo aceite desta.

### Granularidade das ações

- Uma ação é uma transformação semântica de uma representação do documento. Ela é vinculada a uma capacidade da Toolbox, por id e versão exata, ou é simbólica (registrar, `human-review`, concluir). Uma capacidade composta é uma ação, e suas operações internas não são ações (ADR-0029).
- As ações são tipadas e parametrizadas pelo elemento que transformam. Suas pré-condições e efeitos nominais são predicados de representação, não "a obrigação está satisfeita". Por exemplo: LaTeX disponível, MathML disponível, fala disponível.
- Pré-condições e efeitos vêm dos contratos reais das capacidades, não de uma cadeia ilustrativa. Hoje `math.recognize` produz LaTeX a partir de uma região, e `math.convert` (LaTeX para MathML) e `math.verbalize` (LaTeX para fala) leem ambos LaTeX marcado (`_handle_mathml_method`, `_handle_latex_verbalizer_method`). São rotas independentes a partir do LaTeX, não uma cadeia OCR → LaTeX → MathML → fala. Uma dependência que os contratos não declaram não é modelada, porque acrescentaria chamadas.
- Métodos deixam de ser objetos escolhidos numa lista. Uma alternativa é outra ação, com suas próprias pré-condições e custo.

### Semântica dos fatos

- O core projeta o estado inicial a partir do manifesto observado. Cada fato precisa estar apoiado em evidência que o core possa verificar de novo. A presença de uma chave de metadados, ou uma obrigação satisfeita, não é um fato por si só.
- A evidência é classificada por predicado de representação, seguindo a proveniência da ADR-0036:
  - **produzida por uma ação planejada:** proveniência com as variáveis usadas e o digest do valor, na revisão de conteúdo atual (#840);
  - **vinda do extrator:** aceita como observada, com a origem registrada;
  - **corrigida externamente:** o digest não confere mais; o valor é aceito, e a atribuição antiga não;
  - **legada, sem proveniência:** preservada de forma conservadora e aceita como disponível. A falta de proveniência não apaga um resultado válido.
- Um fato vale para uma revisão de conteúdo e um contexto de variáveis matemáticas. Quando um dos dois muda, a projeção invalida os fatos dependentes antes de planejar de novo.
- Um efeito nominal só é confirmado por uma observação válida depois da execução. O executor o registra; o plano não o presume.
- As metas dizem o que é entregue, não os passos. A entrega plena (as representações que a política exige, por exemplo a fala) é a meta. A entrega degradada (LaTeX legível, como a `delivery-policy` permite hoje) só é admitida quando a política permite e a rota plena está indisponível ou esgotada. Essa prioridade é dita pela política, como metas e custos de ações. Uma rota degradada barata nunca pode vencer uma rota acessível viável só pelo custo, e a prioridade não é imposta por código Python de ordenação.
- Percepção (detectores), avaliação e aceite de resultados, admissão, orçamentos e verificação ficam no Python (classificações *política*, *projeção* e *verificação* do inventário). Só as responsabilidades *causais*, e a parte causal das *mistas* (seus `roles` no inventário), migram para o domínio.

### Propriedade dos fragmentos

- As ações de uma capacidade pertencem a um fragmento versionado com essa capacidade (ADR-0029). A composição de fragmentos é a #640 PR 2.
- O piloto não constrói um segundo mecanismo de composição. Se a #640 PR 2 não estiver disponível, o fragmento do piloto é curado no core, no mesmo schema, como uma dependência declarada e temporária, com critério de saída: ele vai para a Toolbox quando a Toolbox servir fragmentos. Se ainda não houver um schema comum de fragmentos estável, isso é uma dependência bloqueante do piloto.

### Perfis, checkpoints e migração

- A identidade de um plano ou checkpoint é: nome e versão do perfil; digest do domínio composto e de seus fragmentos; digest do catálogo de capacidades e dos vínculos; versão do schema do checkpoint.
- **Retomada:** com a mesma identidade, um job é retomado como hoje (ADR-0020).
- **Migração:** uma troca de perfil é explícita, nunca implícita. O job replaneja a partir do seu último manifesto observado. Ele mantém o journal de operações, os resultados aceitos e os orçamentos. As operações pendentes são reconciliadas pelo id da operação antes de planejar. Evidência cuja proveniência seja incompatível com o novo perfil não é reaproveitada, e nenhum efeito é aplicado duas vezes.
- **Rejeição ou reinício:** quando o último estado observado não pode ser reaproveitado com segurança, o job é rejeitado ou reiniciado, por uma política explícita e registrada, nunca em silêncio.
- **Rollback** para o perfil 2.4 segue as mesmas regras no sentido inverso.
- `pipeline/retired_checkpoints.py` (#977) é um precedente, não este mecanismo. Ele só age quando há kinds aposentados e replaneja a partir do manifesto inicial do próprio plano salvo, então o progresso parcial pode se perder quando o id do plano muda. O mecanismo acima é a #934 PR 3, com testes de falha, progresso parcial e rollback. Para o perfil causal, `execution.causal_checkpoint` implementa a identidade, a retomada e a migração (#934 PR 3c-1). Ele retoma a partir do último manifesto observado e nunca continua no meio de um plano; o rollback para o perfil 2.4 faz parte da ligação ao runtime (3c-3).

### Piloto e aceite

O piloto é a família de fórmulas (#934 PR 2): reconhecimento, conversão para MathML e verbalização, como os contratos acima as definem. Ela foi escolhida porque o baseline mostra sua lacuna: a construção canônica faz chamadas a `math.verbalize` que nenhum plano contém (`canonical-math`). O novo perfil substitui o padrão 2.4 para uma família só quando, nos casos diferenciais e no caso `math-reference`:

- todo plano passa num validador independente de pré-condições, efeitos, metas, custos e vínculos;
- os documentos entregues são semanticamente equivalentes aos do perfil 2.4, sob um comparador e uma lista de campos voláteis fixados antes da comparação (#1010). Os planos não precisam ser textualmente iguais;
- as chamadas de capacidade não aumentam em casos e políticas equivalentes, e as chamadas fora do executor para essa família caem a zero ou são exceções listadas (ver ADR-0036 acima). As chamadas são contadas por família, capacidade, tentativa e resultado aceito (#1010);
- os estados de fórmula são cobertos: sem LaTeX; LaTeX, MathML ou fala já válidos; origem desconhecida; contexto de variáveis alterado; capacidade indisponível; sem solução; falha de capacidade. As chamadas necessárias são planejadas, e os resultados válidos são reaproveitados;
- o desempenho do planejamento cumpre o protocolo abaixo;
- uma rota nova, introduzida por um fragmento e um contrato de capacidade, muda o plano sem mudanças na busca nem em código Python de ordenação (#934 PR 4).

**Protocolo de desempenho.** Duas comparações são reportadas, nunca misturadas:

- **Controlada:** 2.4 + Fast Downward contra causal + Fast Downward, com o mesmo build, a mesma configuração de busca e os mesmos limites. Ela isola o custo da modelagem causal. O critério vale aqui: por caso, a latência de planejamento fica em até o dobro da referência 2.4 + Fast Downward, ou dentro de uma tolerância absoluta para casos de poucos milissegundos, o que for maior.
- **Operacional:** 2.4 + interno (o padrão de hoje) contra causal + Fast Downward. Ela reporta o custo de trocar o padrão e é julgada contra o tempo de ponta a ponta do pipeline, não contra a busca topológica submilissegundo do planejador interno.

Cada medição registra o backend e o build, a configuração de busca, os limites de tempo e memória, a identidade do domínio e dos fragmentos, a máquina e as repetições. Ela separa composição, compilação, tradução e grounding, busca, leitura do plano e validação, reporta a latência total de planejamento e conta falhas e timeouts. A tolerância absoluta e sua justificativa são fixadas antes de medir. Uma mudança posterior de protocolo é registrada como tal, nunca aplicada em silêncio depois de ver um resultado. A instrumentação do Fast Downward e a referência comparável são entregues antes do aceite do piloto (#1009, #934 PR 3/4).

O baseline atual (`causal-planning-baseline-0.3.43.json`) mede só o backend interno. Ele é a referência de regressão do perfil 2.4, não a referência do critério.

### Compatibilidade

- Kinds aposentados continuam sendo uma projeção do problema (`retired-kinds`), nunca uma reescrita da estrutura do domínio.
- As regras causais em Python só são removidas depois que uma família passa no aceite e tem plano de rollback (#934 PR 5). O inventário vivo registra então para onde foi cada regra removida; os snapshots arquivados não são editados.

### Decisões em aberto e revisão

Esta ADR continua como Proposta. Decisões em aberto:

| Decisão | Responsável | Resolvida em |
|---|---|---|
| Schema e composição de fragmentos | Core e Toolbox | #640 PR 2 |
| Configuração de busca, limites e tolerância absoluta do critério | Core | #1009, antes do aceite do piloto |
| Comparador semântico e campos voláteis | Core | #934 PR 4a (#1010): `tests/differential/profiles.py`, `profile_volatile.json`; ver `docs/architecture/causal-planning-comparison.pt-br.md` |
| Política de rejeitar ou reiniciar um checkpoint não reaproveitável | Core | #934 PR 3c-1: `reject` por padrão, `restart` só explicitamente (`execution.causal_checkpoint`) |
| Formato da lista de exceções fora do plano | Core | #934 PR 2 |

O aceite exige a revisão dos responsáveis pelo Core e pela Toolbox (processo de ADR, passos 4–5) num PR posterior, que também transforma as emendas propostas em emendas.

## Consequências

- As responsabilidades causais do inventário são a lista de trabalho. Sua remoção é medida contra o baseline, em comportamento e manutenção, não só em linhas. Parte da complexidade vai para o domínio, os contratos e o validador.
- O perfil 2.4 e seu planejador interno ficam como perfil legado suportado. Rodar os dois perfis sobre os mesmos casos é a comparação de que a #619 precisa, entre planejar obrigações pré-decompostas e planejar por estados e metas.
- Trabalho seguinte:
  - #934 PR 2: o piloto de fórmulas e seu fragmento;
  - #934 PR 3: planejador e executor no ciclo fechado, e migração entre perfis;
  - #934 PR 4: validação diferencial e extensibilidade;
  - #934 PR 5: expansão para outras famílias e remoção do Python substituído.
- Conformidade: o teste do inventário (`tests/test_causal_planning_baseline.py`) amarra cada responsabilidade a símbolos reais e cada baseline arquivado ao seu inventário congelado. A ferramenta de baseline recusa uma árvore de trabalho diferente da revisão medida e um runtime que não tenha sido carregado desse checkout. Os critérios de aceite acima são verificados nos PRs que trocam uma família.
