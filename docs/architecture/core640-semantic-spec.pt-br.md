# Propostas de especificação semântica do consumo lógico (#640)

[English](core640-semantic-spec.md)

**Status: propostas em Draft para decisão dos mantenedores; sem implementação da PL-02.**
Escopo: o agregado mínimo do piloto de decisão lógica, efeito e progresso de
recuperação, conforme a direção D1–D7 fornecida pelo mantenedor. Este documento
detalha a [#640](https://github.com/A11yDevs/acessilia/issues/640), não é uma nova ADR.
A referência arquitetural é a [ADR-0041 em 45e6992a](https://github.com/A11yDevs/acessilia/blob/45e6992a79db3063c864f1c1e18e1fa9522cea67/docs/adr/0041-pilot-logical-commitment.pt-br.md)
([Core #1096](https://github.com/A11yDevs/acessilia/pull/1096)). Seu status é
**Accepted — direção e A01–A05 explicitamente ratificados; pré-requisitos de
implementação permanecem**. O mantenedor ratificou explicitamente D1–D7, a
reconciliação da ADR-0020 limitada por cláusula e A01–A05 em **2026-12-06**,
inclusive single-host por fronteira de persistência de cada componente.

Ratificação e incorporação nas fontes são distintas. O registro de fontes da ADR
pina as seguintes revisões de documentação emendada:

| Emendas ratificadas | Referência de incorporação na fonte |
| --- | --- |
| A01–A03, `A01–A03@1` | [Toolbox #260](https://github.com/A11yDevs/acessilia-toolbox/pull/260), HEAD `79d1518b365c10973ab0675bff1a46ada751b411`: [Constituição EN](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.md) / [PT](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.pt-br.md). |
| A04–A05, ADR-0006 v2 | [Core #1098](https://github.com/A11yDevs/acessilia/pull/1098), HEAD `63d8d3e592f3c6a93e7a4e4aab3ae90db2327443`: [ADR-0006 EN](https://github.com/A11yDevs/acessilia/blob/63d8d3e592f3c6a93e7a4e4aab3ae90db2327443/docs/adr/0006-availability-and-failover.md) / [PT](https://github.com/A11yDevs/acessilia/blob/63d8d3e592f3c6a93e7a4e4aab3ae90db2327443/docs/adr/0006-availability-and-failover.pt-br.md). |

Essas referências estabelecem incorporação nas revisões de fonte citadas, não
merge, deploy ou qualificação de runtime. Esta especificação não edita as fontes
nem a ADR. Ratificação de D1–D7/A01–A05 não resolve S1–S5, não seleciona protocolo
nem autoriza implementação da PL-02.

## 1. Fronteiras fixadas e autoridade de decisão

A direção fornecida fixa uma transação SQLite atômica, pertencente à aplicação,
no `history.db` existente do Core, para o agregado selecionado de decisão/efeito/
progresso. Tabelas de domínio podem representá-lo; o `operation_journal` existente
continua sendo o único journal de correlação operacional do Core. O estado
operacional da Toolbox permanece em seu **banco e autoridade independentes**.
Nenhuma transação abrange os dois stores, o store de artefatos, checkpoints em
arquivo, providers ou publicação externa. SQLite em cada lado é o piloto
limitado a um host, não disponibilidade multi-host nem exigência permanente de
backend da Toolbox. Cada componente tem sua própria fronteira de persistência;
não se exige co-localização Core/Toolbox ou compartilhamento de bancos, volumes
ou autoridades.

O Core possui a política lógica por ports de domínio; a aplicação possui os
adapters de persistência e transação. Este documento não acrescenta assinatura
de port, schema, codificação de chave, migração ou endpoint. Não seleciona Event
Sourcing, segundo journal, RocksDB, PostgreSQL ou infraestrutura adicional.
`PlanningEngine`, `obligations@2.4`, bootstrap, ADR-0016/0019/0026/0035/0036/0040,
as salvaguardas F8/F9, `observe` e o padrão durável off de produção permanecem
inalterados. Em particular, o fim da espera local não é falha terminal, drain
físico ou permissão para novo trabalho.

As seções S1–S5 são **propostas**, inclusive suas regras sugeridas de recusa/
suspensão e alternativas. Os mantenedores escolhem e ratificam após consulta
técnica aos owners e avaliação arquitetural independente. Nenhuma opção é
aprovada por este texto. Aceitação arquitetural, autorização de implementação,
qualificação e decisões de release/gates continuam separadas. A #735 possui o
G07/G08 integrado.

## S1. Proposta de unicidade semântica do consumo autorizado

### S1.1 Equivalência antes da codificação

Regra candidata: duas solicitações se referem à mesma unidade quando reivindicam
o mesmo **slot de efeito lógico autorizado**, na mesma linhagem de workflow/
documento e escopo de acesso, sobre a mesma geração semântica do alvo e entrada/
contexto relevantes, sob contrato de efeito equivalente. A unidade identifica
*o que pode ser aplicado uma vez*, não a entrega que o forneceu. A autorização
deve vincular essa unidade; emitir outro token de autorização não é, por si,
novo trabalho.

O slot de efeito candidato inclui a semântica da atualização/obrigação desejada
e o local do efeito. Duas obrigações ou métodos que aplicariam a mesma atualização
nesse local precisam ser comparados, não separados automaticamente por seus IDs.
Um novo UUID de tarefa, alvo ou workflow copiado também não estabelece, por si,
linhagem distinta ou direito a um segundo efeito. O isolamento de jobs/documentos
realmente independentes ainda exige evidência explícita de ownership e autorização.

Contexto relevante é o subconjunto declarado pelo contrato que muda o significado
do efeito: por exemplo geração da fonte/entrada, conteúdo do alvo, crop ou bindings
de variáveis. A revisão esperada da transação é uma guarda de concorrência; nem
uma revisão irrelevante do manifest nem a revisão produzida pela aplicação deste
próprio efeito cria automaticamente outra unidade. Mudança material pode autorizar
novo trabalho somente por plano válido e nova unidade semântica explicitamente
justificada.

IDs opacos de consumo referenciam unidades e sobrevivem a reentrega, restart e
troca de plano/checkpoint. Plano/step, `attempt_id` HTTP, ID de chamada/operação,
digest de resultado e novo UUID são **discriminadores insuficientes de unicidade**.
Em particular, incluir o digest do resultado no discriminador de equivalência
transformaria resultado conflitante em novo efeito. A correlação operacional e
o envelope original continuam sendo evidências obrigatórias, não a regra de
deduplicação lógica. Uma guarda transacional deve impor o binding do ID e a
unicidade semântica junto à atualização de decisão/efeito/progresso, inclusive
com IDs diferentes concorrentes. Não se propõe tupla/hash serializado, geração
de UUID ou DDL de constraint. Não se introduz UUIDv7, watermark ou inferência
de replay baseada no tempo.

### S1.2 Disposições propostas de replay, colisão e fan-out

| Situação de entrada | Disposição semântica proposta |
| --- | --- |
| Replay autorizado e idêntico de compromisso, inclusive após avanço de revisão | Devolver a decisão registrada antes das verificações de contexto atual para novo consumo; sem incremento de efeito, progresso, objetivo, artefato, orçamento ou liberação de dependente. |
| Mesma unidade, novo ID opaco e evidência equivalente | Resolver para a unidade/decisão existente ou rejeitar o alias; nunca aplicar segundo efeito. A representação do alias continua aberta. |
| Mesmo ID opaco vinculado a outra unidade | Colisão de binding; preservar o estado existente e negar aplicação. |
| Mesma unidade, resultado/outcome, efeito ou binding conflitante | Reportar conflito e preservar qualquer decisão/efeito comprometido; não eliminar o conflito com outro ID, operação ou plano. |
| Tentativa anterior ou reconhecimento da transação ambíguo | Reconciliar a mesma unidade; suspender aceite e trabalho dependente até estabelecer compromisso ou não compromisso com evidência independente. |
| Nova unidade com contexto atual obsoleto ou guarda de revisão esperada não satisfeita | Sem novo efeito; reavaliar autorização/contexto atuais sob a política de planejamento suportada. Isso não permite replan ou reenvio automático. |
| Unidades autorizadas distintas atendidas por uma operação | Permitir somente fan-out válido sob o contrato, mantendo resultado original e binding operacional; provar cada unidade independentemente. |

Validação do envelope e autenticidade, escopo e autorização de acesso à decisão
aplicáveis antecedem o lookup. Replay histórico não concede novo acesso. O contrato
de comparação registrado define evidência idêntica; um adapter não pode apagar
silenciosamente alteração de outcome, entrada, proveniência ou identidade
histórica do contrato. Semânticas de ausência de reconhecimento/provider continuam
sendo uma escolha aprovada separadamente.

**Proposta de fan-out:** avaliar elegibilidade por alvo/efeito autorizado, sem
reescrever o selo original de chamada/alvo/entrada da observação. Envelope vinculado
a um alvo não autoriza retargeting arbitrário. Contrato multialvo ou derivação
explicitamente revisada deve justificar cada consumidor. Progresso parcial deve
preservar quais unidades foram comprometidas; repetir um lote não pode repeti-las.

**Escolhas abertas S1:** (A) unidades por alvo/efeito com progresso comprometido
independentemente, ou (B) grupo autorizado explicitamente indivisível. Grupos
sobrepostos devem compartilhar uma guarda de equivalência para o mesmo efeito
subjacente; mudar agrupamento não pode contornar unicidade. Os mantenedores devem
escolher granularidade, equivalência de aliases de contratos de efeito, regras
de linhagem/geração, projeção de contexto e vocabulário de colisão, inclusive
quando trabalho realmente alterado é distinto. O predicado final aprovado precisa
de exemplos positivos e negativos independentes de sua codificação.

## S2. Proposta de retenção limitada e elegibilidade de recuperação

### S2.1 Horizontes de dependências, não TTL herdado

Propõe-se um grafo documentado de dependências para cada unidade retida: decisão/
efeito/progresso lógicos e evidência de comparação; correlação original do journal;
planos/checkpoints retomáveis e readers compatíveis; outcome/resultado/marker da
Toolbox; bytes/referências de artefatos; e pontos de recuperação suportados de
restore/rollback. Os stores mantêm ownership e limites próprios. Nenhum TTL único
os sincroniza e nenhuma duração numérica é selecionada aqui.

Para cada dependência, os owners devem declarar horizonte necessário, condições
de admissão e retomada, sinal de expiração, escopo máximo retido e disposição
quando ela não puder ser fornecida. Distinguir ao menos: horizonte autorizado
de reentrega/replay, elegibilidade de novo consumo/restart, janela de compatibilidade
histórica/rollback, disponibilidade de artefato e obrigações de vida física
operacional. Replay de decisão lógica já materializada pode exigir menos evidência
que nova aplicação, mas esse conjunto reduzido também precisa de aprovação.

**Escolhas abertas S2:** (A) uma janela limitada de recuperação suportada com todas
as dependências garantidas e recusa antecipada de trabalho que não caiba; ou
(B) janelas limitadas por dependência, com elegibilidade mais restrita por ação.
Ambas exigem orçamentos/limites explícitos e disposição para expiração ou incerteza
prolongada. Medições de infraestrutura e garantias dos owners devem justificar
os limites escolhidos; prazo herdado de cache não os justifica. A admissão não
pode prometer recuperabilidade além da evidência efetivamente retível.

### S2.2 Propostas de elegibilidade, GC e comportamento após expiração

| Estado/ação | Condição ou disposição proposta |
| --- | --- |
| Retomada/nova aplicação | Perfil registrado, autorização e todas as dependências dessa ação suportados e disponíveis; incerteza suspende a ação. |
| Replay sem nova aplicação | Decisão retida e evidência mínima de replay aprovada suficientes no escopo histórico autorizado; revisão atual sozinha não o rejeita. |
| Candidato a GC lógico | Nenhuma ação dependente viva exige o fato, ou essas ações têm disposição explícita de retirada aprovada; elegibilidade de GC é verificada contra admissão/retomada/compromisso concorrentes. |
| Troca de checkpoint/plano ou job terminal/cancelado | Insuficiente, por si, para apagar decisões, correlação, entradas ou evidência de recuperação. Cancelamento não é consentimento de exclusão. |
| Decisão, correlação, resultado ou artefato ausente/expirado | Não prova não compromisso histórico nem elegibilidade de novo trabalho; recusar a ação não suportada ou persistir a disposição aprovada de suspensão/terminalidade. |
| Horizonte de evidência necessária excedido | Encerrar explicitamente a ação suportada de recuperação/replay; sem ressurreição silenciosa, novo UUID/POST automático, ausência fabricada ou promessa indefinida de reter tudo. |

GC deve preservar um agregado coerente e referências de dependências no ponto
de recuperação declarado. Propõe-se corrida de GC contra retomada, entrega tardia
e commit transacional como oráculo obrigatório. Readers devem distinguir trabalho
retirado com segurança, histórico não suportado e estado desconhecido; este texto
não escolhe layout de tombstone nem registro permanente de deduplicação. Uma
unidade antiga não se torna elegível simplesmente por ser apresentada com IDs
novos depois que sua evidência expira. Qualquer trabalho independente posterior
precisa de semântica comprovadamente distinta e nova autorização válida.

Limitação e incerteza precisam ser resolvidas juntas: parar de admitir trabalho
dependente, suspender ou retirar ações não suportadas pela política aprovada,
em vez de prolongar silenciosamente todos os registros. O owner operacional deve
resolver separadamente o risco de execução física conforme DO-03; apagar estado
lógico, terminar job, reconhecer cancelamento, expirar lease, fazer GC ou atingir
horizonte de retenção **não prova drain físico nem libera capacidade física**.
Nenhuma política de retenção lógica sobrepõe essa contabilização ou autoriza
execução substituta enquanto a original puder continuar ativa.

## S3. Proposta de perfil de adoção, representação e compatibilidade

Propõe-se identidade e versão explícitas e imutáveis do perfil de adoção/
persistência registradas para cada **novo job opt-in**. São distintas de
`obligations@2.4`, contrato de observação, perfil operacional da Toolbox, versão
de schema de banco e release da aplicação. Nome/versão concretos e intervalo de
compatibilidade continuam abertos. Restarts, configuração alterada ou troca de
flag não podem promover, rebaixar ou apagar o perfil registrado. Sem backfill a
partir de checkpoints ou HTTP bem-sucedido.

**Representação lógica mínima candidata (conceitos, não colunas):**

- identidades e versões originais de perfil/representação/contrato/validator;
- escopo autorizado e evidência de unidade/equivalência semântica, identidade
  opaca e binding de alvo/efeito/entrada/contexto;
- correlação original de task/call/operação/comando/autoridade e evidência do
  outcome efetivo: valores lógicos/metadados vinculados ao contrato e referências,
  digests/proveniência disponíveis, não bytes binários copiados ou todo o payload do resultado;
- decisão comprometida, efeito lógico autorizado, revisão esperada/comprometida
  e progresso durável necessário para reconstruir o mesmo efeito;
- contexto retido de autorização/plano/step, comparação e disposição de
  elegibilidade aplicáveis e fatos de dependência/retenção para recuperação suportada.

Estado/revisões lógicos atuais podem avançar por transições autorizadas;
decisões comprometidas e fatos de efeito/progresso permanecem imutáveis durante
sua retenção limitada. Bindings estáveis de identidade não podem ser reatribuídos
por planos mutáveis. Artefatos imutáveis referenciados mantêm owner e limites de
disponibilidade. Representar apenas o agregado lógico selecionado, não o manifest
inteiro ou cada resultado operacional. Checkpoints em arquivo são projeções compatíveis, não outra
autoridade de compromisso. O estado lógico pode descrever *observação incerta de
uma transação*, sem inventar linhas SQL parcialmente comprometidas. A evidência
mínima exata para cada ação suportada continua sendo uma decisão.

Readers/adapters devem preservar valores/hashes históricos e identidades de
origem, conforme #908, validar o perfil registrado antes do uso e recusar dados
não suportados ou ambíguos antes de escrever. Projeção de leitura não é migração
ou novo compromisso. Qualquer migração exige evidência aprovada separadamente
de ausência de perda, rollback e retenção; flag de implantação não é adapter.
O port de domínio precisa de semântica de compromisso condicional/lookup do
agregado independente de SQLite; este texto não acrescenta API ou segunda abstração
de persistência.

### Matriz proposta de rollback (requisitos, não suporte implementado)

| Job/store registrado | Reader/binário de destino | Admissibilidade proposta |
| --- | --- | --- |
| Job legado, storage compatível inalterado | Reader legado qualificado ou novo reader consciente do legado | Preservar identidade histórica e comportamento F8/F9 existente; sem compromisso inventado. |
| Job piloto, mesmo perfil/representação | Reader piloto compatível qualificado | Retomar somente com dependências retidas e semânticas condicionais/de replay acima. |
| Job piloto, reader de representação anterior explicitamente suportada | Caminho de adapter qualificado | Permitido somente após demonstrar round-trip/ausência de perda e comportamento de escrita/rollback; caso contrário recusar/suspender. |
| Job piloto, binário legado/desconhecido | Reader incapaz de compreender compromissos | Não encaminhar para retomada ou escritas; flag off é insuficiente. A compatibilidade de implantação deve impedir acesso inseguro. |
| Job legado solicitado como piloto | Qualquer reader | Sem upgrade/backfill automático; qualquer migração futura é decisão separada. |
| Perfis mistos no mesmo `history.db` | Binário anterior ou rollback de schema | Exige qualificação de compatibilidade de leitura/escrita de todo o store, não apenas roteamento de job; caso contrário parar acesso incompatível. |
| Perfil desabilitado para jobs futuros | Reader compatível para jobs piloto existentes | Manter os jobs registrados recuperáveis ou explicitamente suspensos; não reinterpretá-los como legados. |

**Escolhas abertas S3:** identidade/versão de perfil, representação mínima, janela
histórica suportada, adapters somente de leitura versus leitura/escrita,
compatibilidade de todo o store/schema e matriz exata de rollback. Nenhuma
combinação é certificada aqui.

## S4. Proposta de domínio de restore e regra do snapshot antigo

O suporte inicial candidato limita-se a aquisição e restore qualificados e
consistentes com WAL do agregado do Core em ponto de recuperação declarado,
compatível com seu perfil registrado e dependências retidas, no piloto single-host.
Aquisição com escritas concorrentes, consistência da reconstrução, binding
operacional, disponibilidade de artefato e compatibilidade binário/schema/perfil
são **provas separadas**. Copiar `history.db` sem os commits necessários do WAL
não é snapshot qualificado. Stores separados de Core e Toolbox precisam de
evidência compatível para as ações retomadas; não há alegação de snapshot atômico
entre stores.

Snapshot antigo internamente consistente prova apenas seu ponto de recuperação
declarado. **Não prova ausência de compromissos lógicos posteriores**, publicações
externas posteriores ou execuções ainda ativas. Uma avaliação proposta de restore
deve isolar escritas/retomada normais e inventariar possível trabalho posterior
ao snapshot. Replay conhecido no snapshot pode ser considerado apenas no escopo
aprovado após reconciliação; unidades ausentes não podem ser tratadas como não
comprometidas porque o snapshot não as contém. Se não for possível estabelecer
ausência de compromissos posteriores, recusar/suspender o trabalho afetado em vez
de reaplicar ou reenviar. Não expor stores restaurados divergentes como a mesma
autoridade ativa. Nova autoridade ou UUID não elimina ambiguidade.

**Escolhas abertas S4:** quais pontos de recuperação são suportados, como admissão/
escritas são pausadas ou isoladas durante avaliação e qual evidência reconcilia
atividade posterior ao snapshot sem outro journal ou infraestrutura. Se as fontes
retidas existentes não a fornecerem, retomada de snapshot antigo continua não
suportada. Perda de host/disco, durabilidade contra falta de energia, failover
entre hosts, disaster recovery, RPO/RTO e viagem arbitrária no tempo **não são
prometidos**. Exigem qualificação autorizada e medida separadamente; SQLite/WAL/
FULL por si não basta.

## S5. Proposta de fronteira de artefatos e evidência de disponibilidade

Bytes permanecem no store de artefatos do seu owner; o agregado lógico retém
somente dados lógicos e metadados/bindings necessários (como owner/referência,
tipo de mídia, tamanho, digest e proveniência quando efetivamente disponíveis).
Digest identifica conteúdo esperado; referência o nomeia. Nenhum prova que bytes
existam, possam ser obtidos sob autorização atual, não estejam expirados ou sejam
duráveis no domínio de falha testado. Não inferir outcome da presença de cache/
artefato nem tornar artefato copiado uma autoridade concorrente de resultado.

Nova aplicação/reconstrução que necessita de bytes deve verificar obtenção,
autorização, integridade e adequação ao contrato na fronteira suportada. Bytes
indisponíveis causam recusa/suspensão explícita aprovada; sem recomputação local,
reenvio ao provider ou efeito alegado somente por metadados. Replay histórico
autorizado que precise apenas de evidência lógica retida não precisa republicar
ou buscar artefatos, sujeito ao contrato mínimo de replay aprovado. Publicação
externa de artefatos/email permanece fora da transação SQL e mantém garantias
próprias de ciclo de vida, idempotência, cancelamento e retenção (ADR-0035).

**Escolhas abertas S5:** quais efeitos precisam de bytes versus valores lógicos
em cada ação, metadados/evidência de disponibilidade mínimos retidos, coordenação
de retenção de artefatos e reconciliação de publicação externa. Não se seleciona
layout de BLOB, workflow totalmente por referência ou garantia atômica SQL+artefato.

## 2. Oráculos independentes e evidência necessária

O [corpus privado da PL-02](core640-pl02-oracles.pt-br.md) e o
[contrato de observação correlacionada](correlated-observation-contract.pt-br.md)
são entradas, não prova de protocolo de produção. Estender a especificação com
fixtures versionadas somente após aprovação das escolhas semânticas; aliases de
consumo continuam rótulos opacos de cenário. Os readers de observação existentes
e a entrega da #639 preservam o binding original, mas não fornecem autoridade
de compromisso lógico.

| Família de oráculo | Distinção/evidência independente necessária |
| --- | --- |
| O1 — Equivalência e anticontorno | Mesma unidade com UUID/task/call/operação/plano/agrupamento alterado versus linhagem/alvo/contexto autorizado realmente distinto; outcomes conflitantes não podem escapar da guarda. |
| O2 — Replay/conflito/concorrência | Replay tardio autorizado após avanço de revisão; colisão de mesmo ID; entregas simultâneas com IDs diferentes para mesma unidade; fan-out distinto e grupos sobrepostos. Observar sobreposição real e uma aplicação semântica autorizada, sem incrementos duplicados de efeito/progresso/objetivo/orçamento/publicação/liberação de dependente; predefinir os deltas esperados, inclusive zero quando inaplicável. |
| O3 — Transação condicional e falha | Falhar antes/durante/após commit, perder reconhecimento, trocar plano/checkpoint, reiniciar em novo processo; observar independentemente tudo-ou-nada de decisão/efeito/progresso, corridas de revisão esperada, correlação estável e dependentes bloqueados durante incerteza. |
| O4 — Retenção/GC | Cada dependência expira primeiro; GC/retomada/entrega tardia concorrentes; retirada segura versus desconhecido; admissão/storage limitados; sem novo UUID/POST, ressurreição, ausência falsa ou liberação DO-03 por limpeza lógica. |
| O5 — Perfil/rollback | Fixtures históricas reais, valores/hashes inalterados, readers de store misto, versão desconhecida, troca de flags e cada transição suportada de adapter de leitura/escrita; rejeitar combinações não suportadas antes da mutação. |
| O6 — Restore | Aquisição com escrita concorrente/WAL preservando commits retidos; dependências compatíveis e ausentes; snapshot anterior a compromisso posterior conhecido; recusa de autoridade divergente; nunca inferir não compromisso de ausência no snapshot. |
| O7 — Artefatos | Referência disponível com bytes correspondentes; bytes ausentes/expirados/não autorizados/corrompidos apesar de referência/digest; replay só de metadados versus novo efeito dependente de bytes; falha de publicação externa fora do SQL. |

Registrar SHAs exatos de Core/SDK/Toolbox, perfis/contratos/validators, hashes de
backend/domínio e descrição, bindings de manifest/plano, outcomes efetivos e
operação/autoridade original, alvo/contexto, PIDs, fronteiras de transação/failpoint,
pontos de recuperação de retenção/restore, autorização e disponibilidade de artefatos.
Contadores e evidências de efeito devem vir de estado inspecionado independentemente,
não da mesma flag de sucesso ou helper que produz a decisão. Distinguir tentativas
HTTP, execuções de provider, reentregas, aplicações lógicas e criação de planos.
`operation.finished`, HTTP 200 e sucesso de fixture sintética não provam efeito
lógico comprometido ou G07/G08. Drain físico possui oráculo próprio.

## 3. Aceite e decisões ainda abertas

**Aceite desta especificação:** os mantenedores dispõem explicitamente sobre S1–S5
(opções, alternativas rejeitadas e itens não resolvidos), documentam consistência
com a direção ratificada da ADR-0041/escopo limitado da ADR-0020 e obtêm consulta
aos owners de Core/aplicação, SDK, Toolbox e storage, além de avaliação arquitetural
independente. A ratificação de D1–D7/A01–A05 está registrada acima, não é escolha
semântica aberta. Cada regra escolhida deve ter exemplos positivos, negativos,
concorrentes e de expiração/restore; EN/PT devem concordar. Nenhuma escolha não resolvida vira padrão por
meio deste documento.

**Antes de qualquer autorização de implementação afetada:** os mantenedores
devem aprovar predicado de equivalência semântica e granularidade de fan-out;
horizontes de dependência e disposição pós-expiração; matriz perfil/representação/
reader/rollback; domínio de restore; e evidência de artefatos. A01–A05 já
ratificados não resolvem esses pré-requisitos nem concedem autorização de
implementação. Nenhuma escolha semântica não resolvida é padrão implícito de
implementação.

**Aceite posterior de implementação:** qualificar O1–O7 contra a transação/adapter
real e fixtures históricas retidas, preservando ports de domínio e bancos
independentes. Limitar contenção, tamanho de transação, resolução de incerteza,
admissão e storage com limites medidos e justificados. Aprovar provider/corpus
representativo e caso complementar de replan decorrente de consequência
separadamente. Fixtures privadas e este PR docs-only não satisfazem esses requisitos.

**Ainda abertos:** todas as escolhas concretas S1–S5 acima, limites numéricos,
codificação de chave/registro/API, estratégia de migração, combinações suportadas
de binário/schema/versão, ferramentas e implementação de backup e a matriz final
de qualificação #640/#735. Esta especificação não autoriza implementação da PL-02,
ativação, merge, deploy ou declaração de gates.
