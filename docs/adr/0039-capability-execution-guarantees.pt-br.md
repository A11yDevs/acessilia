# 0039. Garantias de execução das capacidades e correções compatíveis de metadados

O texto normativo está em **inglês**: [English](0039-capability-execution-guarantees.md).

- **Status:** Accepted
- **Data:** 2026-11-30
- **Componentes:** core, SDK, Toolbox
- **Issues:** [acessilia-toolbox#197](https://github.com/A11yDevs/acessilia-toolbox/issues/197)
- **Implementação:** [PR #220 da Toolbox](https://github.com/A11yDevs/acessilia-toolbox/pull/220)
- **Baseado em:** [ADR-0004](0004-single-source-of-truth-for-contracts.pt-br.md), [ADR-0006](0006-availability-and-failover.pt-br.md), [ADR-0019](0019-operation-identifiers-and-cancellation.pt-br.md)

## Contexto

A Toolbox publica flags distintos para determinismo, idempotência e permissão
de cache. A síntese neural de voz não garante reprodução geral da saída.
Consultas de dataset aceitam branches ou revisões padrão móveis; a mesma
consulta pode observar contagens, metadados ou bytes diferentes. Mesmo assim,
alguns manifestos v1 anunciavam determinismo, e `dataset.get_item` permitia
reuso indefinido pelo executor. Reuso por TTL no adapter não transforma estado
remoto mutável em entrada determinística.

A política de retry/failover do SDK consome `idempotent`. Sua projeção do
catálogo e a verificação de disponibilidade do planejamento no Core usam
versões e vínculos de providers, sem consumir os flags de determinismo/cache
alterados. O campo `cacheable` do resultado processado pelo Core é uma política
distinta, não a permissão de cache do manifesto da Toolbox. Aprovar somente a
checagem de idempotência não prova a precisão de todos os metadados publicados.

## Decisão

1. A Toolbox é dona das garantias publicadas. Cada flag deve valer para todas
   as implementações e entradas aceitas; um ambiente preferido ou uma entrada
   imutável opcional não fortalece a promessa da capacidade inteira.
   Determinismo da saída, efeitos repetidos e permissão para reusar sucesso
   são distintos. Core/SDK continuam donos da recuperação; publicar um flag
   não implementa deduplicação nem execução exatamente uma vez.
2. Corrigir as seguintes triplas v1 `(deterministic, idempotent, cacheable)`:

   | Capacidade | Flags corrigidos |
   |---|---|
   | `audio.synthesize@1` | `(false, true, true)` |
   | `dataset.get_item@1` | `(false, true, false)` |
   | `dataset.list_splits@1` | `(false, true, false)` |
   | `dataset.list_items@1` | `(false, true, false)` |
   | `dataset.get_artifact@1` | `(false, true, false)` |

   `dataset.list` e `dataset.describe` mantêm `(true, true, false)`: ambos os
   providers derivam essas respostas das definições locais inalteradas, não do
   estado remoto. Armazenamento/leitura por conteúdo mantêm `(true, true, false)`;
   identidade por conteúdo não elimina a necessidade de acessar o armazenamento.
3. `cacheable` governa apenas o cache do executor da Toolbox. `no_cache` ignora
   suas leituras, mas sucessos cacheáveis continuam sendo gravados. Os TTLs de
   metadados/espelhamento do adapter e os caches remotos são separados.
   Desabilitar reuso no executor não força uma resposta de rede sem cache nem
   cria um snapshot consistente entre consultas a uma revisão móvel. Mantêm-se
   as políticas atuais de cinco minutos para metadados e sete dias para
   espelhamento opcional. `get_item` não tem cache de metadados no adapter.
4. Tratar como correções v1 compatíveis para os consumidores atuais: não mudam
   formatos de entrada/saída, entradas aceitas, vínculos ou idempotência; os
   flags passam a descrever honestamente as implementações existentes. É uma
   mudança pública de metadados, sem afirmar que garantias mais fracas sejam
   inofensivas. Remover reuso pode aumentar latência/trabalho remoto; clientes
   que exigem a promessa anterior devem migrar para um contrato que a imponha
   explicitamente antes de depender dela. Um flag antigo não torna saída neural
   ou branch móvel reproduzível. Exigir somente revisões imutáveis ou maior
   reprodução precisa de versão e decisão de migração próprias; nada disso é
   imposto às entradas v1 existentes aqui.
5. Publicar a concordância YAML/contrato estático/REST/MCP na Toolbox e atualizar
   os fixtures consumidores byte a byte por `capture_toolbox_contract.py --ref`
   usando um SHA final imutável da Toolbox, incluindo schemas e hashes. O PR
   consumidor complementar pode capturar a branch revisada antes do merge;
   os arquivos públicos nesse SHA continuam sendo sua proveniência. Se mudarem,
   recapturar antes da integração. Os responsáveis revisam os dois PRs juntos
   antes da release. Manter a seleção atual de branch/ref no CI. Não ampliar
   o checker com requisitos de determinismo/cacheabilidade não utilizados.

## Consequências

- Os testes de publicação da Toolbox fixam as triplas corrigidas. Regressões
  com providers reais e HTTP simulado exercitam revisões móveis/padrão após
  expiração de metadados e de espelhamento, separadas do cache do executor.
- Regressões consumidoras verificam o snapshot atualizado e a independência
  da elegibilidade do catálogo e de retries idempotentes de dataset em relação
  ao determinismo/cache da saída. Mantêm-se recusas de retry não idempotente.
- Registro do SDK, planejador, schemas de resultado e algoritmo de recuperação
  não mudam. Uma política futura que consumir esses flags deve trazer suas
  próprias verificações de contrato e migração.
- Referências imutáveis de Dataset continuam em [Toolbox #141/PR #155](https://github.com/A11yDevs/acessilia-toolbox/pull/155).
  A paridade completa de transporte/erros MCP continua proposta na [ADR-0027](0027-mcp-core-toolbox-contract.pt-br.md).
