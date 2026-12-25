# Retomar um job a partir do seu checkpoint durável

- **Status:** Aceita
- **Data:** 2026-11-14
- **Componentes:** core, Toolbox (pelos identificadores de operação da ADR-0019)
- **Issues:** #407, #380, #409

<!-- ADR-0041-PROPOSAL C00 -->
> **Disposição ratificada — 2026-12-06.** Mantenedor ratificou direção e conciliação
> C01–C18 da ADR-0041. Esta ADR permanece Aceita nos escopos não afetados e jobs
> legados/não selecionados. Escopos marcados estão **substituídos pela ADR-0041**
> somente no perfil piloto explicitamente adotado; ver
> [mapa ratificado](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020).
> Texto histórico preservado. Isso não ativa perfil ou autoriza implementação;
> pré-requisitos ADR-0041 permanecem. A01–A05 foram ratificadas explicitamente
> em separado em 2026-12-06; ver incorporação/versões na ADR-0041. Ratificação não
> autoriza implementação PL-02.
<!-- /ADR-0041-PROPOSAL -->

## Contexto

Um job interrompido por um reinício da API se perde. O `recover_pending_jobs`
(`backend/api/worker.py`) marca como erro um job deixado em `processing`,
nomeando a etapa em que estava, e um documento longo recomeça do zero se o
usuário o enviar de novo. O cache de resultados da Toolbox só ajuda depois que
uma execução termina, e um retry após o reinício usava um `operation_id` novo, de
modo que a Toolbox não conseguia se juntar ao trabalho já feito.

<!-- ADR-0041-PROPOSAL C01 -->
> **C01 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente a conclusão de segurança do replay; ownership dos identificadores permanece.
<!-- /ADR-0041-PROPOSAL -->

