# Piloto do planejamento causal: fórmulas (#934, PRs 2, 3a, 3b, 3c-1, 3c-2, 3c-3a, 3c-3b, 3c-3c-1 e 3c-3c-2)

Inglês: [versão em inglês](causal-planning-formulas.md).

A primeira família planejada no perfil causal da [ADR-0037](../adr/0037-causal-planning-profile.pt-br.md). O domínio é composto de fragmentos curados ([ADR-0038](../adr/0038-domain-fragment-contract.pt-br.md)), e o problema é projetado das fórmulas observadas. **Ainda não está ligado ao runtime** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): o domínio 2.4 continua padrão, e só o Fast Downward planeja este problema.

## O que muda em relação ao domínio 2.4

No domínio 2.4, `verbalize-formula` é uma obrigação por fórmula com dois métodos alternativos, `mathml` e `latex-verbalizer`. O plano produz um deles, e a construção canônica regenera o resto fora do plano (`canonical-math` no [inventário](causal-planning-inventory.pt-br.md)).

No piloto não há obrigação. A meta é a entrega de cada fórmula, e o planejador compõe os passos:

| Ação | Fragmento | Precisa de | Produz | Custo |
|---|---|---|---|---|
| `crop-formula-region` | `pdf.render@3` | `has-region` | `has-crop`; remove `has-region` | 5 |
| `recognize-formula` | `math.recognize@2` | `has-crop`, `awaits-math-reading` | `has-latex`; remove `has-crop`, `awaits-math-reading`, `has-mathml`, `has-speech` | 15 (`formula-recognizer`) |
| `read-formula-by-vision` | `vision.formula@1` | `has-crop` | `has-latex`; remove `has-crop`, `awaits-math-reading`, `has-mathml`, `has-speech` | 20 (`vision-description`) |
| `convert-formula-to-mathml` | `math.convert@2` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@2` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
| `deliver-formula` | core, simbólica | `has-mathml`, `has-speech` | `formula-delivered` | 0 |
| `deliver-formula-degraded` | core, simbólica | `has-latex`, `degradation-allowed` | `formula-delivered` | 1000 |

- Conversão e verbalização são rotas independentes a partir do LaTeX, como nos contratos reais: `math.verbalize` lê LaTeX, não MathML.
- Os dois leitores espelham o passo legado: o novo LaTeX remove o MathML e a fala do conteúdo antigo (`invalidate_derived_results`), e uma leitura é registrada uma única vez, então ela consome o recorte. Um plano nunca reaproveita um resultado que uma leitura substitui.
- A renderização é uma ação própria: os leitores leem o recorte salvo que ela produz, então o reconhecimento depende de `pdf.render` pelos fatos, não por uma sequência fixa. O custo dela é o mesmo em todas as rotas de leitura, então nunca decide entre elas.
- Os custos são os custos legados dos métodos (`DEFAULT_METHOD_COSTS`), então os dois perfis continuam comparáveis.
- Com os custos do piloto, a rota degradada nunca vence uma rota acessível viável. Isso é uma preferência, não a autorização, que é política (`degradation-allowed`).

Os fragmentos são package data em `libs/core/src/acessilia_core/planning/domains/fragments/`. Eles ficam curados no core até a Toolbox servi-los ([acessilia-toolbox#221](https://github.com/A11yDevs/acessilia-toolbox/issues/221)).

## Fatos e sua evidência

`planning.causal_formulas.compile_formula_problem(manifest, offered=..., allow_degraded_delivery=...)` é uma projeção pura: nenhuma chamada à Toolbox, nenhuma leitura de arquivo, nenhuma mudança no manifesto.

| Predicado | Evidência |
|---|---|
| `has-latex` | texto não vazio que um reconhecimento registrado aceitou (`formula_recognition` por `math.recognize` ou `vision`, enquanto ele trata do conteúdo atual; veja *Validade da evidência*), ou com marcação LaTeX ou `metadata.latex_markup` (`manifest.builder.formula_has_latex`) |
| `has-crop` | sem LaTeX, uma referência de recorte que ainda é desta fórmula (`metadata.region_crop_ref`, veja *Validade da evidência*), e nenhuma recusa final atual do leitor de visão |
| `has-region` | sem LaTeX, sem recorte atual, e uma página de recorte e uma caixa de proveniência utilizável numa fonte renderizável (`enrichment.common.formula_region_evidence`) que o renderizador não recusou para esta fonte e região. Uma falha registrada (`formula_recognition_failure`) o mantém, como o passo tenta de novo |
| `awaits-math-reading` | `has-crop` ou `has-region`, e nenhuma recusa atual do `math.recognize` (`metadata.formula_reading_refused`, sobre esta fonte, conteúdo e recorte) nem falha do seu provider naquele recorte (`metadata.formula_reading_failed`) |
| `has-mathml`, `has-speech` | um resultado de texto não vazio que continua válido para o conteúdo da fórmula (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | política: quem chama permite a entrega degradada (`allow_degraded_delivery`, como a `delivery-policy` legada) e o snapshot não pode oferecer a rota plena. Não depende do LaTeX inicial: o reconhecimento pode produzi-lo no mesmo plano, e a ação degradada continua exigindo `has-latex` |

Um resultado é válido quando este core o produziu para o conteúdo atual da fórmula. As variáveis do documento não o mudam aqui: a montagem converte de novo o que elas marcam (#1305). Um resultado de origem desconhecida (o extrator, um checkpoint legado) ou corrigido fora do core é mantido, como a ADR-0036 o mantém. A presença de uma chave, sozinha, não é evidência.

Uma fórmula classificada como `unresolved` fica de fora, como o passo de reconhecimento a deixa de fora: a classificação continua sendo percepção, no Python. Também fica de fora uma fórmula sem leitura possível: sem LaTeX e com um registro de reconhecimento `text-layer` (todos os leitores a recusaram, então ela mantém a camada de texto) ou com uma região que o renderizador recusou e sem recorte. Uma leitura que foi produzida nunca é esse caso, tenha ou não marcação. As duas são relatadas como `needs-review`.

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
- sem `math.verbalize@2` no snapshot, a fórmula é entregue degradada;
- um resultado que o reconhecimento substitui é refeito, não reaproveitado;
- sem a rota plena, uma fórmula sem LaTeX é reconhecida e depois entregue degradada; com uma política restritiva, ela não tem plano;
- uma fórmula sem LaTeX e sem recorte possível não tem plano;
- uma fórmula sem LaTeX é recortada uma vez e lida pelo `math.recognize`, não pelo leitor de visão, que é mais caro; depois que o `math.recognize` a recusa, o leitor de visão lê o mesmo recorte;
- um documento sem fórmulas tem um plano vazio.

## Planejamento (#934 PR 3a)

`planning.causal_engine.CausalPlanningEngine` planeja este problema com o Fast Downward, o único backend do perfil. Os perfis e seus backends são nomeados uma só vez, em `planning.profiles` (`obligations@2.4`, `causal@1`). O planejador interno, ou `both`, é recusado na construção do engine (`UnsupportedPlanningProfile`), sem fallback.

- **A execução.** `planning.fast_downward.run_fast_downward` é a chamada única que os dois perfis compartilham. Ela passa os limites globais de tempo e memória do driver e lê o último arquivo de plano e as estatísticas da busca. No timeout, envia `SIGTERM` a todo o grupo de processos do planejador e dá ao adaptador `CLEANUP_TIMEOUT_SECONDS` para encerrar e limpar; o wrapper Docker usa essa janela para parar, remover e confirmar a ausência do contêiner nomeado e rotulado por execução; ele recusa um nome pertencente a outra execução e reporta um contêiner sobrevivente após um status ambíguo de `docker start -a` como falha de infraestrutura. Em seguida envia `SIGKILL` mesmo que o líder já tenha saído, porque um filho pode sobreviver a ele, e guarda as estatísticas parciais. A busca padrão é `astar(blind())`, a do backend 2.4, para que a comparação controlada da ADR-0037 use a mesma busca; é uma baseline controlada, não uma escolha de desempenho. Os limites (60 s, 2 GB) são provisórios; a #1009 fixa a configuração definitiva. O backend 2.4 mantém o comportamento: só aceita saída 0 com plano, e um timeout ou uma falha ao iniciar levanta a exceção original.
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

## Ciclo fechado (#934 PR 3b)

`execution.causal_loop.run_causal_loop` planeja, executa e observa em rodadas, dentro de limites.

- **Ações por vínculo.** `execution.causal_actions.CausalActionRegistry` é um mapa somente-leitura de um vínculo de capacidade (`capacidade@versão`, versão ≥ 1) para o seu handler, nunca de um nome de ação. O registro de produção (`formula_action_registry`) contém:
  - `math.convert@2` e `math.verbalize@2`, pelas mesmas funções por fórmula dos métodos do 2.4 (`convert_formula`, `verbalize_formula`);
  - com um `FormulaSource`, as ações de recorte: `pdf.render@3`, `math.recognize@2` e, com um leitor de visão, `vision.formula@1` (#934 PR 3c-2, *Reconhecimento como ação*).

  Uma capacidade sem handler não é oferecida ao planejador. Um handler declara uma falha esperada como seu resultado: `failed` (sem resultado) ou `unavailable` (ADR-0007).
- **Execução.** `execution.causal_executor.execute_causal_plan` primeiro passa o plano por `validate_causal_plan`, e não executa nada de um plano feito para um manifesto anterior (`stale-plan`). Depois confere cada passo duas vezes, contra o estado observado (`observe_formulas`, a projeção do compilador, mais os fatos de política do problema):
  - **antes da chamada:** as pré-condições do passo precisam valer. Um passo anterior pode ter mudado o que o plano supunha; então o passo não chama nada e termina em `precondition-not-observed`.
  - **depois da chamada:** um passo de capacidade se confirma quando os átomos de representação que sua ação adiciona são observados e os que ela remove não são. Uma ação sem efeito observável nunca se confirma. Um handler que relata sucesso sem o resultado termina em `effect-not-observed`. Uma entrega não chama nada e registra a revisão de conteúdo da fórmula.

  Cada passo de capacidade roda dentro do log de escritas derivadas, então uma mudança de conteúdo invalida os resultados antigos (#840). Uma exceção levantada por um handler é um defeito (`error`), nunca uma falha da capacidade. Exceções do callback do journal e da observação se propagam. O primeiro passo não confirmado interrompe a execução. Cada passo vai para o journal com o digest do plano e com a indicação de se um handler foi chamado (`on_step`).
- **A evidência de MathML é estrutural.** Tanto no compilador quanto na observação, `has-mathml` exige XML bem formado cuja raiz é `<math>`, com o namespace do MathML ou sem namespace (`formula_conversions.is_mathml`). Tipos de documento e declarações de entidade são recusados antes da análise. A equivalência do MathML com o LaTeX não é verificada. Um texto legado que não é MathML é convertido de novo.
- **Rodadas.** Estas regras são política do Python; o que chamar e em que ordem é do plano:
  - uma capacidade que não pôde atender sai do snapshot do catálogo até o fim do job;
  - uma capacidade que falhou, ou cujo efeito não foi observado, gasta o seu **orçamento de falhas** (`failure_budget` ≥ 1). O orçamento é por capacidade, somando todas as fórmulas do job, então uma fórmula que ela não consegue tratar pode bloqueá-la para as outras. Essa granularidade é deliberada, e a #1010 mede o seu custo;
  - uma pré-condição perdida ou um plano desatualizado não gasta nada e replaneja; nem um alvo que uma capacidade recusou (`declined`, #934 PR 3c-2, abaixo);
  - um plano cumprido com uma meta ainda aberta (uma fórmula encontrada, um resultado desatualizado) é uma descoberta;
  - todo replanejamento conta para `max_replans` (≥ 0), e o ciclo termina então em `replan-limit`;
  - um resultado de planejamento sem plano encerra o ciclo com o mesmo nome;
  - um plano recusado pelo validador do executor o encerra com `invalid-plan`;
  - a exceção de um handler o encerra com `error`;
  - uma exceção do planejador (erro de uso ou de configuração) se propaga.

  Sem a rota plena, a entrega degradada é planejada quando a política a permite, e o problema é insolúvel quando não permite.
- **Relatório.** Ele traz as rodadas (snapshot, resultado do planejamento, execução, ou o motivo da recusa do plano), as capacidades retiradas e o motivo, e as chamadas por capacidade. Cada fórmula recebe um estado final:
  - `delivered`: uma entrega plena confirmada do seu conteúdo atual, com MathML e fala ainda observados;
  - `delivered-degraded`: uma entrega degradada confirmada do seu conteúdo atual, com o LaTeX ainda observado;
  - `ready`: as representações são observadas, mas nenhuma entrega desse conteúdo foi confirmada;
  - `pending`: nenhum dos casos acima;
  - `needs-review`: classificada como `unresolved` e fora das metas do piloto.

  `completed` significa que as metas do piloto foram entregues; `needs_review` lista o que fica para uma pessoa, então um plano vazio nunca é lido como acessibilidade plena.

## Checkpoints e retomada (#934 PR 3c-1)

Com um repositório de checkpoint (`run_causal_loop(…, checkpoint=…)`), o ciclo salva seu estado em cinco momentos:
- antes de cada chamada de handler;
- depois de cada passo;
- depois de cada rodada;
- quando o job termina;
- depois de uma migração ou de uma retomada terminal, que salva na escrita seguinte.

Os passos são contabilizados um a um, então um job interrompido no meio de uma rodada guarda o que essa rodada gastou. O contrato é `execution.causal_checkpoint.CausalCheckpoint` (`schemas/causal_checkpoint.schema.json`). Ele guarda:

- o documento a que pertence (`scope`: id do manifesto, id do documento de origem, digest da origem) e a identidade do job;
- um digest do conteúdo;
- o último manifesto observado;
- as contagens de falha, as retiradas e as chamadas;
- as entregas confirmadas, cada uma com sua revisão de conteúdo;
- o histórico de todas as rodadas (seu tamanho é o número de rodadas usadas);
- as chamadas pendentes e interrompidas;
- as migrações;
- o resultado terminal e sua mensagem.

**Identidade** (ADR-0037). A identidade do job é composta por:

- o perfil (`causal@1`) e o schema do checkpoint;
- o domínio em que o job planeja, composto para as referências pedidas que têm handler, e cada referência de fragmento;
- o digest das referências do catálogo, e o digest das referências com handler (os vínculos);
- a política de entrega e os limites (`max_replans`, `failure_budget`).

**Decisão de retomada** (`decide_resume`):

| Checkpoint | Decisão | O que se mantém |
|---|---|---|
| nenhum | `fresh` | nada |
| mesmo escopo e identidade | `resumed` | tudo, inclusive o resultado terminal |
| mesmo escopo, perfil e schema, outra identidade | `migrated`, registrada em `migrations` | o manifesto observado (resultados aceitos), o histórico, as contagens de falha, as retiradas por `failures-exhausted`, as chamadas e as chamadas interrompidas. Quando o **domínio** mudou (catálogo, vínculos, fragmentos), as demais retiradas e as entregas são descartadas. Quando só a **política ou os limites** mudaram, elas são mantidas, exceto as entregas degradadas quando a política passa a proibi-las. O orçamento de falhas novo vale para as contagens restauradas, e uma retirada continua definitiva para o job. O resultado terminal é apagado |
| outro documento, manifesto mais novo que o salvo, outro perfil, schema desconhecido, payload corrompido, manifesto inválido | a política explícita `incompatible` | `reject` (padrão) levanta `CausalCheckpointRejected`, sem tocar o manifesto do chamador; `restart` começa do manifesto do chamador e registra o motivo (decisão `restarted`) |

O nome da política e o da decisão diferem de propósito: `restart` é o que o chamador permite, e `restarted` é o que aconteceu.

**Estado terminal.** Um job que terminou (com qualquer resultado) o salva, na mesma escrita que registra o que o decidiu (a rodada, ou o passo registrado no journal de um defeito de handler), então uma interrupção entre as duas não o perde. Uma chamada pendente ou uma rodada apenas iniciada nunca é lida como resultado. Retomado com a mesma identidade, ele devolve esse resultado sem replanejar; só uma migração (uma identidade nova) pode tentar de novo. Um job retomado cujas metas já foram todas entregues termina sem uma rodada nova. As entregas confirmadas do conteúdo atual entram no problema como fatos `formula-delivered`, então um job com entrega parcial nunca entrega uma fórmula duas vezes.

**Integridade.** `content_sha256` cobre o payload inteiro, e o manifesto salvo é validado antes de qualquer reaproveitamento, então um checkpoint corrompido ou gravado pela metade é detectado. O digest detecta acidentes; não é uma autenticação. Confia-se que o repositório não é forjado, e o seu adaptador (3c-3) responde pela atomicidade e pelo isolamento.

**Nenhum efeito duas vezes, dentro do que é persistido.** Um job retomado ou migrado nunca continua no meio de um plano. Ele replaneja a partir do manifesto observado, que substitui o do chamador, com as entregas confirmadas como fatos. Antes de cada chamada de handler, o ciclo salva uma chamada **pendente**, com um id de operação estável formado pelo documento, o vínculo, os elementos e suas revisões de conteúdo. Um job interrompido entre essa chamada e o registro do passo no journal encontra a chamada pendente: ela é contada, registrada como **interrompida** e planejada de novo, já que o resultado não salvo se perdeu. O lado remoto dessa chamada não é reconciliado: isso exige capacidades idempotentes e é um gate da ligação ao runtime (#1012, #1040). As rodadas contam para `max_replans` através das retomadas, e um job que as esgota diz isso (`the replan budget is spent: …`).

## Reconhecimento como ação (#934 PR 3c-2)

`execution.causal_actions.formula_action_registry(config, source=..., vision=...)` registra os leitores ao lado das conversões. Cada um roda sobre as fórmulas do seu passo, e o executor confirma o efeito por observação. Um handler diz como foi cada alvo: `succeeded`, `declined` (nenhum resultado, por um motivo local ao alvo, registrado para que as pré-condições da ação deixem de valer ali), `failed` (tentado de novo dentro do orçamento da capacidade) ou `unavailable` (a capacidade está fora do ar).

| Binding | Handler | Resultado |
|---|---|---|
| `pdf.render@3` | registrado com um `FormulaSource` (o arquivo de origem e o diretório de dados do run). Recorta a região (`_toolbox_formula_crop`) e a salva como artefato endereçado por conteúdo, registrado como `region_crop` | nenhum recorte da caixa (uma faixa fina demais, uma caixa, mídia ou fonte que a Toolbox recusa): `declined`, registrado em `formula_reading_refused`, então a região não é renderizada de novo e a fórmula sai das metas; uma fonte que não pode ser lida: `failed`; outro erro da Toolbox: `unavailable`, com o detalhe |
| `math.recognize@2` | sempre registrado. Lê o recorte salvo (`pipeline.enrichment.formula_readers.recognize_formula_crop`); o primeiro candidato ranqueado que a camada de texto aceita vira o LaTeX da fórmula, registrado como o passo legado o registra | nenhum candidato aceito: `declined`, registrado em `formula_reading_refused`, então `awaits-math-reading` sai e o recorte fica para o leitor de visão; um provider que falhou neste recorte (`502 provider_execution_failed`): também `declined`, registrado em `formula_reading_failed`, porque não houve leitura a recusar; uma indisponibilidade: `unavailable` |
| `vision.formula@1` | registrado com uma porta de leitor de visão (`FormulaVisionReader`; `formula_readers.vision_formula_reader` adapta o modelo de visão e o seu breaker). Incorpora a resposta como o fallback legado (`fold_vision_formula_reading`) | LaTeX que a camada de texto recusa: `declined`, uma recusa definitiva registrada como reconhecimento `text-layer` com todas as leituras recusadas, então a fórmula sai das metas como `needs-review`; uma descrição segura de outra coisa: `declined`, a fórmula vira figura; sem resposta, uma resposta incerta ou pressão de admissão no executor de modelos: `failed`, sem registro; breaker aberto: `unavailable`; um desligamento do executor de modelos: o job é interrompido (`CausalCallInterrupted`), sem falha nem erro, e a chamada pendente é reconciliada na retomada |

- **Uma leitura aceita é LaTeX.** O leitor registra `latex_markup`, então uma leitura sem marcação (`x = 1`, `2^8`) é `has-latex` para as conversões. Uma leitura é um conteúdo novo: os resultados do conteúdo antigo são removidos mesmo quando o texto não mudou, como o efeito da ação declara. As recusas anteriores ficam no `rejected` da leitura, e um `formula_recognition_failure` antigo é limpo.
- **Um recorte perdido** (o arquivo não pode ser lido) é esquecido e o passo é `declined`: a rodada seguinte recorta a região de novo.
- **O leitor de visão** é uma capacidade que o core serve, não a Toolbox (`causal_formulas.CORE_CAPABILITIES`). Não tem versão de contrato do SDK, então `toolbox_gate.capability_ref` devolve o nome sem versão; a referência vem do fragmento (`core_capability_refs()`, `vision.formula@1`), e quem chama a oferece no snapshot.

O planejador decide que a visão vem depois de uma recusa do `math.recognize`, pelos fatos e pelos custos:

- com os dois oferecidos, um recorte é lido pelo `math.recognize` (15), não pela visão (20). Essa preferência vale sob uma busca ótima, a padrão do engine (`astar(blind())`); um alias satisficing pode ler pela visão primeiro, com custo maior e resultado correto;
- uma recusa do `math.recognize`, ou uma falha do seu provider no recorte, remove `awaits-math-reading`; a rodada seguinte planeja o leitor de visão sobre o mesmo recorte, que não é renderizado de novo;
- sem o `math.recognize` (não oferecido, retirado ou esgotado), o leitor de visão é planejado direto;
- uma leitura que o leitor de visão também não consegue dar encerra a meta da fórmula para revisão, e o job entrega as outras fórmulas.

**Uma recusa é local.** O executor só mantém o `declined` de um handler quando a observação o mostra: a pré-condição da ação deixou de valer para aquele alvo (uma recusa ou falha do provider registrada, um recorte perdido, uma fórmula que virou figura). Caso contrário, é uma falha. No ciclo, um `declined` não gasta orçamento de falhas nem retira nada, e a rodada que ele encerra não conta para `max_replans`, então as recusas de algumas fórmulas nunca bloqueiam um leitor saudável para as outras. Cada capacidade recusa um alvo uma vez sem custo: uma segunda recusa do mesmo alvo (um recorte perdido de novo) mantém o status observado, `declined`, na execução, no callback do journal, no histórico e no checkpoint, e é cobrada do orçamento como uma falha; o histórico registra a cobrança ao lado (`StepRecord.charged`). Isso limita as rodadas gratuitas a uma por capacidade e alvo. Os registros de passo ganharam o status `declined` e o campo `charged`, então o schema do checkpoint passa a `causal-checkpoint:1.1.0`. `CausalRunReport.replans` conta as rodadas executadas depois da primeira, não o orçamento de `max_replans`; um checkpoint 1.0.0 segue a política `incompatible`.

Uma fórmula transformada em figura sai das metas de fórmula sem gastar o orçamento do leitor de visão; confirmar as metas da própria figura é o contrato de observador por família (#1034). Sem o leitor de visão oferecido, uma fórmula que o `math.recognize` recusou não tem mais leitura, e o job é insolúvel, como qualquer meta sem rota; encaminhar essas fórmulas para revisão humana é um gate da ligação (#1012).

## Validade da evidência (#934 PR 3c-3a, #1048)

A projeção lê os fatos só do manifesto, e um manifesto pode ser restaurado de um checkpoint ou editado fora do core. Por isso a evidência que o piloto lê registra a que ela se refere, e só é fato enquanto isso continua valendo. Ler a evidência não faz I/O (`pipeline.enrichment.formula_evidence`).

| Evidência | Registro | É fato enquanto |
|---|---|---|
| um recorte (`has-crop`) | `region_crop_ref`: o id do artefato, o caminho relativo ao diretório de dados do run, o SHA-256 dos bytes, e o digest da fonte, a revisão de conteúdo e a região (página e caixa) de onde ele foi recortado | a fonte, o conteúdo da fórmula e a região continuam os mesmos, e o caminho é o artefato de recorte endereçado por conteúdo daquele digest (`artifacts/regions/<escopo>/<sha256>.png`: relativo, sem `..`, `.` nem NUL). O `region_crop` legado (um caminho absoluto) continua ao lado para o passo legado, mas não é evidência: uma fórmula só com ele é recortada de novo |
| uma recusa (`awaits-math-reading`, uma região recusada, uma recusa final) | `formula_reading_refused`, leitor → as leituras recusadas, o digest da fonte, a revisão de conteúdo, e o digest do recorte (um leitor) ou a região (o renderizador) | a fonte, o conteúdo e aquele recorte ou região continuam os mesmos. Uma recusa de outra fonte, de conteúdo antigo ou de outro recorte não é motivo para não perguntar de novo. Registros anteriores à 0.3.57 (`{leitor: rejeitadas}`) não têm identidade, então esses leitores são consultados de novo |
| uma falha do provider (`awaits-math-reading`) | `formula_reading_failed`, leitor → o provider, o digest da fonte, a revisão de conteúdo e o digest do recorte. Fica no manifesto e nunca é exportada | a fonte, o conteúdo, o recorte e o provider continuam os mesmos; o ciclo esquece a falha de outro provider ao começar ou retomar. Não é uma recusa nem ausência de fórmula. Uma fórmula que outro leitor respondeu perde o registro |
| uma leitura aceita (`has-latex`) | `formula_recognition` por `math.recognize` ou `vision`, com a revisão de conteúdo que a leitura deixou | o conteúdo é essa revisão. Um registro sem revisão (o passo legado, o perfil 2.4) é lido como antes |
| uma conversão (`has-mathml`, `has-speech`) | `formula_conversion[key].revision`: a revisão de conteúdo que a conversão leu, ao lado das variáveis e do digest | a revisão de conteúdo é a atual, então um resultado de conteúdo substituído fica desatualizado mesmo quando a invalidação #840 não rodou. Uma revisão nula (um registro anterior) é lida como antes; uma malformada fica desatualizada |

Todo campo de identidade é obrigatório: um campo ausente ou nulo não é evidência, então dois valores ausentes nunca coincidem. O registro legado `text-layer` é histórico, não uma recusa: a recusa final do piloto é a recusa atual do leitor de visão, e uma fórmula só com o registro legado é lida de novo.

Os leitores resolvem um recorte contra o diretório de dados que receberam, recusam um caminho que resolve para fora dele (inclusive por link simbólico), recusam um arquivo maior que um recorte de fórmula e conferem os bytes com o digest registrado. Qualquer falha esperada de um caminho vindo do manifesto (um byte NUL, um ciclo de links, um arquivo ausente) é um recorte que não pode ser lido, nunca um erro do handler: o recorte é esquecido e recusado (`declined`), e a região é recortada de novo. Um checkpoint retomado com outro diretório de dados custa, portanto, uma recusa gratuita e uma renderização. As ações de recorte (`pdf.render@3`, `math.recognize@2`, `vision.formula@1`) só são registradas com um `FormulaSource`, de cujo diretório de dados elas leem.

**Política.** A evidência é validada quando é lida, não apagada quando o conteúdo muda: um registro que volta a ser atual (a mesma fonte, conteúdo, região e recorte) é reaproveitado, o que é correto, já que ele trata exatamente disso. Os registros ficam no manifesto como histórico para auditoria. Por compatibilidade, resultados sem proveniência (extração), resultados corrigidos fora do core e registros legados sem revisão são mantidos; se o perfil precisa de um modo estrito antes da ativação, e vincular o arquivo de origem ao digest do manifesto, são a #1053.

O que o perfil causal aceita de um manifesto é o que essas verificações aceitam; todo o resto é derivado de novo.

## Repositório do checkpoint (#934 PR 3c-3b, #1040)

`execution.causal_checkpoint_store.JobCausalCheckpointStore` é o `CausalCheckpointStore` que a ligação ao runtime vai usar. Ele guarda o checkpoint causal nos próprios checkpoints do job (`ports.JobCheckpoints`), na fase `causal` (`ports.PHASE_CAUSAL`). Essa fase é guardada pelo serviço (`ports.STORED_PHASES`), mas não é uma das fases ordenadas do run 2.4 (`CHECKPOINT_PHASES`). Nem o run 2.4 nem a recuperação dele a leem: `job_checkpoint.resumable` verifica as fases do perfil que retoma, por padrão as do 2.4.

| Gate (#1040) | Decisão |
|---|---|
| Atomicidade | `JobCheckpoints.save` substitui uma fase de forma atômica: o serviço grava um arquivo temporário, faz `fsync` e então `os.replace`. Um processo que para no meio da escrita deixa o checkpoint anterior, nunca um parcial. Isso é substituição atômica, não durabilidade: o diretório não recebe `fsync` depois do rename, então uma queda de energia pode manter o checkpoint anterior, e um processo morto pode deixar um arquivo temporário órfão. O digest de conteúdo do checkpoint ainda detecta um payload parcial |
| Falhas | Um checkpoint que não é confiável levanta erro no `load`, como `JobCheckpoints.load`, e também uma fase que este adaptador não escreveu (um envelope, uma geração ou um autor que ele não reconhece). Um `save` que falha levanta erro. Nenhum dos dois é lido como "sem checkpoint", nem como uma decisão `incompatible`: o ciclo propaga o erro tanto com `reject` quanto com `restart`, porque não distingue um checkpoint corrompido de uma falha transitória. Uma fase causal não confiável nunca bloqueia uma retomada 2.4 |
| Isolamento | Um repositório por job, indexado pelo job. A verificação é otimista, e só otimista. Um envelope traz uma geração e uma revisão, um token aleatório sorteado a cada escrita, então um checkpoint removido e escrito de novo nunca é tomado pelo que um repositório viu (o caso ABA). Um `save` ou `remove` levanta `CausalCheckpointConflict` quando o envelope guardado não é o que o repositório leu ou gravou por último, e um repositório só faz qualquer um dos dois depois de ter carregado. Isso detecta a escrita de outra execução feita entre duas operações do repositório, mas não a impede: a verificação lê antes de escrever, e o port não tem compare-and-swap, então dois escritores dentro dessa janela não são detectados. A execução exclusiva de um job, durante todo o run e o rollback (forçado ou não), é um gate de ativação da ligação ao runtime (#1012, #934 PR 3c-3c). Hoje o serviço executa um job num worker por vez; a ligação precisa manter essa garantia, ou tomar um lock por job |
| Fase e rollback | Só `causal`. Um rollback para o perfil 2.4 a remove (`remove`, o rollback do port `CausalCheckpointStore`) sob a mesma verificação, e levanta erro quando a fase permanece, já que o `remove` do serviço é best effort. Só `remove(force=True)` descarta um checkpoint não confiável. `force` fica só no adaptador, não no port: é uma ação administrativa de um operador autorizado (#1012), fora da garantia de isolamento, nunca um fallback automático. A limpeza de um job terminal remove todas as fases |
| Custo de escrita | Cada save grava o manifesto e o histórico inteiros: cerca de 5 saves por fórmula, cada um do tamanho do manifesto (0,64 MB para 1000 blocos). Cada save antes lê de volta o envelope guardado, que o repositório em arquivo interpreta e calcula o hash inteiro, então um save custa cerca de uma leitura e uma escrita do manifesto. Com `measure`, o repositório conta saves e estima os bytes gravados e lidos: o tamanho de cada envelope serializado de forma compacta, não o documento do serviço nem o I/O físico. Gravar o manifesto só quando ele muda, e compactar o histórico, são um gate para documentos longos (#1055) |
| Idempotência remota | Uma chamada interrompida é contada, registrada e planejada de novo, mas o lado remoto dela não é reconciliado. As capacidades do piloto não guardam estado remoto, então essa chamada pode rodar duas vezes, ao custo da chamada. Uma capacidade com estado remoto precisa antes aceitar o `operation_id` da chamada pendente como chave de idempotência |
| Confiança | O digest de conteúdo detecta acidentes, não falsificação. O checkpoint fica no diretório de dados do job, que só o serviço escreve. Atravessar uma fronteira de confiança exige assinatura ou MAC |

## O estágio de fórmulas (#934 PR 3c-3c-1)

`pipeline.causal_stage.run_causal_formula_stage` é como um job roda o piloto. O run 2.4 continua como está (ADR-0037): o estágio roda sobre o manifesto que a execução 2.4 deixou, antes de verificar as obrigações não satisfeitas e de exportar o documento. Os resultados que ele grava carregam a proveniência, então a construção canônica os reaproveita em vez de chamar a Toolbox de novo. Nada o chama ainda; a ligação ao orquestrador é a #934 PR 3c-3c-2.

| Passo | Decisão |
|---|---|
| Catálogo (#1012) | A decisão de disponibilidade do run só cobre os métodos 2.4. `planning.causal_catalogue` avalia as chamadas do próprio piloto (`toolbox_gate.causal_pilot_requirements`: `pdf.render`, `math.recognize`, `math.convert`, `math.verbalize`, nos providers que o run chama) sobre o **mesmo** snapshot do catálogo, com a mesma verificação. Cada capacidade oferecida é uma ref `capacidade@versão`; as outras ficam retidas, com os motivos. `vision.formula@1` só é oferecida quando o run tem um leitor de visão. Sem snapshot, o estágio levanta `CausalCatalogueUnavailable`: nunca recorre a um catálogo não verificado. Identidade: a identidade do plano e do checkpoint resume as refs oferecidas, que decidem as ações do piloto. A revisão do catálogo no snapshot (providers e implementações) fica nos metadados do estágio, mas não faz parte dessa identidade, então só uma troca de provider não migra um job. Se deveria migrar é um gate de ativação da #1012 |
| Fonte (#1053) | `FormulaSource.bound` verifica, antes de qualquer chamada, que o arquivo de onde os recortes saem tem o digest que o manifesto registra (`manifest.source.sha256`). Outro arquivo, um ausente ou ilegível (com a causa), ou um manifesto sem digest levanta `FormulaSourceMismatch` |
| Evidência estrita (#1053) | O estágio roda o ciclo com `strict_evidence=True`, que o ciclo registra no manifesto (`extractor.configuration["causal_evidence"]`), então o planejador e o executor projetam da mesma forma. Só conta como evidência o que este core produziu para o conteúdo atual. Não contam e são derivados de novo: uma conversão sem proveniência; uma corrigida fora do core; uma sem revisão de conteúdo; uma sem contexto de variáveis bem formado (uma lista vazia é válida); uma leitura aceita registrada sem revisão; e a flag `latex_markup` da extração. A verificação é estrutural: os hashes mostram que este core produziu o resultado para este conteúdo, não que ele é matematicamente equivalente. A marcação no próprio texto da fórmula continua sendo LaTeX. O modo faz parte da identidade do job (`strict_evidence`, schema do checkpoint `causal-checkpoint:1.2.0`), então ligá-lo migra um job e esquece as entregas dele. Um checkpoint 1.1.0 (Core 0.3.59) é atualizado, não rejeitado como schema desconhecido. Antes, ele é validado como 1.1.0: o digest de conteúdo; uma identidade que declara 1.1.0 e não tem nenhum dos campos que a 1.2.0 acrescentou; e o digest da identidade que o escritor registrou. Só então a identidade ganha os dois campos com os padrões `False` (como ele rodou), e os digests são recalculados. O job retoma, ou migra para a identidade que pede. Um checkpoint antigo inconsistente segue a política `incompatible` |
| Rota de revisão (#1012) | O fragmento core, revisão 3, acrescenta `route-formula-to-review`. Ela entrega uma fórmula para revisão humana sob o fato de política `review-allowed`, a um custo (10000) acima de qualquer outra rota. Assim, uma fórmula sem rota é revisada e as outras continuam sendo entregues: uma fórmula nunca torna o problema inteiro insolúvel. O ciclo a reporta como `needs-review`. A política é o `review_allowed` do ciclo (desligado por padrão, como antes); o estágio a liga. O custo é uma preferência, não uma prova de que não há rota: uma busca ótima (`astar(blind())`, o padrão) nunca roteia uma fórmula para revisão quando outra rota é oferecida, mas um alias satisficing ou um plano aceito num limite podem fazer isso. A configuração da busca no caminho de produção é um gate de ativação (#1012, #1010) |
| Roteamento (#1012) | O perfil causal é autoritativo para as fórmulas de um job que opta por ele. O relatório do ciclo é gravado de volta na obrigação `verbalize-formula` de cada fórmula, seja o que for que o run 2.4 tenha deixado ali, e as tentativas dela ficam como histórico. **Entregue:** satisfeita, quando as obrigações de que ela depende estão satisfeitas (senão, listada como `blocked`). As tentativas só usam os métodos do template de fórmula do 2.4 (`human-review` numa escalada): o perfil 2.4 transforma todo método admissível num método que pode planejar, e o manifesto entregue recusa uma tentativa com um método não admissível. Como o perfil causal entregou cada fórmula fica registrado no elemento (`formula_causal_delivery`, interno, nunca exportado; revisão da #1065). **Entregue degradada:** aberta, como o perfil 2.4 deixa uma fórmula exportada como LaTeX: um aviso enquanto o LaTeX é legível. **`needs-review`** (não resolvida, recusada por todos os leitores ou roteada para revisão): escalada para revisão humana, como o perfil 2.4 escala uma fórmula que não consegue classificar; a obrigação fica aberta, um adiamento é limpo, e a última tentativa é `human-review`. É um aviso enquanto a fórmula mantém o LaTeX; sem nada legível, ainda falha o job, como no 2.4. **`ready` ou `pending`** (o ciclo terminou sem entregá-la): aberta, com uma tentativa que diz o status e como o ciclo terminou, mesmo onde o run 2.4 tinha satisfeito a obrigação, então um plano vazio ou parcial nunca passa por acessibilidade completa. O roteamento é idempotente: uma tentativa igual à última não é acrescentada de novo, então um estágio retomado do checkpoint, que guarda o manifesto antes do roteamento, não repete o histórico |
| Resultados não validados (revisão da #1059) | Depois do ciclo, uma conversão que o modo estrito não aceita e que o ciclo não derivou de novo vai para `formula_unvalidated`, um campo reservado `{chave: valor}`. Ele guarda o resultado rejeitado que restava em cada chave, não um histórico de todas as conversões substituídas; um valor anterior de outro formato fica em `previous`. Ela fica como histórico, porque pode ser uma correção humana, mas deixa de ser a representação da fórmula: nem o gate de legibilidade nem a exportação a tomam por resultado validado, e a construção canônica converte a fórmula de novo ou exporta o LaTeX. O gate de legibilidade (`obligations._formula_has_readable_content`) também só conta MathML quando ele é estruturalmente MathML, nos dois perfis |
| Erro do ciclo | Um ciclo que termina em `error` (um defeito de handler) levanta `CausalStageFailed`, com o relatório. Nada é gravado de volta nas obrigações |
| Identidade do artefato (#1053) | Um recorte só é evidência quando o escopo do caminho é o desta fonte e desta fórmula (`formula_evidence.crop_scope`), então um artefato de recorte de outra fórmula ou fonte não é recorte desta, mesmo com os mesmos bytes |
| Diretório de dados (#1053) | Um recorte é resolvido dentro do diretório de dados do run, e o confinamento e o digest dele são verificados antes da leitura. Um arquivo trocado entre essa verificação e a leitura fica fora do modelo de ameaça do piloto, porque só o serviço que roda o job escreve no diretório de dados dele. O diretório não é aberto por um handle (`openat`/`O_NOFOLLOW`); uma implantação que o compartilhe com um escritor não confiável precisa mudar isso antes |
| Erros do repositório (#1012) | O estágio usa o repositório do job com `incompatible="reject"`. Um erro que o repositório levanta se propaga |

## Ligação ao runtime (#934 PR 3c-3c-2)

O estágio roda num job quando o serviço opta por ele: `PDDL_PLANNING_PROFILE=causal@1`. O padrão, `obligations@2.4`, roda como antes. `pipeline.causal_runtime` dá ao estágio as entradas do run e decide o que uma falha significa; o orquestrador o chama depois da execução 2.4 e dos replanejamentos, antes de verificar as obrigações não satisfeitas e de montar o payload.

| Gate (#1012) | Decisão |
|---|---|
| Opt-in | `Settings.pddl_planning_profile` é repassado para `PddlAccessibilityOrchestrator(planning_profile=...)`. Um perfil desconhecido, ou `causal@1` sem Fast Downward (`PDDL_FAST_DOWNWARD`), é recusado na construção do orquestrador, então o serviço não sobe, em vez de falhar um job |
| Entradas | O arquivo de origem e o diretório de dados do run, o modelo de visão como leitor de fórmulas com o disjuntor de provedor do run, e o `JobCausalCheckpointStore` do job (nenhum fora de um job: nada retoma). O catálogo: com o gate de disponibilidade `off`, não há catálogo e nada é consultado; senão, vale o snapshot de `toolbox_gate.catalog_cache`, nenhum quando não pode ser lido. Um `PDDL_PLANNING_PROFILE` em branco é o padrão; não há alias `PMV_` depreciado |
| Busca | `CausalPlanningEngine` com a própria busca ótima (`astar(blind())`). O alias e as opções de busca do 2.4 (`PDDL_FAST_DOWNWARD_ALIAS`, `PDDL_FAST_DOWNWARD_SEARCH`) não valem aqui, então a rota de revisão continua sendo o último recurso |
| Isolamento | O estágio roda fora do event loop sobre uma cópia profunda do manifesto; só um estágio que termina é adotado |
| Recuo | Cada um destes casos deixa o manifesto 2.4 como estava, e o job entrega o que o perfil 2.4 entrega: sem catálogo; uma fonte que não é o documento do manifesto; um defeito de handler; um checkpoint que não é confiável (`CausalCheckpointStoreError`, que traz o erro do serviço como causa); um erro de I/O (`causal_runtime.FALLBACKS`); ou um ciclo que termina sem completar (um limite, nenhum plano), cujo estágio parcial não é adotado. O payload registra o recuo e o motivo, sem a mensagem do erro, que fica só no log (`canonical_metadata.pddl_causal_formulas`, com `fallback: obligations@2.4`, e o relatório do estágio quando há um), acrescenta um aviso técnico e não vai para o cache. Um opt-in nunca deixa um documento pior do que o perfil 2.4 deixaria; um estágio que completa é autoritativo para as fórmulas |
| Não é recuo | `CausalCheckpointConflict` falha o job, porque outra execução do mesmo job gravou o checkpoint causal e a exclusividade foi quebrada. Um desligamento do runner do modelo interrompe o job, como no 2.4. Qualquer outra exceção é um defeito: ela se propaga e nunca é reportada como recuo |
| Dry run | Um dry run (`PDDL_EXECUTE_DRY_RUN`) não roda o estágio nem faz rollback de uma fase causal: o payload registra `outcome: skipped`. O dry run do 2.4 também não chama nenhum handler |
| Reinício | Um checkpoint íntegro, mas que não é deste run (por exemplo, o manifesto 2.4 avançou), reinicia o estágio (`incompatible="restart"`): o trabalho dele era sobre outro manifesto. Um checkpoint que falha nas verificações de integridade dentro de um envelope válido (o digest do conteúdo ou da identidade não confere, ou ele não pode ser lido) não é reiniciado por cima (`corrupted="reject"`): o estágio recua, e a fase é mantida para diagnóstico. A integridade é verificada primeiro, então um perfil alterado ou ausente, ou um manifesto salvo que não é o documento registrado no escopo do checkpoint, é corrupção, nunca incompatibilidade. `decide_resume` distingue os dois casos; a política `corrupted` dele segue a `incompatible`, salvo indicação |
| Exclusividade | O serviço executa um job num worker por vez, e o estágio roda dentro do run desse job; o conflito acima detecta uma violação |
| Recuperação | A recuperação do serviço verifica as fases 2.4 (`job_checkpoint.resumable`). Uma fase causal não confiável não a bloqueia: o estágio do run retomado recua |
| Rollback | Um run 2.4 remove a fase `causal` que um run causal deixou (`discard_causal_checkpoint`, verificada contra a geração). Uma não confiável é mantida e registrada no log: só um operador a descarta (`remove(force=True)`). A limpeza de um job terminal remove todas as fases |
| Manifesto roteado | O checkpoint do estágio guarda o manifesto antes do roteamento. O roteamento é idempotente, então um estágio retomado roteia de novo e não repete histórico; o manifesto roteado não é persistido à parte |
| Identidade | `planning_profile` entra nas opções do checkpoint só quando não é o padrão, então os checkpoints 2.4 mantêm a identidade. O cache de processamento acrescenta o perfil e o digest do domínio piloto composto (`causal_formulas.pilot_domain_sha256`), então um documento 2.4 nunca é servido a um job causal, e uma nova revisão de fragmento processa de novo. Só uma troca de provider não migra um job (a decisão da 3c-3c-1). O estágio toma a própria decisão de catálogo sobre o snapshot que lê: a decisão do 2.4 não cobre as chamadas do piloto. Ela é registrada com a revisão dela ao lado da do plano 2.4 (`catalogue.plan_revision`). As refs oferecidas fazem parte da identidade do job, então um catálogo que mudou entre execuções migra o job |
| Contexto de variáveis | O estágio converte o LaTeX como está. Depois, a montagem informa, sob as variáveis do documento entregue, toda conversão afetada por elas (`document.canonical.prepare@1`, #871), e o core a descarta e converte de novo o LaTeX que a Toolbox marcou: custa uma chamada, nunca um resultado errado. Essa chamada fica fora do plano, então a ADR-0037 pede que ela seja uma exceção listada, com responsável e critério de saída, antes de a família de fórmulas passar para este perfil |
| Fronteira de entrega | `formula_unvalidated` é metadado interno (`manifest.derived.FORMULA_UNVALIDATED`). Fica no manifesto, mas não sai nos blocos entregues, como a proveniência das conversões |

## Ainda não

Para ativar o perfil por padrão:
- a validação diferencial contra o perfil 2.4 e o caso `math-reference`, e o custo em chamadas do modo estrito em documentos reais (#934 PR 4, #1010);
- o custo de escrita do checkpoint em documentos longos (#1055).
