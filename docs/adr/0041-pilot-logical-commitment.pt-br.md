# 0041. Compromisso lógico atômico para um piloto limitado

[English](0041-pilot-logical-commitment.md)

- **Status:** Proposta (Proposed)
- **Data:** 2026-12-06
- **Componentes:** Core, persistência da aplicação, SDK, Toolbox, infraestrutura
- **Issues:** [#640](https://github.com/A11yDevs/acessilia/issues/640), [#639](https://github.com/A11yDevs/acessilia/issues/639), [#632](https://github.com/A11yDevs/acessilia/issues/632), [#735](https://github.com/A11yDevs/acessilia/issues/735), [Toolbox #255](https://github.com/A11yDevs/acessilia-toolbox/issues/255)
- **Emendas propostas:** conciliação limitada a cláusulas da [ADR-0020](0020-job-resumption-and-operation-journal.pt-br.md) e esclarecimento stateless/disponibilidade abaixo para a [ADR-0006](0006-availability-and-failover.pt-br.md) e Constituição da Toolbox. Nenhuma vigora enquanto esta ADR for Proposed.

## Contexto

PL-02 distingue operação/comando remoto, resultado, consumo/efeito lógico
autorizado e plano/step. [Observações correlacionadas](../architecture/correlated-observation-contract.pt-br.md)
e a [fronteira de entrega #639](../../libs/core/src/acessilia_core/operation_delivery.py)
preservam correlação operacional; não comprometem efeito lógico. Os
[oráculos privados](../architecture/core640-pl02-oracles.pt-br.md) descrevem
condições de aceite, não um protocolo de persistência.

O journal de correlação operacional já usa `history.db`. Checkpoints por fase
são arquivos JSON separados. Substituição atômica de arquivo e commit SQLite não
formam uma transação única. Retomar passo, receber resultado ou restaurar um
checkpoint não prova compromisso conjunto de decisão, efeito e progresso. As
premissas históricas de replay/limpeza da ADR-0020 exigem disposição por perfil.

As deliberações D1–D7 do mantenedor selecionam a direção registrada abaixo;
unicidade semântica e política de retenção continuam abertas. Trata-se de
**proposta**, não garantia implementada ou ratificada. A [ADR transversal
candidata #1083](https://github.com/A11yDevs/acessilia/pull/1083) permanece Proposed;
esta ADR não a aceita nem altera seus contratos operacionais.

## Decisão (proposta; vigora somente após aceite)

### 1. Piloto limitado e versionado

O escopo é o agregado lógico mínimo da fatia representativa 0.3.0 selecionada
por #640/#735. `math.recognize@1` via `formula-recognizer` continua candidato
preliminar, não escolha aprovada de provider/saída/ausência de reconhecimento.
O agregado contém decisão commitada, efeito lógico autorizado e progresso
durável necessário à recuperação desse efeito, com binding e revisão esperada.
Não exige mover todo o manifesto ou estado do job para SQL. Comprometer uma
unidade não conclui por si só toda obrigação/meta do job nem autoriza trabalho
fora do plano. O [gate de exportação ADR-0026](0026-strict-canonical-export-gate.pt-br.md) permanece exigido.

A adoção é incremental, por perfil explicitamente versionado e opt-in para
**novos jobs**. Identidade/versão e matriz de compatibilidade devem ser registradas
antes do aceite da implementação. Esse perfil de adoção/persistência não é domínio
de planejamento novo nem sinônimo do perfil operacional Toolbox. Sua identidade
persistida sobrevive a
reinício, mudança de configuração e substituição de plano/checkpoint. Sem backfill
automático, upgrade de jobs antigos, fabricação de compromissos históricos a
partir de resposta/checkpoint de sucesso ou downgrade por flag. Jobs legados
mantêm o contrato registrado; a suspensão conservadora F9 existente não é relaxada.

Composição dinâmica, coordenação multi-host, brokers, event sourcing e a
refatoração ampla 0.4.0 ficam fora. Bootstrap permanece aquisição de conhecimento,
`obligations@2.4` permanece baseline suportada e o perfil causal não é promovido.

### 2. Um banco, responsabilidades separadas

A aplicação hospedeira deve comprometer **decisão, efeito e progresso do piloto
atomicamente numa transação SQLite no `history.db` existente**. Tabelas de domínio
para esse agregado são permitidas no mesmo banco. Não constituem outro journal
operacional, autoridade de correlação ou serviço de persistência. O layout exato
não é definido aqui. O journal operacional existente mantém o único mapeamento
Core para operação/autoridade originais; a Toolbox continua dona de admissão,
execução, cancelamento e resultado operacionais.

Estado lógico de domínio não pode sobrescrever lifecycle operacional nem inferir
sucesso da Toolbox pela presença de cache/artefato. A cardinalidade operação para
consumos não é limitada a um: uma operação pode atender consumos autorizados
distintos. Bindings/evidências retidas não criam outra autoridade de resultado.

A [ADR-0016](0016-core-package.pt-br.md) é preservada: Core mantém modelos/política
lógicos, recebe persistência por ports da aplicação e não importa SQLite, backend
ou configuração de ambiente. Aplicação mantém tecnologia e adapter transacional.
Ports existentes permanecem compatíveis; evolução necessária exige coordenação/
revisão separadas. Esta proposta docs-only não altera port ou implementação.

Checkpoints em arquivo podem permanecer projeções compatíveis ou carregar estado
fora do agregado selecionado. Não podem ser a única prova de compromisso dele,
nem sua substituição apagar essa prova. Recuperação do agregado usa a transação
autoritativa, sem afirmar participação de arquivo, provider, artefato ou e-mail
externos. Adapters de projeção/reconstrução e identidades históricas continuam
sujeitos a #908 e revisão explícita.

### 3. Identidade opaca estável e unicidade semântica

Uma unidade lógica autorizada recebe identidade opaca estável de consumo,
persistida e explicitamente vinculada a escopo, alvo/obrigação, input/contexto
relevantes, operação/authority, resultado/contrato e autorização. Registrar apenas
resultado/referência/digest/proveniência efetivamente disponíveis. Plano/step e
attempt HTTP são contexto/diagnóstico, não chaves únicas de consumo.

A mesma unidade autorizada mantém a identidade em replay, restart e troca de
plano/checkpoint. Consumos distintos exigem autorizações distintas e unidades
semânticas realmente diferentes; outro ID opaco não basta. **Unicidade semântica
transacional é obrigatória além da unicidade do identificador**: entregas
concorrentes ou IDs propostos diferentes não podem aplicar o mesmo efeito
autorizado duas vezes. O critério de equivalência/colisão permanece aberto abaixo;
não se escolhe chave serializada, algoritmo de geração ou DDL. Sem UUIDv7,
watermark ou inferência temporal de replay.

### 4. Compromisso condicional e replay histórico

Após validar envelope e autenticação/autorização aplicáveis ao escopo e acesso à
decisão, consultar a decisão de consumo registrada. Replay idêntico de decisão
commitada retorna essa decisão sem mutação **antes** de validar contexto atual
para novo consumo, mesmo após avanço de revisão. Replay histórico não concede
acesso nem efeito novo.

Para conteúdo/binding conflitante, preservar decisão/efeito e reportar conflito.
Outcome anterior não commitado ou ambíguo deve ser reconciliado antes do aceite.
Novo consumo exige autorização atual, binding operação/resultado, plano/step
válidos, alvo, input e contexto relevantes. A transação condiciona o compromisso
à revisão lógica esperada e impõe unicidade semântica junto da atualização de
decisão/efeito/progresso. Revisão obsoleta não autoriza o mesmo update por outro ID.

A transação commitada é a fronteira lógica, não resposta HTTP, flag em memória
ou save best-effort de checkpoint. Ack perdido/ambíguo exige lookup/reconciliação
da mesma identidade. Persistência/estado operacional desconhecidos suspendem
aceite/dependentes, sem novo envio remoto, identidade, fallback ou replan implícito.
F8 (`ToolboxOperationWaitTimeout`) permanece **não terminal no fluxo planejado**:
encerra a espera local, não a operação ou o job. Não estabelece falha terminal
nem ausência comprovada e não permite nova execução; recuperação/reconciliação
mantêm a mesma operação e autoridade. As guardas F9 permanecem. Execução
adicional exige plano autorizado válido e a política limitada suportada.

### 5. Retenção limitada, restore e rollback

A retenção deve ser limitada e coordenada por dependências entre correlação
operacional, decisões/efeitos/progresso, checkpoints retomáveis e resultados/
marcadores/referências Toolbox retidos. Nenhuma janela numérica arbitrária é
definida aqui. Job terminal/cancelado, cache expirado ou checkpoint substituído
não prova sozinho que todos os fatos necessários podem ser apagados. Limpeza
não transforma estado incerto em ausência comprovada/reexecução.

A política deve limitar storage e definir o que ocorre quando a recuperação segura
não está disponível: suspensão explícita ou disposição terminal autorizada, sem
ressurreição implícita ou retenção indefinida. Política/janelas concretas continuam
abertas. Cancelamento não é consentimento de exclusão (ADR-0035).

A aquisição de backup/snapshot deve produzir um **ponto de recuperação consistente
com WAL**, preservando todos os commits exigidos pela retenção nesse ponto,
inclusive dados commitados ainda no WAL. Copiar apenas o arquivo principal
`history.db` não evidencia essa consistência. O procedimento de aquisição deve
ser qualificado sob escritas concorrentes e estados relevantes do WAL, com
evidência independente de preservação de todos os commits retidos no ponto de
recuperação declarado. Nenhuma ferramenta ou implementação é escolhida aqui.
Consistência da aquisição do backup, consistência do restore e compatibilidade
binário/schema/perfil são requisitos separados; qualificar um não prova os demais.

Restore preserva agregado lógico consistente e binding operacional original, com
artefatos/projeções exigidos ou recusa/suspensão explícita. Não expor stores
restaurados divergentes como a mesma autoridade ativa. Rollback declara combinações
binário/schema/perfil suportadas; drenar ou recusar transição incompatível. Desligar
o perfil para jobs futuros não reescreve jobs existentes nem fabrica compromisso
legado. Restore/rollback não podem rebindar operação ou repetir trabalho incerto.

## Stateless Toolbox: invariante versus topologia piloto

A [Constituição da Toolbox em 2c5e2885](https://github.com/A11yDevs/acessilia-toolbox/blob/2c5e2885655b245556861dacc4ed4a93933b40d0/docs/constitution.md),
Identity e princípios 2/6 descrevem fronteira operacional stateless; a
[ADR-0006](0006-availability-and-failover.pt-br.md) objetiva réplicas stateless
compatíveis. Registros operacionais duráveis autoritativos exigem explicitar uma
distinção, não reverter silenciosamente esses princípios.

**Invariante arquitetural:** Toolbox permanece stateless quanto a workflow Core,
metas/planejamento, sessão do agente e decisões semânticas, incluindo consumo e
compromisso lógicos. Store operacional durável não lhe transfere essa autoridade.
Executores continuam substituíveis; identidade de processo não é autoridade
operacional. Só recursos efêmeros pertencem à instância executora. A autoridade
durável pertence à fronteira de persistência qualificada do deployment.

Essa persistência operacional pode cobrir admissão/binding de comando, tentativas/
ownership de execução, arbitragem de cancelamento, outcome terminal e payload/
referência/digest disponíveis, com retenção limitada. Não é memória de agente ou
ledger lógico Core. `history.db` Core e store operacional Toolbox são **domínios
de ownership diferentes**: Toolbox não abre o banco Core; Core consome registros
operacionais pelos contratos/SDK publicados.

**Limitação piloto:** a topologia SQLite single-host selecionada retém storage na
substituição de processo executor naquele host. Não oferece disponibilidade
multi-host, WAL em filesystem de rede compartilhado ou resistência à perda do
host/disco. Fronteira segura para restart de processo não prova falha de host.
Troca de worker ainda exige ownership/fencing e contabilidade conservadora de
lifetime físico; lease expirado sozinho não prova que o provider antigo parou.

Réplicas stateless compatíveis atrás de balanceador permanecem o objetivo de
evolução da ADR-0006. Topologia futura precisa preservar acesso à mesma autoridade
operacional e artefatos na troca de executor, com qualificação separada de contrato/
storage/falhas. SQLite é backend limitado do piloto, **não requisito arquitetural
permanente da Toolbox**. Esta ADR não autoriza broker, migração de banco
compartilhado ou implementação de réplicas.

### Emendas propostas para conciliar documentos existentes

A tabela contém redação/disposição proposta **apenas dentro desta ADR**, sujeita a
ratificação humana e revisão dos owners afetados. Constituição e ADR-0006 não são
editadas nem adquirem novo significado por este documento Proposed.

| Alvo | Emenda proposta após aceite | Aplicabilidade |
|---|---|---|
| Toolbox Identity | “Exposição stateless” exclui workflow, planejamento, sessão de agente e decisões semânticas; deployment pode manter persistência operacional limitada independente de executores substituíveis. | Distinção arquitetural, sem transferir autoridade Core. |
| Princípio 2 Toolbox | “Estado de decisão” significa decisão semântica/lógica do agente, não arbitragem operacional de admissão/terminal; estado local do executor continua efêmero e reiniciar executor não apaga registros autoritativos retidos do deployment. | Invariante; durabilidade limitada ao domínio de falha qualificado. |
| Princípio 6 Toolbox | Atribuir admissão/execução/cancelamento/resultado/payload-ref-digest limitados à persistência da autoridade operacional; manter estado de agente no Core, artefatos em seu store e cache/locks separados do outcome autoritativo. | Ownership invariante; backend qualificado separadamente. |
| ADR-0006 mecanismo principal e estado compartilhado | Preservar réplicas stateless/balanceador como objetivo; acrescentar continuidade da autoridade operacional à compatibilidade de artefatos/cache. Registrar piloto SQLite single-host como perfil limitado, não HA multi-host entregue. | Limitação piloto versus objetivo, sem acoplamento permanente a SQLite. |
| ADR-0006 gatilhos de failover secundário | Para operação identificada vinculada, timeout/rede/503/504 ou catálogo compatível não autorizam sozinhos execução em outra autoridade; recuperar por endpoint compatível da autoridade original ou suspender/recusar. | Binding operacional síncrono/assíncrono, sem fallback novo. |

Identificadores/ownership ADR-0019, cancelamento lógico versus publicação física
ADR-0035 e tratamento code-first ADR-0040 permanecem. Cache/artefato não provam
sucesso lógico. Observe continua default de deployment; proposta ou aceite futuro
não ativam o perfil durável ou gate de enforcement de saída.

## Conciliação de cláusulas com ADR-0020

ADR-0020 continua **Aceita**, texto histórico preservado e demais regras vigentes.
Suas anotações citam o futuro marcador `Superseded by ADR-0041` apenas nas cláusulas
afetadas: todo marcador é **condicional, inativo enquanto Proposed**, limitado aos
jobs do perfil piloto aceito/adotado. O aceite ratificará esse mapa, sem substituir
integralmente ADR-0020. Jobs legados/não selecionados mantêm contratos e guardas.

| Cláusula | Escopo afetado na ADR-0020 | Disposição proposta para o piloto |
|---|---|---|
| C01 | Contexto: repetir etapa inacabada é seguro/concluída só desperdício | Idempotência de capability não autoriza reaplicação lógica ou reenvio incerto. |
| C02 | Checkpoints: arquivos por fase e linhas manifest/execution como origem de recuperação | Preservar compatibilidade de arquivo; agregado selecionado é autoritativo numa transação SQL. Media/estado não relacionado permanecem. |
| C03 | Checkpoints: arquivo inutilizável implica falha do job | Recusar reuso inseguro; consultar recuperação compatível do agregado e suspender desconhecido. Não inventar compromisso. |
| C04 | Configuração: refazer fase alterada e posteriores; reuso legado com aviso | Mudança não apaga/reaplica unidade commitada nem opta job antigo pelo piloto. Trabalho novo exige autorização atual. |
| C05 | Payloads: nenhuma segunda representação | Tabelas de domínio no mesmo DB permitidas; sem outra autoridade de correlação ou cópia lógica autoritativa divergente. |
| C06 | Recuperação: startup queued/processing e condições de reenfileirar/falhar | Elegibilidade exige recuperação segura do perfil; entrada na fila não concede execução/compromisso. Preservar idempotência da fila. |
| C07 | Recuperação: cancelamento remove upload/checkpoints | Limpeza obedece retenção por dependências; intenção de cancelar não apaga evidência necessária. |
| C08 | Recuperação: só cancelamento explícito limpa estado | Preservar distinção de shutdown; exclusão exige também disposição segura de retenção coordenada. |
| C09 | Recuperação: progresso do último arquivo e semântica/fail-open inalterados | Restaurar progresso commitado, separar replay de novo consumo condicional e suspender incerteza. Plano válido, dono único de orçamento e espera continuam exigidos. |
| C10 | Entrega: reexecução automática de exportação na retomada | Somente por recuperação autoritativa segura do piloto e contratos externos aplicáveis; publicação/e-mail fora da transação SQL. Limitação de e-mail duplicado permanece. |
| C11 | Recuperação: limpeza terminal/cancelamento e sweep de sete dias | Limpeza limitada por dependências, não prazo de cache arbitrariamente herdado. |
| C12 | Mapeamento journal: reuso junta em vez de repetir provider | Manter única correlação; autoridade/outcome retidos e recuperação conservadora limitam promessa de execução. |
| C13 | Journal: repetição após expiry/exclusão; papel operacional identity-only preservado | Sem ressurreição ou limpeza insegura. Tabelas lógicas no mesmo DB são separadas do journal de correlação existente; Toolbox mantém outcome. |
| C14 | Consequências: restart/último checkpoint e repetição inacabada | Retomar mesmo agregado/operação com segurança; restart não autoriza repetição. |
| C15 | Consequências: sem checkpoint utilizável sempre falha | Recuperação do agregado/suspensão por perfil; sem sucesso histórico fabricado. |
| C16 | Consequências: flag de resume restaura comportamento antigo | Flag pode parar agendamento, não fazer downgrade de perfil ou apagar compromisso. |
| C17 | Consequências: restart Toolbox perde resultado/provider repete | Piloto usa registros operacionais retidos qualificados; autoridade indisponível/expirada é inconclusiva, não permissão de reenvio. |
| C18 | Consequências: exatamente uma tabela e ownership da limpeza | Mesmo history.db pode conter tabelas de domínio; retenção coordenada, sem outro journal/serviço. |

Preservados sem substituição: incidente/data históricos; ports por task e benchmark/
CLI sem task; versão/hash de checkpoint; shutdown não é cancelamento; não repetir
e-mail de confirmação e limites explícitos de entrega/e-mail; ownership do
mapeamento operacional e extensão de cobertura; projeções de arquivo limitadas;
regressões legadas. As suítes continuam necessárias, acrescidas da evidência piloto.
Sem política geral nova de retry/replan do executor ou exactly-once externo.

## Alternativas consideradas e não selecionadas

- Compromisso recuperável dividido entre journal/arquivos: não selecionado para
  agregado mínimo por introduzir cortes ambíguos e prova adicional de reconciliação.
  Arquivos fora do agregado podem permanecer separados.
- Journal/banco lógico separado, broker ou transação distribuída: duplicam
  autoridade ou excedem o piloto limitado.
- ID opaco sem unicidade semântica ou chave só de operação/plano/attempt: não
  impedem duplicação nem distinguem unidades autorizadas.
- Hash como identidade primária: não é a direção escolhida; binding explícito e
  unicidade semântica são necessários independentemente da codificação.
- Backfill automático, downgrade por flag ou tombstone ilimitado: inventam
  evidência, enfraquecem compatibilidade ou violam retenção limitada.

## Consequências, riscos e evidência necessária

O piloto mínimo obtém fronteira transacional lógica; ownership operacional e
 efeitos externos ficam separados. Exige adapter da aplicação, projeções/migração
compatíveis e política explícita de lifecycle/retenção, não implementados aqui.
Contenção SQLite, tamanho de transação, corridas de revisão, colisões semânticas,
restore de snapshot antigo e mistura de perfis exigem limites medidos. WAL/FULL e
SQLite qualificado não provam durabilidade de filesystem/controller, reboot/
power-loss ou HA multi-host.

O aceite da implementação exige: escolhas aprovadas de unicidade/perfil/retenção;
transações reais de decisão/efeito/progresso atômicos e revisão condicional sob
concorrência; replay commitado após avanço de revisão, conflito preservado e
consumos autorizados distintos; falhas antes/durante/depois do commit, ack perdido,
troca de plano/checkpoint, storage indisponível, retenção e restore/rollback
suportados. Evidências independem de flag autodeclarado. Fixture privado não é prova.

#735 registra execução G07/G08 conjunta com Core/SDK/Toolbox/provider/corpus/
contratos/storage compatíveis, recuperação operacional, aplicação lógica e novo
plano válido consequente ou término limitado explícito. Qualificar substituição
de executores e continuidade da autoridade no domínio de falha escolhido.
Reboot/power-loss, arm64 e storage produtivo permanecem não demonstrados até
execução própria; efeitos externos preservam suas garantias separadas.

## Decisões semânticas em aberto

1. **Unicidade semântica do consumo:** trabalho/alvo/obrigação autorizados, efeito
   e revisão relevante que definem a mesma unidade; colisão/conflito, autorização
   de fan-out e guarda que relaciona unidade e ID opaco. Outro ID/plano não é
   outra autorização.
2. **Política de retenção limitada:** dependências/horizontes limitados para decisões,
   correlação/resultados/marcadores, checkpoints e restore; GC seguro e suspensão/
   disposição terminal sem ressurreição. Nenhuma janela numérica ou retenção
   infinita é aprovada aqui.
3. Identidade/versão do perfil, representação mínima/adapter, janela histórica e
   rollback compatíveis; limites/observabilidade de contenção, ambiguidade e
   término; capability/provider/semântica de não reconhecimento e caso complementar.

Owners Core/aplicação, SDK, Toolbox e infraestrutura revisam suas fronteiras.
Architect fornece o parecer arquitetural independente e as recomendações;
os mantenedores decidem e ratificam as cláusulas normativas afetadas pelo processo
de governança aplicável. Decisão e ratificação pertencem exclusivamente aos
mantenedores. Parecer arquitetural, aceite normativo, autorização de implementação
e aceite de release permanecem distintos. #640 fornece evidência técnica e #735
aceite integrado. Status Proposed não autoriza implementação, rollout, merge,
ativação de feature/gate ou declaração de substituição já efetivada.
