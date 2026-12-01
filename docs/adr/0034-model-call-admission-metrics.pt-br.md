# 0034. Métricas de admissão de chamadas de modelo pertencem ao serviço

Inglês: [English](0034-model-call-admission-metrics.md).

- **Status:** Accepted
- **Data:** 2026-11-28
- **Componentes:** core, serviço (backend)
- **Issues:** [#829](https://github.com/A11yDevs/acessilia/issues/829), [#590](https://github.com/A11yDevs/acessilia/issues/590), [#370](https://github.com/A11yDevs/acessilia/issues/370), [#385](https://github.com/A11yDevs/acessilia/issues/385)
- **Baseia-se em:** [ADR-0021](0021-bounded-model-call-execution.pt-br.md), [ADR-0016](0016-core-package.pt-br.md)

## Contexto

A ADR-0021 limita a admissão de chamadas de modelo: uma chamada espera em uma
fila pendente limitada e é rejeitada quando os workers e essa fila estão cheios.
Dimensionar `QUEUE_MAX_CONCURRENT`, `MODEL_CALL_WORKERS` e
`MODEL_CALL_MAX_PENDING` a partir da produção hoje exige ler logs, e o
`snapshot()` do runner era interno: nenhuma rota, exportador ou agregação o
consumia.

Os sinais pertencem a dois donos. Ocupação, capacidade e profundidade da fila
pertencem ao serviço que executa o runner e a `UnifiedQueue`. Retries de
admissão, chamadas recuperadas, passos adiados e os objetos que um run deixa
degradados pertencem à política do Core, mas o serviço precisa agregá-los por
processo. As issues #370 e #385 planejam o trabalho mais amplo de
desempenho/observabilidade; a #829 precisa apenas de uma superfície somente
leitura que operadores e benchmarks possam usar agora, sem um novo serviço de
telemetria.

## Decisão

1. **O serviço exporta um snapshot local ao processo.** `GET /api/v1/metrics`
   devolve `model_calls`, `admission`, `queue` e `capacity`, protegido pelo
   `OBSERVABILITY_API_TOKEN` existente e pelas mesmas regras somente leitura de
   `/history`, `/stats` e `/logs`. A leitura nunca cria ou substitui o owner do
   executor; antes do startup informa zeros com `closed=true`.
2. **Contadores são monotônicos por processo; gauges são instantâneos.** O
   objeto `model_calls` informa `active`, `pending`, `abandoned`, `workers`,
   `max_pending` e seu próprio `uptime_seconds`, além dos acumulados
   `submitted`, `admitted`, `completed`, `failed`, `expirations` e
   `rejections`. Rejeições por capacidade (`rejected_capacity`) são contadas
   separadas das rejeições por encerramento (`rejected_closed`): um deploy não
   pode parecer pressão de admissão. `admitted` conta chamadas que obtiveram
   worker ou vaga pendente; `completed` e `failed` são desfechos do provider,
   então `admitted` não é a soma deles quando chamadas expiram, são abandonadas
   ou o executor fecha. `abandoned_total`, `cancelled_total` e `closed_total`
   são desfechos acumulados que se sobrepõem por projeto: abandono é uma
   reserva retida cujo awaiter saiu, cancelamento do chamador inclui chamadas
   pendentes que nunca ocuparam uma reserva, e fechamento é o
   `ModelCallClosed` que a chamada realmente recebeu.
3. **O Core reporta eventos de política por portas, não por um global.** Um
   método que adia trabalho por `admission_rejected` chama
   `RunPorts.admission.record_deferred_step(method, kind, targets)`. Os agentes
   chamam o método opcional `record_admission_retry(..., recovered=...)` quando
   o runner o fornece. Um runner ou um run sem serviço mantém o comportamento
   no-op existente. As chamadas ao observer são best effort: uma exceção
   ordinária é registrada em debug e nunca altera a chamada, o resultado adiado
   ou o replanejamento; cancelamento não é engolido.
4. **A degradação é contada na fronteira do payload.** O serviço lê
   `canonical_metadata.pddl_visual_failures` após um run ao vivo e conta apenas
   os objetos cujo motivo terminal é `admission_rejected`; adiamentos
   transitórios são contados separadamente. Um elemento tem uma única falha
   terminal: a chave de falha do seu tipo atual. Uma chave restante de um tipo
   anterior (uma fórmula depois descrita como imagem) é obsoleta e não é
   projetada na métrica, então não pode esconder nem duplicar a falha atual. O
   contador é uma soma de objetos únicos por payload ao vivo construído, não
   uma contagem global de ids únicos entre jobs. Um payload em cache não é
   recontado. É uma ocorrência em um payload construído, não prova de entrega:
   um run que falha antes de construir o payload fica visível pelos contadores
   de adiamento e pela falha.
5. **Os labels permanecem limitados.** Os contadores usam o tipo de agente
   (`vision`, `data`), o método e o tipo de objeto (`pictures`, `tables`,
   `formulas`, `inspection`). Uma categoria desconhecida do payload vira
   `other`. Números de página, ids de documento e conteúdo de imagem nunca viram
   label de métrica.
6. **A superfície é aditiva e opcional.** Uma falha ao coletar ou ler as
   métricas nunca altera um run. Implantações com múltiplas réplicas agregam o
   mesmo documento por instância; o endpoint não finge ser um contador entre
   réplicas. Retenção de longo prazo e alertas continuam em #370/#385.
7. **A fila informa profundidade nominal e observada.** `queue` informa
   `queued`, `active`, `started`, `processing`, `max_concurrent`, os acumulados
   `completed`/`failed`/`cancelled`/`cancelled_queued`/`interrupted` e os
   segundos totais de espera/execução. O callback é dono do desfecho do job: o
   worker devolve `done`, `error`, `cancelled` ou `interrupted` em vez de deixar
   um erro tratado ou um shutdown gracioso parecer sucesso. `cancelled_queued`
   conta itens removidos antes de a corrotina começar. `active` pode exceder
   `max_concurrent` em um enquanto um job cancelado ainda termina, acompanhando
   o limite nominal documentado na ADR-0021.
8. **Durações usam relógio monotônico.** Os totais de espera e execução da fila
   usam `time.monotonic()`, então um ajuste do relógio do sistema não os
   distorce; a fila não persiste esses timestamps.
9. **O endpoint é um snapshot suficientemente consistente, não uma transação.**
   Os três grupos são lidos separadamente; podem não descrever o mesmo instante
   exato. Isso é aceitável para dimensionamento operacional e evita um lock
   global no caminho de processamento.
10. **Gerações de contadores são observáveis.** O executor informa seu próprio
    `uptime_seconds`; um owner substituto zera seus contadores, e o operador
    detecta isso pela queda do uptime. O `uptime_seconds` de `admission`
    pertence aos contadores independentes do processo.

## Contrato das métricas

Todos os campos são locais ao processo e somente leitura. Mapas usam chaves
limitadas e uma categoria desconhecida vira `other`; nenhum id de página,
documento ou imagem é chave.

| Campo | Tipo | Unidade | População / incremento | Reset |
|---|---|---|---|---|
| `model_calls.active` | gauge | chamadas | reservas de worker agora, incluindo threads abandonadas | troca do owner |
| `model_calls.pending` | gauge | chamadas | chamadas aguardando worker agora | troca do owner |
| `model_calls.abandoned` | gauge | chamadas | reservas ativas cujo awaiter sumiu | troca do owner |
| `model_calls.submitted` | counter | chamadas | cada chamada a `run()` | troca do owner |
| `model_calls.admitted` | counter | chamadas | chamadas que obtiveram worker ou vaga pendente | troca do owner |
| `model_calls.completed`/`failed` | counter | chamadas | sucesso do provider / falha do provider ou validação | troca do owner |
| `model_calls.expirations` | counter | chamadas | expirações de prazo | troca do owner |
| `model_calls.rejected_capacity`/`rejected_closed` | counter | chamadas | rejeição por capacidade / chamada após fechamento | troca do owner |
| `model_calls.abandoned_total` | counter | chamadas | reservas de worker ainda ativas quando timeout em execução, cancelamento do chamador ou shutdown as abandona (best effort na fronteira de despacho; não se limita à inferência iniciada) | troca do owner |
| `model_calls.cancelled_total` | counter | chamadas | cancelamentos do chamador, em execução ou pendentes; um `CancelledError` levantado pelo provider é falha, não cancelamento | troca do owner |
| `model_calls.closed_total` | counter | chamadas | chamadas que realmente receberam `ModelCallClosed` (após fechamento, ou pendentes/ativas fechadas pelo shutdown); uma chamada já terminal não é contada | troca do owner |
| `model_calls.uptime_seconds` | gauge | segundos | vida desta geração do owner | troca do owner |
| `admission.admission_retries`/`retry_recovered` | counter | eventos | retry imediato do agente / retry que recebeu resposta | processo |
| `admission.deferred_steps`/`deferred_targets` | counter | tentativas de passo / ocorrências de alvo | passo de método adiado / seus alvos rejeitados | processo |
| `admission.degraded_targets` | counter | objetos únicos | objetos terminais com `admission_rejected` em payload ao vivo construído | processo |
| `queue.queued`/`active` | gauge | jobs | jobs aguardando / iniciados e não terminados | processo |
| `queue.completed`/`failed`/`cancelled`/`interrupted` | counter | callbacks | desfecho devolvido pelo worker | processo |
| `queue.cancelled_queued` | counter | jobs | removidos antes de a corrotina começar | processo |
| `queue.wait_seconds_total`/`run_seconds_total` | counter | segundos | totais monotônicos de espera / execução | processo |

## Consequências

Operadores podem dimensionar os controles de admissão a partir de
`rejected_capacity`, `pending`/`active`, `admission_retries`,
`admission_retry_recovered`, `degraded_targets` e dos totais de espera/execução
da fila, em vez de adivinhar por logs. Benchmarks podem comparar configurações
de concorrência a partir do mesmo documento.

A recuperação em `admission_retry_recovered` é o único retry imediato do
agente. Uma passada de retry posterior no nível do documento ou um
replanejamento recupera uma obrigação, não a mesma chamada, e continua sendo a
proveniência entre replanejamentos da #952. `submitted = admitted +
rejected_capacity + rejected_closed` para uma submissão que chega a um desfecho
normal (uma falha de dispatch levanta de `run`). Os contadores de desfecho se
sobrepõem: uma chamada em execução que expira conta em `expirations` e em
`abandoned_total`; uma chamada em execução cancelada pelo chamador conta em
`abandoned_total` e `cancelled_total`; uma chamada ativa abandonada pelo
shutdown conta em `abandoned_total` e `closed_total`; uma chamada pendente
cancelada antes de começar conta só em `cancelled_total`; uma chamada pendente
cujo timer dispara conta só em `expirations` (ela nunca ocupou uma reserva,
então não é cancelamento nem abandono), e uma pendente fechada pelo shutdown só
em `closed_total`. `abandoned_total` mede, portanto, as reservas de worker cujo
awaiter saiu ou que o shutdown abandonou, e `admitted` não é a soma dos
contadores terminais.

`abandoned_total` acompanha o gauge `abandoned` existente, então significa "a
reserva ainda estava retida", não "a inferência começou". Na fronteira de
despacho é best effort por projeto: um timeout do chamador pode observar a
reserva ainda ativa (contada) ou depois de o worker expirá-la e liberá-la (não
contada), mesmo que o provider nunca tenha rodado. O fechamento não transforma
um desfecho já terminal em abandono ou fechamento: uma chamada cujo resultado
já foi resolvido não recebe `ModelCallClosed` e não incrementa nenhum dos dois
contadores. Um provider que levanta `CancelledError` é falha do provider
(`failed`), não cancelamento do chamador; `cancelled_total` conta apenas
cancelamentos solicitados na task do awaiter. `deferred_targets` conta
ocorrências de alvos por tentativa de passo adiado, então pode exceder o número
de objetos únicos entre replanejamentos; `degraded_targets` conta os objetos
terminais únicos de cada payload ao vivo construído, um por elemento, na
categoria do seu tipo atual; chaves de falha restantes de um tipo anterior são
obsoletas e não são contadas. Não é uma contagem global de ids únicos entre
jobs. Um job que falha antes de construir o payload fica visível pelos
contadores de adiamento e pela falha, não como degradação.

Os contadores zeram com a geração do owner do executor e não são persistidos;
um restart ou um owner substituto perde as taxas, não o contrato. Agregação
entre processos ou hosts precisa do coletor planejado na #385. O endpoint é uma
nova superfície pública autenticada; seu modelo de resposta é versionado com o
serviço e a documentação lista os campos. Adicionar um sinal deve manter o
conjunto de labels limitado e não pode fazer parse de mensagens localizadas. Os
testes cobrem a separação capacidade/encerramento, os contadores de retry, as
contagens de adiados/degradados, o snapshot da fila e a rota autenticada.

Follow-ups mantêm o escopo desta PR limitado: a #973 conta degradação em runs
que falham antes do payload e permanece aberta; a #974 (contadores acumulados
de abandono, cancelamento e fechamento) e a #975 (semântica de objeto único
para as categorias degradadas) são implementadas aqui.
