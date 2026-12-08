# 0035. O cancelamento consolida um resultado lógico sem desfazer a publicação

Inglês normativo: [English](0035-cancellation-publication-boundary.md).

- **Status:** Aceita
- **Data:** 2026-11-30
- **Componentes:** core, SDK, Toolbox
- **Issues:** [Toolbox #184](https://github.com/A11yDevs/acessilia-toolbox/issues/184), [Core #1003](https://github.com/A11yDevs/acessilia/issues/1003)
- **Emenda:** as garantias de publicação/cancelamento da [ADR-0019](0019-operation-identifiers-and-cancellation.pt-br.md), incluindo as definições dos estados da Toolbox e suas consequências. Identificadores, autenticação e responsabilidade pelos jobs/operações permanecem iguais.

## Contexto

O texto aceito da ADR-0019 diz que resultados cancelados nunca são armazenados
ou cacheados e que o trabalho não interrompível é descartado. Essa garantia
física categórica não se sustenta: gravações de artefatos, gravações de cache e
a transição terminal do registro de operações são ações separadas. Apagar
escritas concluídas pode remover conteúdo compartilhado com outra operação.
A presença de cache tampouco prova o sucesso de uma operação nomeada.

A [Toolbox #203](https://github.com/A11yDevs/acessilia-toolbox/pull/203) foi mesclada
primeiro, em `ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc`. Sua implementação e guia
operacional distinguem o cancelamento lógico da publicação física. Esta ADR
registra a correção sem reescrever a decisão histórica da ADR-0019.

## Decisão

### Transição terminal e retries

A transição sob o lock do registro proprietário da Toolbox decide o resultado
lógico da operação. O término do provider, uma gravação de artefato e o
recebimento da resposta HTTP não são essa fronteira de consolidação. Estas
definições substituem as descrições correspondentes da ADR-0019:

| Estado | Significado |
|---|---|
| `cancel_requested` | Pedido reconhecido; não confirma que a computação parou. |
| `cancelled` | Cancelamento prevaleceu na transição terminal; nenhum resultado de sucesso é retido ou devolvido. |
| `finished` | Sucesso consolidado na transição terminal. |
| `failed` | Falha consolidada na transição terminal sem cancelamento vencedor. |

| Ordem no registro | Resultado terminal |
|---|---|
| Cancelamento prevalece antes de consolidar sucesso ou falha | `cancelled` |
| Sucesso consolidado antes do cancelamento | `finished`; um cancelamento posterior não o altera. |
| Falha consolidada antes do cancelamento | `failed`; um cancelamento posterior não a altera. |

Na **REST**, o cancelamento vencedor retorna `409 operation_cancelled` ao dono
e aos retries equivalentes. Um retry só se junta a esse resultado na réplica
proprietária enquanto a entrada estiver retida e se a identidade completa da
requisição corresponder. Remoção da entrada, reinício e réplicas independentes
ficam fora dessa garantia. Não há promessa de deduplicação distribuída nem de
execução exatamente uma vez. A [ADR-0027](0027-mcp-core-toolbox-contract.pt-br.md),
ainda Proposta, especifica paridade semântica futura sobre MCP; esta ADR não
trata um status HTTP como resultado universal nem afirma que a paridade de
cancelamento MCP já foi implementada.

### Publicação e tempo de vida do worker

Verificações cooperativas antes da publicação, entre artefatos de saída e após
chamadas de artefatos/cache impedem publicações subsequentes ao observar o
cancelamento. Cada chamada ao adaptador é uma fronteira: uma chamada em curso
pode concluir failover interno ou retries condicionais S3 após chegar o pedido.
Uma verificação não elimina a corrida com a próxima escrita, não interrompe um
provider sem suporte e não desfaz uma gravação já iniciada.

Falhas esperadas normalizadas de disponibilidade/timeout verificam novamente o
cancelamento nas fronteiras de publicação. Exceções inesperadas de programação
ou controle preservam o comportamento de erro do executor direto. A arbitragem
do registro descreve transições terminais registradas, não uma conversão
indiscriminada de exceções para todo chamador direto.

Artefatos/valores de cache completos ou em andamento podem permanecer após o
cancelamento lógico. Conteúdo compartilhado não é apagado automaticamente, e
cache válido pode ser reutilizado por outra operação sem transformar a operação
cancelada em sucesso. Nenhum resultado parcial de sucesso é retido para ela.
A proibição anterior de todos os efeitos de armazenamento/cache/publicação é
retirada; impedir a entrega do resultado lógico não significa remover dados
persistidos.

Cancelar não é uma solicitação nem uma garantia de exclusão dos dados.
Retenção, autorização, expiração e coleta são políticas separadas, acompanhadas
na [Toolbox #208](https://github.com/A11yDevs/acessilia-toolbox/issues/208).

O reconhecimento do cancelamento não libera um slot de execução. Trabalho
bloqueante mantém seu slot até o worker terminar; o encerramento da fila aguarda
as operações ativas. Resultados de operação não entregues e objetos físicos
remanescentes são distintos.

### Compatibilidade e limitações dos consumidores

Esta é a correção de uma **garantia comportamental documentada** que não era
implementável, não apenas de um erro de digitação. As versões de capabilities e
schemas permanecem: não mudam identificadores, estados, códigos de erro, campos,
formatos de referência nem contratos das chaves de cache. Não se introduz
transação distribuída, registro durável da Toolbox ou responsabilidade de
runtime nova no Core.

O SDK ainda mapeia `409 operation_cancelled` da REST para `ToolboxError` genérico;
a extração dual pode classificá-lo como falha de provider e chamar o secundário
quando não há marca local de cancelamento do job. A [Core #1003](https://github.com/A11yDevs/acessilia/issues/1003)
acompanha separadamente o cancelamento tipado e a interrupção do fluxo no
consumidor. O serviço já marca o job cancelado antes de enumerar operações
ativas e verifica o cancelamento atomicamente ao registrar novas operações;
essas proteções devem permanecer. Esta decisão não afirma que a correção do
consumidor já foi implementada.

## Consequências

- O guia de integração atual e o guia da Toolbox usam a garantia lógica;
  a ADR-0019 preserva a redação original com referência explícita à emenda.
- A conformidade é verificada pelos testes de injeção de falhas e barreiras HTTP
  da Toolbox: [`test_artifact_publication_cancellation.py`](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/tests/unit/test_artifact_publication_cancellation.py),
  [`test_artifact_persistence.py`](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/tests/integration/test_artifact_persistence.py)
  e testes de conclusão/identidade de operações. O [CI final](https://github.com/A11yDevs/acessilia-toolbox/actions/runs/46340885627)
  passou pelo gate de ausência de skips inesperados, 2.170 testes unitários,
  125 REST/persistência/readiness, 32 Compose e 10 failover/statelessness, além
  da integração HTTP Core/SDK/Toolbox com storage indisponível e do ciclo de
  vida de produção.
- A revisão confere equivalência EN/pt-BR, os testes de links locais e as
  âncoras externas. O [guia mesclado de publicação](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/docs/operation-identity.pt-br.md#artifact-publication-and-cancellation)
  é a evidência histórica; o [guia vigente](https://github.com/A11yDevs/acessilia-toolbox/blob/develop/docs/operation-identity.pt-br.md#artifact-publication-and-cancellation)
  descreve mudanças posteriores. Testes de links relativos não validam âncoras
  externas.
- Core #1003 e Toolbox #208 seguem independentes. Um registro durável de
  operações da Toolbox é distinto do journal de coordenação do Core na
  [ADR-0020](0020-job-resumption-and-operation-journal.pt-br.md)/#407; durabilidade
  isolada não tornaria a publicação atômica nem a execução exatamente uma vez.
  Métricas das janelas de cancelamento e da drenagem de workers pertencem ao
  planejamento mais amplo de observabilidade #385/#370, sem instrumentação nem
  novos serviços nesta alteração documental.