A ADR-0019 definiu `task_id`, `operation_id` e `attempt_id`, fez a Toolbox se
juntar a uma operação conhecida e deixou o diário durável do core para esta
issue. Todas as capacidades que o pipeline de documentos chama são idempotentes
(`execution.idempotent` no contrato da Toolbox, respeitado pelo SDK na #406);
`dataset.sample` é a única capacidade não idempotente e o pipeline de documentos
não a chama. Repetir uma etapa inacabada do pipeline é, portanto, seguro;
repetir uma etapa concluída é apenas desperdício.

## Decisão

### Checkpoints

<!-- ADR-0041-PROPOSAL C02 -->
> **C02 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente autoridade do agregado selecionado e projeções manifest/execution; demais fases permanecem.
<!-- /ADR-0041-PROPOSAL -->

O core deve gravar um checkpoint JSON por fase do pipeline, em
`DATA_DIR/jobs/<task_id>/checkpoints/`. O core os grava pela porta
`JobCheckpoints` do job, que o serviço vincula ao id da tarefa
(`FileJobCheckpoints`; [ADR-0016](0016-core-package.pt-br.md), passo 4):

| Fase | Gravada quando | Contém |
|---|---|---|
| `media` | `media.inspect` respondeu (ou degradou) | a inspeção e sua configuração |
| `manifest` | a extração estrutural passou pelo limite de páginas, depois conforme cada objeto de enriquecimento termina | o manifesto extraído, mantido atualizado com os objetos já concluídos |
| `enriched` | as etapas de enriquecimento terminaram | o manifesto enriquecido |
| `plan` | um plano foi gerado | o plano, a comparação, o manifesto de origem, a decisão do gate e a contagem de replanejamentos |
| `execution` | após cada passo do plano | o manifesto em trabalho, os resultados dos passos até ali e `replan_required` |

<!-- ADR-0041-PROPOSAL C03 -->
> **C03 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente disposição de falha/recuperação do piloto; versão/hash continuam exigidos.
<!-- /ADR-0041-PROPOSAL -->

Um checkpoint deve carregar uma versão de esquema e o SHA-256 do seu payload.
Deve ser substituído atomicamente, para que um processo morto no meio da escrita
deixe a versão anterior, nunca uma truncada. Um checkpoint de outra versão, com
hash divergente ou ilegível não pode ser usado para retomar; ele é registrado no
log e o job falha como hoje, em vez de continuar sobre dados que esta versão não
sabe ler.

Checkpoints existem apenas dentro de um job. O benchmark e a CLI chamam o
orchestrator sem task id e não gravam nenhum, mantendo o comportamento atual.

<!-- ADR-0041-PROPOSAL C04 -->
> **C04 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente redo automático e adoção com aviso; binding permanece e fatos commitados não são apagados.
<!-- /ADR-0041-PROPOSAL -->

Um checkpoint só é reaproveitado sob a configuração em que foi gravado
(#549). Cada fase registra um digest da configuração das etapas que ela
contém (`run_identity.STAGE_FIELDS`, os campos da identidade de
processamento, portanto sem credenciais): a inspeção de mídia, depois a
extração (as opções de fusão e de documento), o enriquecimento (os modelos e
as opções de visão), o plano (o gate de disponibilidade) e a execução (todas
elas), cada uma com o deployment e os providers da Toolbox. O checkpoint do
manifesto gravado durante o enriquecimento também leva a etapa do
enriquecimento, pois carrega o progresso dele. Os digests cobrem também as opções da
execução fora do seu `CoreConfig`: as opções do planejador do orquestrador (no
plano e na execução) e a chave de dry run (na execução), e a revisão do modelo
do serviço (`PROCESSING_MODEL_REVISION`, no enriquecimento e na execução), que
o serviço declara na sua porta de checkpoints. Uma execução retomada cuja
configuração mudou refaz a primeira fase que contém uma etapa alterada e todas
as fases depois dela, mantém as anteriores e registra no log quais etapas
mudaram; uma identidade que não tem uma das etapas da fase, ou que não pode
ser lida, conta como mudança. Um limite: o enriquecimento grava o seu
progresso no checkpoint do manifesto (#407), então, depois de uma mudança na
etapa do enriquecimento (um modelo, por exemplo), a extração roda de novo
também; só a inspeção de mídia é mantida. Um checkpoint gravado antes desses
digests é reaproveitado com um aviso, como antes.

<!-- ADR-0041-PROPOSAL C05 -->
> **C05 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente proibição de representação lógica nova: tabelas de domínio no mesmo DB permitidas, sem outra autoridade.
<!-- /ADR-0041-PROPOSAL -->

Os payloads dos checkpoints são os documentos pydantic que o pipeline já carrega
(`ProcessingManifest`, `NominalPlan`, `PlanningComparison`, passos do
`ExecutionReport`); nenhuma segunda representação é introduzida.

### Recuperação

<!-- ADR-0041-PROPOSAL C06 -->
> **C06 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente elegibilidade de recuperação/reenfileiramento e falha do piloto; idempotência da fila permanece.
<!-- /ADR-0041-PROPOSAL -->

Na inicialização, o `recover_pending_jobs` deve manter a regra para `cancelling`
(o job vira `cancelled`) e para `queued` (o job volta à fila). Para um job
deixado em `processing`, deve:

1. recolocá-lo na fila quando a retomada estiver habilitada
   (`JOB_RESUME_ON_RESTART`), o upload ainda existir e todos os checkpoints
   forem utilizáveis;
2. em qualquer outro caso, falhá-lo como hoje, com a etapa em que estava;
3. deixar intacto um job que já voltou à fila, para que uma recuperação repetida
   não o enfileire duas vezes nem invalide seu status e seus checkpoints.

<!-- ADR-0041-PROPOSAL C07 -->
> **C07 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente exclusão por cancelamento; preservar evidência exigida pelas dependências.
<!-- /ADR-0041-PROPOSAL -->

Um job recuperado esperando na fila ainda não tem tarefa em memória. Ele deve
continuar cancelável: o cancelamento remove sua entrada na fila, o upload e os
checkpoints, e registra o status terminal como faz para um job apenas na fila.

<!-- ADR-0041-PROPOSAL C08 -->
> **C08 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente a permissão final de limpar estado incondicionalmente; shutdown continua distinto de cancelamento.
<!-- /ADR-0041-PROPOSAL -->

Um desligamento gracioso não é um cancelamento. A API deve marcar o processo
como em desligamento antes de parar o worker da fila, e um job interrompido deve
manter o registro em `processing`, o upload, os checkpoints e os identificadores
de operação. A inicialização seguinte então o retoma. Apenas um cancelamento
explícito do usuário limpa esse estado.

<!-- ADR-0041-PROPOSAL C09 -->
> **C09 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente fonte do progresso commitado e congelamento semântico/continuação fail-open no piloto; planos válidos e dono de orçamento permanecem.
<!-- /ADR-0041-PROPOSAL -->

Uma execução retomada deve restaurar o progresso durável que o job mostra (etapa,
progresso, instante de início), não reenviar o e-mail de confirmação e deixar o
orchestrator carregar a última fase e continuar. Ela não pode mudar a semântica
do executor: a ligação do plano é validada contra o manifesto com que ele foi
planejado, `max_retries=0` e o comportamento de não parar diante de um
`execute-obligation` que falhou continuam, `complete-job` ainda recusa uma
obrigação aberta, o orçamento de replanejamento tem um dono e o `run_blocking`
continua esperando.

<!-- ADR-0041-PROPOSAL C10 -->
> **C10 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente permissão de reexecutar exportação automaticamente; publicação/e-mail fora da transação e seus limites permanecem.
<!-- /ADR-0041-PROPOSAL -->

A entrega não é checkpointada. Uma retomada depois que o pipeline terminou
reexecuta as exportações locais e da Toolbox a partir do documento canônico
completo; toda exportação é idempotente. O e-mail de confirmação nunca é
reenviado. Uma queda entre enviar o e-mail de resultado e registrar
`email_delivery` ainda pode duplicá-lo, como antes desta ADR.

<!-- ADR-0041-PROPOSAL C11 -->
> **C11 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente exclusão terminal/cancelamento incondicional e prazo herdado de sete dias para o piloto.
<!-- /ADR-0041-PROPOSAL -->

Os checkpoints devem ser removidos quando o job chega a um estado terminal ou é
cancelado, e varridos pela limpeza periódica após a maior retenção de cache (7
dias), para que um job que desaparece sem estado terminal não deixe dados para
sempre.

### Diário de operações

<!-- ADR-0041-PROPOSAL C12 -->
> **C12 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente inferência incondicional de join/repetição do provider; ownership da correlação permanece.
<!-- /ADR-0041-PROPOSAL -->

O core deve manter um mapeamento durável de `(task_id, slot lógico)` para
`operation_id` no mesmo banco SQLite dos registros de job. O registro deve
reutilizar esse id quando a mesma chamada lógica começar de novo, para que uma
fase reexecutada após o reinício nomeie a operação que a Toolbox já conhece e a
Toolbox se junte a ela em vez de executar o provider duas vezes (ADR-0019).

<!-- ADR-0041-PROPOSAL C13 -->
> **C13 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente repetição após expiry e exclusão incondicional; correlação operacional identity-only e outcome Toolbox permanecem.
<!-- /ADR-0041-PROPOSAL -->

O diário guarda apenas identidade: a Toolbox é dona do estado e do resultado da
operação. Se a Toolbox não retiver mais a operação, a repetição roda sob o mesmo
id, o que é seguro porque o pipeline só nomeia capacidades idempotentes. As
linhas são removidas quando o job termina e varridas após 7 dias.

Os slots cobertos são os que o core já nomeia: o upload do artefato, a extração
primária e a secundária. Ampliar a cobertura para outras chamadas à Toolbox não
muda esta ADR.

### Entrega de um job retomado

*Nota de 2026-12-24 (AEP-0002, tarefa 12A-2): uma exceção à F9 para a entrega.*
A F9 (`docs/f9-automatic-recovery.md`) roda um job retomado no modo de
recuperação automática do SDK, que não admite execução nova na Toolbox e
suspende o job quando uma operação não pode ser resolvida. Esse modo continua
cobrindo todo o processamento do documento (`process()`). A entrega que vem
depois (as exportações, a auditoria do PDF/UA e o áudio) roda fora dele e pode
repetir uma chamada. A exceção vale só ali, e por estas razões juntas:

- o documento está pronto, e a entrega recomeça dele;
- nenhum modelo é chamado;
- toda capacidade que ela chama é idempotente, o que o
  `tests/test_canonical_export_delivery.py` verifica uma a uma;
- a repetição é a mesma operação. Cada chamada tem o próprio slot no journal,
  derivado da capacidade, do conteúdo, das opções, do provider e da política de
  cache. Assim, a Toolbox se junta a ela ou devolve o resultado enquanto a
  retém, e a executa de novo com o mesmo id quando não a retém mais.

O que a exceção não relaxa:

- Uma chamada só é repetida na autoridade registrada para ela. Por padrão, é o
  endereço configurado; com `TOOLBOX_VERIFY_AUTHORITY=true`, é a autoridade que
  a Toolbox confirma antes da chamada. Quando essa autoridade está fora do ar,
  ou outra responde, nada é enviado.
- Nesse caso, ou quando o journal não pode ser lido ou a resposta se perde de
  novo, o job retomado suspende no TXT e no HTML (`delivery_unsettled`) e mantém
  o documento e o journal. Um formato opcional fica de fora, com um aviso.
- TXT e HTML do mesmo documento sempre pedem a mesma coisa. Não há garantia de
  que o PDF/UA saia com os mesmos bytes duas vezes, então a auditoria dele pode
  ser uma operação nova no job retomado.
- As linhas da entrega são resolvidas quando o job termina, não quando o
  processamento termina: as concluídas são esquecidas, e as incertas ficam para
  o cancelamento e a limpeza periódica. Um job interrompido ou cancelado mantém
  todas, e um job do piloto de compromissos lógicos também, termine como terminar, até a
  limpeza periódica.

*Nota de 2026-12-24 (AEP-0002, tarefa 12B): a entrega começa pela montagem.*
As páginas e o documento canônico são montados por
`document.canonical.prepare@1`, depois do plano e antes das exportações. O modo
de recuperação passa a cobrir o pipeline (`execute()`) e termina com ele, e a
montagem é a primeira fase da entrega, com as mesmas razões, o mesmo journal e
os mesmos limites:

- a entrada dela é a execução terminada, cujo checkpoint está salvo, ou um
  resultado do cache; o plano, os efeitos dele e a aceitação do piloto já
  acabaram, e a montagem não reabre nenhum deles;
- `document.canonical.prepare`, `math.convert` e `math.verbalize`, as três
  capacidades que ela chama, são idempotentes, e nenhum modelo é chamado. Cada
  chamada é uma operação do journal do job, inclusive as conversões;
- um job retomado cuja montagem fica sem resposta, ou não consegue ler ou
  confirmar a operação dela, suspende com `delivery_unsettled`, como no TXT e no
  HTML. Sem uma conversão, a fórmula mantém o LaTeX, e o job segue;
- um job retomado durante o plano continua sem admitir execução nova, e uma
  recusa ali continua suspendendo o job.

Antes, essa fase rodava dentro do modo de recuperação: um job reiniciado depois
do plano suspendia sempre que faltasse uma conversão a uma fórmula. Agora ele
termina, o que `tests/test_assembly_in_recovery.py` verifica.

## Consequências

<!-- ADR-0041-PROPOSAL C14 -->
> **C14 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente premissas de último arquivo/repetição na interrupção no piloto.
<!-- /ADR-0041-PROPOSAL -->

- Reiniciar a API durante a extração, o enriquecimento, o planejamento ou a
  execução do plano continua o documento a partir do último checkpoint. Um
  desligamento gracioso mantém o job retomável em vez de marcá-lo como
  cancelado. Uma interrupção dentro de uma fase repete só as chamadas inacabadas
  daquela fase; as etapas de enriquecimento persistem cada objeto concluído, de
  modo que um reinício os pula, e toda operação é idempotente.
<!-- ADR-0041-PROPOSAL C15 -->
> **C15 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente falha incondicional pela ausência de checkpoint em arquivo.
<!-- /ADR-0041-PROPOSAL -->

- Um job sem checkpoint utilizável falha exatamente como antes, então a mensagem
  de recuperação e o e-mail de falha continuam funcionando para jobs mortos antes
  do primeiro checkpoint.
- O checkpoint é um arquivo sobrescrito por fase, não um histórico crescente.
  Seu tamanho é o do manifesto/plano que ele já contém; o custo é limitado pelo
  número de passos do plano.
<!-- ADR-0041-PROPOSAL C16 -->
> **C16 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente retorno automático à semântica antiga; parar agendamento não faz downgrade do perfil registrado.
<!-- /ADR-0041-PROPOSAL -->

- `JOB_RESUME_ON_RESTART=false` restaura o comportamento antigo sem reverter o
  código.
<!-- ADR-0041-PROPOSAL C17 -->
> **C17 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente premissa piloto de perda de resultado e repetição automática do provider.
<!-- /ADR-0041-PROPOSAL -->

- Um reinício da Toolbox ainda perde os resultados das operações em voo; o core
  mantém o id, mas o retry executa o provider de novo. Não existe diário durável
  de operações entre processos na Toolbox, e esta ADR não promete um.
<!-- ADR-0041-PROPOSAL C18 -->
> **C18 — ratificado em 2026-12-06:** `Superseded by ADR-0041`
> ([Direção ratificada](0041-pilot-logical-commitment.pt-br.md#conciliação-de-cláusulas-com-adr-0020)),
> somente no perfil piloto explicitamente adotado; sem ativação ou autorização de implementação. Escopo: Somente contagem exclusiva de tabelas/limpeza incondicional; outro journal de correlação é vedado.
<!-- /ADR-0041-PROPOSAL -->

- O diário acrescenta uma tabela ao `history.db`; os checkpoints acrescentam um
  diretório por job em `DATA_DIR`. A limpeza é dona dos dois.
- A conformidade é verificada por `tests/test_job_resume.py` (integridade dos
  checkpoints, recuperação, continuação do executor, progresso restaurado e o
  diário reutilizado após um reinício simulado) e pelas suítes existentes de
  cancelamento, fila e executor, que devem passar sem mudanças.

## Referências

- #407 (este trabalho), #380 e #409 (identificadores de operação e cancelamento,
  ADR-0019), #406 (retry só de capacidades idempotentes), #350 (prazo local da
  extração).
