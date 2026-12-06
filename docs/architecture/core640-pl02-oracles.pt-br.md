# Oráculos independentes de compromisso PL-02 (#640)

[English](core640-pl02-oracles.md)

Status: artefatos privados sintéticos de teste/spec, na base Core
`0b6351dd5fbf81384816a1209c44f64b36771d70` após #1091. Protocolo de compromisso,
chave de consumo lógico, formato, store e adapter de recuperação permanecem
**UNDECIDED**. Não se implementa compromisso, journal ou dispatcher.

## Fronteira observável e independência

O corpus versionado em `libs/core/tests/fixtures/core640-pl02/v1` congela decisões,
efeitos semânticos, progresso e contagens esperados independentemente, além de
exemplos de projeções observáveis. O helper privado `pl02_oracle_support.py`
apenas avalia snapshots fornecidos; não produz decisão nem altera estado.
Exemplos positivos são entradas sintéticas. Snapshots deliberadamente inválidos
verificam a recusa de violações; passar nesses exemplos não prova que produção
consiga gerar a evidência.

Alias de consumo identifica um participante do cenário, não uma chave de
produção, UUID, slot, receita de hash ou schema de registro. O adapter futuro
#640 deverá mapear trabalho lógico autorizado a esses aliases e demonstrar a
distinção entre dois consumos autorizados. O caso com dois alvos combate dedupe
global por operation_id; não autoriza reuso arbitrário entre alvos. Ambos recebem
o envelope operacional original, sem reescrever seu alvo/seal ou criar outro slot.

`decision`, `effect` e `progress` são projeções semânticas independentes, não três
linhas obrigatórias de banco nem ordem de escrita. O protocolo pode ser atômico
ou recuperável. Na incerteza, facetas visíveis devem corresponder ao resultado
autorizado e aceite/dependentes ficam bloqueados. `committed` exige todas as
facetas e contagens; `not_committed` exige evidência de ausência de efeitos;
`uncertain` é suspensão segura, não recuperação completa. Ack falho isolado não
prova compromisso nem ausência.

Contagens observam aplicações de efeito, avanços de progresso, metas, artefatos,
orçamento e liberação de dependentes relativos ao baseline anterior ao consumo.
Não contam writes SQL, chamadas de handler ou attempts HTTP e não escolhem uma
política de orçamento. Valores do fixture são parâmetros sintéticos; o adapter
real deverá justificar os pontos de cobrança/baselines independentemente, sem
usar o flag de sucesso da própria implementação como oráculo.

## Catálogo de cenários

| Cenário | Oráculo independente |
| --- | --- |
| Replay commitado | Mesma decisão, efeito/progresso/contagens estáveis, mesmo após avanço da revisão atual. |
| Resultado conflitante | Recusa sem substituir decisão, conteúdo ou progresso anteriores. |
| Entregas concorrentes | Overlap observado independentemente, uma aplicação semântica e decisões equivalentes para ambas, sem escolher vencedor/lock/vocabulário de resposta. |
| Dois consumos autorizados | Mesma operação original atende a dois efeitos lógicos autorizados; dedupe por operação não apaga um deles. |
| Falha antes do compromisso | Ausência demonstrada nessa fronteira e retomada do mesmo trabalho autorizado. |
| Falha durante decisão/efeito/progresso | Parcialidade fica incerta sem ack/dependentes; reconciliação completa o mesmo efeito. |
| Interrupção atômica | Não se exige visibilidade parcial; incerteza pode preceder compromisso completo. |
| Ack perdido | Compromisso observado persiste; replay não repete efeito, orçamento ou progresso. |
| Troca de checkpoint | Novo checkpoint não apaga trabalho commitado nem cria efeito novo. |
| Troca de plano | Plano/step substitutos são contexto, não novo consumo. |
| Prova independente de não compromisso | Evidência de ausência, sem sucesso falso nem nova execução remota implícita. |
| Incerteza persistente | Suspensão sem aceite/dependentes; demonstra segurança, não resolução ou liveness. |

São quatorze casos, pois interrupções em decisão/efeito/progresso são separadas.
Os testes recusam efeitos/metas/artefatos/orçamento duplicados, conteúdo errado,
compromisso incompleto, ausência falsa, outra autoridade/operação, nova execução
remota apresentada como recuperação, overlap ausente e conflito disfarçado de replay.

