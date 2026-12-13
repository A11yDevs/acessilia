# A projeção do estado observado em PDDL (#640, PR 1)

Inglês, versão normativa: [English version](pddl-state-projection.md)

A [ADR-0029](../adr/0029-symbolic-core-every-step-planned.pt-br.md) compila
cada problema de planejamento a partir do estado observado: os fatos do
manifesto, as obrigações, os resultados já registrados e um snapshot do
catálogo. Esta página documenta o que `PddlProblemCompiler.compile`
(`planning/pddl_processor.py`) projeta hoje, para o domínio v2.4, e o que
ainda falta. `libs/core/tests/test_pddl_state_projection.py` tem um teste por
regra, então uma mudança na projeção aparece no diff.

## Entradas

`compile(manifest, *, selected_roots=None, unavailable_methods=(), catalogue=None)`. O
orquestrador o chama pelo `PlanningEngine` (#744), com um `PlanningProblem`:

- `manifest`: o manifesto de processamento, como observado até agora;
- `selected_roots`: as obrigações a planejar, ou `None` (veja abaixo);
- `unavailable_methods`: os métodos que o plano não pode usar: os que não
  têm handler registrado. Um checkpoint de plano anterior ao domínio 2.4
  também traz os métodos que o gate excluía pelo nome;
- `catalogue` (`CatalogueFacts`, domínio 2.4): o snapshot do catálogo da
  Toolbox, como os requisitos de cada método (capacidade, provider) e o que o
  snapshot oferece. O gate de disponibilidade o monta (`catalogue_facts()`).

## Regras

| Estado observado | PDDL | Observações |
|---|---|---|
| Status do manifesto `extracted` ou `planned` | `(queued)` | O plano começa com `start-job` |
| Qualquer outro status (`processing`, `failed`) | `(processing)` | Um replanejamento continua o job |
| Status do manifesto `completed` | recusado (`ValueError`) | Um job concluído não é planejado |
| — | `(= (total-cost) 0)`, objetivo `(completed)`, métrica `minimize (total-cost)` | Todo problema |
| Raízes: `selected_roots`; sem elas, as obrigações marcadas `selected`; sem essas, toda obrigação não `satisfied` | — | Uma raiz desconhecida é recusada |
| As raízes e suas `dependencies` transitivas | um objeto `obligation` e `(selected o)` para cada | Obrigações fora do fecho não são projetadas |
| `kind` da obrigação | `(kind-of o k)`, um objeto `obligationkind` | |
| Status `satisfied` | `(satisfied o)` | |
| Qualquer outro status (`candidate`, `pending`, `in_progress`, `failed`) | `(pending o)` | Uma obrigação `failed` com um método não tentado ainda pode ser planejada |
| `dependencies` | `(depends-on o predecessora)` | |
| Cada método admissível | `(supports m k)`, `(admissible m o)` | `supports` vem dos métodos admissíveis do manifesto, não de um catálogo |
| `method_costs[m]` | `(= (execution-cost m o) custo)` | 50 quando o manifesto não declara custo |
| Um método fora de `unavailable_methods` | `(available m)` | O Core tem um handler para ele |
| Os requisitos de catálogo de um método | `(requires m c p)`, objetos `capability` e `provider` | A capacidade fica ligada à sua versão exata de contrato, `capability_id@versão` (por exemplo `math.convert@2`, símbolo `math-convert-2`): a versão que o cliente do SDK chama e que a conferência do catálogo exige. Duas exceções deliberadas mantêm o id simples: uma capacidade fora da allowlist do SDK, que a conferência sempre bloqueia, e os fatos de um checkpoint de plano da 0.3.10, que seus replanejamentos mantêm (`toolbox_gate.capability_ref`). Só para os métodos deste problema. Um método sem requisitos não tem nenhum, então é executável qualquer que seja o catálogo. Todo método cujo handler chama a Toolbox está declarado; os outros estão classificados em `toolbox_gate.py`, os locais como transitórios, de validação ou simbólicos (#804) ([#789](https://github.com/A11yDevs/acessilia/issues/789)) |
| Os pares exigidos que o snapshot oferece | `(offered c p)` | O modo padrão: o que o snapshot publica numa versão compatível; nada sem snapshot (falha fechada). Gate `off`: sem fatos de catálogo. Um checkpoint de plano criado sob o antigo `observe` mantém os fatos presumidos: todo requisito é oferecido, e o metadado diz `offered_source: assumed` e lista os métodos que ele presumiu (`assumed_runnable_methods`) |
| — | `(runnable m)`, derivado pelo domínio | `available` e todo requisito oferecido. `execute-obligation` o exige |
| Uma tentativa `failed` ou `rejected` | `(tried o m)` | Uma tentativa `succeeded` não é projetada; seu resultado é o status da obrigação. Uma tentativa `failed` descarta o método para aquela obrigação; uma indisponibilidade transitória não registra tentativa (veja abaixo) |
| Ids, kinds, métodos, capacidades e providers | símbolos PDDL (`[a-z][a-z0-9-]*`), únicos no problema inteiro | Objetos PDDL compartilham um espaço de nomes, qualquer que seja o tipo. A projeção guarda o mapeamento nos dois sentidos |

Fatos duplicados são emitidos uma única vez. O problema não depende da ordem
das obrigações nem dos seus métodos no manifesto. Valores distintos que se
normalizam no mesmo símbolo recebem símbolos distintos (um sufixo de hash),
dentro de um tipo e entre tipos: uma obrigação com o nome do seu kind, ou um
método, uma capacidade e um provider chamados `docling`. Os tipos são nomeados
numa ordem fixa (obrigação, kind, método, capacidade, provider), e o primeiro
fica com o símbolo simples. O validador recusa um objeto declarado duas vezes.

Um conjunto vazio de raízes, ou um manifesto sem obrigações, não projeta
nenhuma obrigação: o plano é `start-job`, `complete-job`.

## O que não é projetado

- O documento em si: elementos, texto, alvos, observações e artefatos ficam
  no manifesto. O plano nomeia só obrigações e métodos.
- Obrigações fora do fecho selecionado.
- Tentativas bem-sucedidas e os resultados dos métodos, exceto pelo status da
  obrigação.

## Verificações

O compilador recusa um problema que não consegue planejar, antes de o
planejador rodar. As verificações rodam nesta ordem, e a primeira que falha é
a reportada:

1. **Raízes.** Uma raiz desconhecida (veja a tabela de regras).
2. **Dependências.** Uma dependência de uma obrigação desconhecida, nomeando a
   obrigação que a tem, ou um ciclo no fecho selecionado, nomeando só o ciclo
   (`a -> b -> a`). Um ciclo entre obrigações não selecionadas não impede o
   problema. O modelo do manifesto também recusa os dois; o compilador
   verifica de novo porque um replanejamento altera o manifesto no lugar, e
   assim todo backend de planejamento falha do mesmo jeito
   ([#783](https://github.com/A11yDevs/acessilia/issues/783)). Os dois usam o
   mesmo percurso (`manifest/dependencies.py`), então encontram o mesmo
   ciclo; cada um redige sua mensagem (a do modelo em português, a do
   compilador em inglês).
3. **Métodos indisponíveis desconhecidos.** Um método indisponível que o
   manifesto não declara: um erro de digitação, não uma lacuna de capacidade.
4. **Estado causal.** Uma obrigação satisfeita com uma predecessora
   insatisfeita. O modelo do manifesto também recusa esse estado; o
   compilador verifica de novo porque um replanejamento altera o manifesto no
   lugar.
5. **Catálogo v2.3.** Para um kind do catálogo v2.3, métodos admissíveis fora
   dele, ou um método sem custo.
6. **Métodos.** Uma obrigação pendente sem método admissível, executável
   (`runnable`) e não tentado.
7. **Status do job.** Um manifesto `completed`.
8. **O problema renderizado.** O `PddlProblemValidator` o confere contra a
   projeção.

## Identidade

- `CompiledProblem.sha256` é o hash do texto do problema. Ele muda
  exatamente quando o estado projetado muda, e o plano o registra
  (`problem_sha256`). O coordenador o confere desde o #744.
- `manifest_sha256` é o hash do manifesto inteiro, inclusive do que não é
  projetado.
- A política de matemática inline do job não faz parte desse vínculo. O
  executor valida o plano contra o manifesto que recebe e aplica a política
  à própria cópia de trabalho (#1054), então um checkpoint legado sem o
  campo mantém o hash e ainda executa com o valor do job. Um chamador não
  pode substituir o manifesto inicial do vínculo por outro.
- A identidade do checkpoint de planejamento inclui os hashes do domínio. O
  executor recusa um plano feito com outro domínio, então, depois de uma
  mudança de domínio (2.3 → 2.4), um job retomado planeja de novo em vez de
  falhar.
- Um job retomado reproduz a decisão de catálogo do checkpoint de plano: não
  lê o catálogo de novo. Uma capacidade que sumiu é descoberta quando sua
  chamada falha na execução, e a tentativa passa a contar como `tried` (veja
  abaixo).
- Política de atualização do catálogo (#940, `planning/catalogue_refresh.py`).
  Só um replanejamento por falha que segue uma falha comum de um método da
  Toolbox sob `enforce` faz uma nova observação do catálogo (a obrigação fica
  `pending` com alternativas). Uma recusa de admissão (`admission_rejected`),
  um cancelamento, uma recusa de autoridade ou uma saída inválida do provedor
  (a obrigação fica `failed`), um resultado incerto (a execução é suspensa),
  um replanejamento por descoberta e uma retomada mantêm a decisão do plano.
  A observação passa pelo cache compartilhado, então tem no máximo
  `TOOLBOX_CATALOG_REFRESH_SECONDS`; as atualizações são limitadas por
  `max_replans`, e nada consulta o catálogo a cada ação. Ela só substitui a
  decisão quando os fatos do catálogo ou os métodos bloqueados mudam; um
  catálogo ilegível é um estado desconhecido e mantém a decisão anterior. Uma
  decisão substituída fica em `superseded_decisions` com o `plan_id` que ela
  explicava, seu `catalog_revision`, `offered_source`, `blocked_methods`,
  `assumed_runnable_methods` e o `refresh_trigger`.
- Mudanças de contexto durante uma execução (#640 PL-01,
  `execution/plan_context.py`). O executor registra qual passo de obrigação
  mudou a revisão de conteúdo (texto, AST de tabela) ou a revisão visual
  (imagem de origem) de cada elemento. Um passo planejado cujo alvo foi mudado,
  sob o mesmo id e tipo, por um passo fora do seu fecho de dependências é
  pulado, e a execução pede um replanejamento; o efeito esperado de um
  predecessor não o invalida, e os passos independentes continuam. O registro
  (`context_changes`) faz parte do checkpoint de execução; um checkpoint
  anterior a ele deixa as mudanças anteriores sem atribuição e continua como
  antes.
- São identidades diferentes. Dois manifestos que diferem só fora da
  projeção (o texto de um elemento, uma observação) produzem o mesmo
  problema, então `problem_sha256` é a identidade do estado de
  planejamento, nunca do estado documental. Checkpoints, contratos de
  delegação e replanejamento guardam as duas.

## O que `tried` significa (#640 PL-04)

`tried` vem de uma tentativa `failed` ou `rejected`. O executor classifica a
falha de um passo antes de registrar uma:

| Falha | Tentativa / `tried` | Obrigação | Replanejamento |
|---|---|---|---|
| Falha semântica ou rejeição (o método rodou; o resultado é insuficiente ou não validado) | registrada, `tried` | `pending` enquanto houver alternativa não tentada, senão `failed` | replanejamento por falha, dentro de `max_replans` |
| Saída inválida do provider (`ToolboxProviderOutputInvalid`, ADR-0040) | registrada, `tried` | `failed` | nenhum implícito |
| Incompatibilidade permanente (`ToolboxCapabilityNotFound`, `ToolboxProviderNotFound`, `ToolboxProviderNotBound`, `ToolboxIncompatibleEndpoint`) | registrada, `tried`: o binding fica excluído para a obrigação | como uma falha semântica | replanejamento por falha para uma alternativa, dentro de `max_replans` |
| Indisponibilidade transitória, comprovadamente antes da admissão (um `ToolboxTimeout` ou `ToolboxProviderUnavailable` levantado de `httpx.ConnectTimeout` ou `httpx.ConnectError`, em todo endpoint de um `ToolboxUnavailable`) | nenhuma: o método continua elegível | `pending`; o passo tem `failure_kind="provider_unavailable"` | replanejamento por falha do mesmo método, só dentro de `max_replans`; uma observação de catálogo da #940 |
| Falha de transporte após a submissão (timeout de leitura ou escrita, `ReadError`, `RemoteProtocolError`, em qualquer endpoint) | nenhuma | inalterada | nenhum: resultado incerto; a execução suspende (`ToolboxRecoveryRequired("uncertain_outcome")`) para recuperação pela identidade da operação |
| Timeout ou indisponibilidade respondidos por HTTP (502, 503, 504: sem causa de transporte) | registrada, `tried` | como uma falha semântica | política inalterada |
| Recusa local de admissão (`admission_rejected`, #828) | nenhuma | `pending` | como uma indisponibilidade transitória |
| Cancelamento (`ToolboxOperationCancelled`, #1003) | registrada | `failed` | nenhum: sem retry, fallback ou replanejamento |
| Resultado incerto (`ToolboxRecoveryRequired`) | nenhuma | inalterada | nenhum: a execução suspende |

Os dois orçamentos são separados e finitos: `max_replans` (2) para
replanejamentos por falha, `max_discovery_replans` (3) para os que seguem
obrigações alteradas. Uma obrigação adiada (transitória ou de admissão) e
seus dependentes ficam fora de um replanejamento por descoberta quando o
orçamento de falhas acaba, então o de descoberta nunca estende o de falhas.
O checkpoint do plano guarda os dois contadores, os dois limites e as
obrigações adiadas (`admission_deferred_ids`, nome anterior ao tipo
transitório), e um reinício os retoma. Quando o ciclo para, registra no log a
causa e os contadores; os objetivos abertos mantêm seu `deferred_reason` e
chegam à verificação de entrega.

Uma falha que o handler do método captura e devolve como
`MethodResult(success=False)` sem tipo continua falha semântica: só as
exceções tipadas acima, ou um `failure_kind` tipado, são classificadas.

## Backends

Os dois backends são conferidos contra o domínio atual no CI. O job
`planning backends (Fast Downward)` roda
`libs/core/tests/test_fast_downward_domain.py` com o Fast Downward 26.6 de uma
imagem fixada (`scripts/planning/fast_downward.env`, executada por
`fast_downward_docker.sh`, com `astar(blind())`).
Os dois backends precisam concordar com e sem catálogo, com todo requisito
oferecido e com o snapshot restringindo, e com nomes repetidos entre tipos. O
job falha a menos que cada um desses
casos tenha rodado e passado ([#790](https://github.com/A11yDevs/acessilia/issues/790)). Localmente
os testes ficam fora da seleção por padrão; selecione-os com `-m fast_downward`
e aponte `ACESSILIA_FAST_DOWNWARD` para esse script ou para um build do Fast
Downward. Os predicados derivados exigem uma busca cujas heurísticas suportem
axiomas, como o padrão `astar(blind())`.

## O que a ADR-0029 ainda pede

| ADR-0029 | Hoje | Próximo |
|---|---|---|
| A disponibilidade de capacidades e providers é predicado do problema | Feito no domínio 2.4: `requires`, `offered` e o derivado `runnable` | — |
| O `toolbox_gate` vira só relatório | Feito: o snapshot é a entrada (`enforce` é o padrão), e o gate registra a decisão no log e em `canonical_metadata.pddl_toolbox_availability` | — |
| Ações operacionais ligadas a um id de capacidade e versão exata | Os fatos de requisito nomeiam `capability_id@versão`; os métodos ainda nomeiam handlers locais | #640, PR 2: as próprias ações, com os fragmentos de domínio |
| Um resultado atualiza o estado uma vez por `operation_id` | Os status e as tentativas do manifesto | #640, PR 3, com o journal da ADR-0020 |
| Os passos de enriquecimento são ações; inspeção e extração são o bootstrap | Os três rodam antes do planejamento | Enriquecimento: #640, PR 2, desenhado em [workflow-actions.pt-br.md](workflow-actions.pt-br.md). O bootstrap fica na 0.3.0; planejá-lo é a [#816](https://github.com/A11yDevs/acessilia/issues/816) (0.4.0) |

`domain_description_v2.4.md` é dado de pacote versionado: seu hash vincula
planos salvos, então ele mantém o conjunto de modos com que foi distribuído,
incluindo `observe`. Esta página e
[toolbox_integration.pt-br.md](../toolbox_integration.pt-br.md) são a referência
viva para os modos atuais do gate.