## Observações correlacionadas e interface #639

O corpus consome `read_correlated_observation`, `compare_result_deliveries` e
`validate_new_consumption_binding` da API integrada `acessilia_core.observations`.
Os envelopes original/replay/conflito são entradas `correlated-observation:1.0.0`
com origem de fixture fixada, não checkpoints históricos nem respostas de provider.

Autenticidade e autorização precedem a consulta da decisão. Replay idêntico de
decisão autorizada já commitada não pode ser rejeitado só por avanço da revisão
atual. Validação contextual atual vale para novo consumo após essa consulta.
Task/operação/authority e binding original imutável continuam exigidos na
entrega. Novo attempt HTTP ou plano substituto não mudam o resultado original.

A superfície #639 publicada pelo Coordinator na candidata PR #1092 foi lida
em `cdddfd97ca7df2384cc0eb37c9f0cb4f08da5714`:

- `operation_call_binding(CallBinding)` retorna slot/seal do journal operacional,
  não a identidade de consumo lógico.
- `deliver_operation_outcome(...)` associa dados de outcome observados à
  correlação original do journal.
- `deliver_correlated_observation(...)` valida envelope e task/slot/operação/
  autoridade/seal originais, sem checar revisão atual ou aplicar efeito lógico.

São funções de entrega/validação, não de compromisso. Não se importam arquivos
de worktree não mergeado nesta PR. O adapter futuro autorizado consumirá revisões
integradas compatíveis e preservará ingresso/attempt/resultado bruto. Testes
síncronos W4 usam SDK/journal reais com double HTTP retido e não substituem
Toolbox HTTP/providers reais para G07/G08. Nenhum arquivo W4, contrato de
observação compartilhado, port, registry ou journal é alterado.

## Evidência de execução futura, sem adapter implementado

Para cada checkpoint, preservar evidência bruta e projetar independentemente:

- SHAs/contratos exatos, envelope original, task/call/operação/authority e conteúdo
  recebido, distinguindo retry HTTP, execução remota e reentrega;
- autorização lógica por alias, contexto quando aplicável, decisão registrada e
  efeito/progresso observados independentemente no alvo;
- contagens semânticas, decisão retornada e dependentes liberados, com PIDs,
  fronteiras de persistência e identidade de checkpoint/plano;
- overlap real anterior à resolução ou fronteira real de crash/falha, inspeção
  independente e recuperação em processo novo. Booleano sintético ou sequência
  serial não prova concorrência.

Snapshots/contadores não podem sair do mesmo caminho que está sendo aceito.
Checkpoint restaurado ou flag `committed` autodeclarado não prova efeito.
Não compromisso requer a prova do protocolo escolhido. Compensação,
visibilidade parcial, identidade estável e reconciliação exigem decisão do owner
e adapter explícito; o corpus não faz essas escolhas.

Compromisso/store real, injeção de falhas, threads/crashes, persistência,
providers e integração dependem de implementação/autorização futuras #640.
Testes pesados, se autorizados separadamente, passam por `test-heavy`, um por
vez, com até dois workers locais. Nesta PR só se executam testes unitários sintéticos.

## Versões, decisões abertas e limites

Preservar v1 e sua origem. Mudança de regras/projeções semânticas ou interpretação
específica exige fixtures revisados/versionados e adapter com proveniência.
Não transformar fixtures #1089/#1091 em suposta evidência histórica de produção.

Ficam abertos: chave/colisões de consumo; representação e protocolo atômico/
recuperável de decisão/efeito/progresso; store/cortes de recuperação; autorização
de consumos distintos; política de orçamento/metas/artefatos; barreiras e
observadores reais; transição/rollback de plano/checkpoint; limites de resolução/
retenção; integração #639/#640 e G07/G08 reais. Não executar o helper sob
Python otimizado que desabilita asserts: são helpers exclusivos de pytest.

SQLite-first e journal operacional existente preservados. Sem journal paralelo,
UUIDv7, watermark, retenção ilimitada, ativação de default, ratificação de ADR ou
alteração de gate. Observe e durável off permanecem. CI verde qualifica o corpus
privado de oráculos/spec, não compromisso lógico, durabilidade ou release.
