# Contrato de observação correlacionada para PL-02 (#632)

[English](correlated-observation-contract.md)

Status: fronteira candidata `correlated-observation:1.0.0` e `1.1.0`
([versões](#versões-do-envelope)), aditiva e de
ownership do Core sob #632. Não altera endpoint Toolbox, contrato operacional
wire, schemas históricos de manifesto/plano/checkpoint nem status de ADR.
O primeiro recorte consome o caminho síncrono ou de resultado retido existente
de `math.recognize@1`.

## Versões do envelope

| Envelope | Capacidade | Contrato de um resultado | Validador (versão `1`) |
| --- | --- | --- | --- |
| `1.0.0` | resultados somente de `math.recognize@1` | `urn:a11y-devs:schema:latex:1.0.0`, versão `1.0.0` | `acessilia_sdk.toolbox.results.LatexResult` |
| `1.1.0` | somente `math.recognize@2`, em todo desfecho | `urn:a11y-devs:schema:math-recognition-result:2.0.0`, versão `2.0.0` | `acessilia_sdk.toolbox.clients.math.recognition_payload` |

A identidade do contrato da `1.1.0` é o `$id` que a Toolbox publica para
`artifact/math-recognition-result@2`. O leitor recusa qualquer outra combinação
de envelope, versão da capacidade e contrato, também em resultado somente por
referência, e `compare_result_deliveries` também a recusa. As duas versões nunca
descrevem a mesma entrega. A `1.0.0` mantém schema, fixtures e hashes, e seus
desfechos sem resultado continuam legíveis para qualquer capacidade. O produtor
usa a `1.1.0` em todo desfecho de `math.recognize@2`.

## Ownership e validação

A fonte de verdade é `acessilia_core.observations.models`; a publicação gerada
fica em `schemas/correlated_observation.schema.json` (`1.0.0`) e
`schemas/correlated_observation.v1.1.schema.json` (`1.1.0`), em JSON Schema 2020-12.
Use `python scripts/generate_observation_schema.py` para gerar e `--check` para
verificar sincronismo. `$schema` e `schema_version` são explícitos e obrigatórios;
identidade ausente ou incompatível é recusada, sem inferência pelo formato.

Use `read_correlated_observation(payload)` como leitor completo da fronteira.
O JSON Schema isolado valida a estrutura do envelope; não executa o leitor de
payload, a igualdade de referências nem a validação contextual/de autoridade.
Construção direta do modelo também não substitui essas verificações.

Na `1.0.0`, o seletor vincula explicitamente `urn:a11y-devs:schema:latex:1.0.0`, versão
`1.0.0`, a `acessilia_sdk.toolbox.results.LatexResult`, versão de validador `1`,
para `math.recognize@1`. Essa versão identifica a regra local de seleção, não
a release instalada do pacote SDK. Os leitores existentes do SDK são
reutilizados, sem alterar sua implementação ou geradores. Extensões de payload
preservam a política existente de compatibilidade do leitor SDK e são mantidas.
O envelope Core e seus bindings/evidências tipados são fechados. Campos extras
do envelope, seletores incompatíveis, coerções inseguras, valores não JSON/não
finitos e evidências contraditórias são recusados.

| Campo | Origem e significado |
| --- | --- |
| `task_id` | Escopo fornecido pelo Core; não exige novo eco de task do servidor. |
| `call` | Core fornece `call_id` estável, alvo, identidade/revisão de manifesto, fingerprints de contexto/input relevantes, capability ID/versão e fingerprint imutável do comando. O leitor não gera esses valores. |
| `operation` | Binding original de operação/autoridade do journal existente, perfil negociado opcional e `attempt_id` HTTP apenas diagnóstico. Autoridade esperada não é inventada como eco observado. |
| `outcome` | `result`, `failure`, `cancelled` ou `inconclusive`, com código/evidência/proveniência disponíveis. São categorias de entrega Core, não novos estados Toolbox. |
| `outcome.contract` | Identidades/versões explícitas do contrato de payload e validador suportados. |
| `outcome.payload/reference/digest/provenance` | Somente conteúdo/metadados recebidos, preservando ausência. O leitor existente valida a referência; artifact ID/digest e digest externo fornecido devem concordar. Não busca nem hasheia bytes. Resultado somente por referência ainda requer recuperação/validação de conteúdo antes da aceitação lógica. |
| `outcome.evidence` | State/terminal/execução física/eco de autoridade efetivamente observados; ausência não vira default ou prova de autenticidade. |
| `plan_binding` | Contexto opcional de plano/step; não é chave de consumo/dedupe nem substitui validação completa do plano. |

`operation_wait_timeout`, `operation_result_expired`,
`operation_outcome_uncertain` e `operation_not_found` não podem virar
falha/sucesso/cancelamento terminal. `operation_cancelled` permanece distinto.
Os códigos publicados `provider_output_invalid` e `provider_timeout` preservam
a classificação de falha, sem certificar um resultado bem-sucedido.
Acknowledgement com sinal não terminal não vira outcome `cancelled`.
Execução física `possibly_active` pode coexistir com outcome terminal; não se
infere que a computação drenou.

## Entrega, replay e novo consumo

A API pública em `acessilia_core.observations` oferece:

- `read_correlated_observation`: valida envelope e leitores aplicáveis.
- `validate_new_consumption_binding`: compara task/operação/autoridade e
  `CallBinding` completo esperados para **novo** consumo, com valores atuais
  autorizados fornecidos pelo chamador, sem leitura de estado externo.
- `compare_result_deliveries`: compara dois resultados da mesma chamada,
  retornando `redelivery` ou `conflict`. Binding diferente gera
  `ObservationBindingMismatch`; outcomes não resultado são recusados nessa
  comparação, pois progressão inconclusiva não constitui conflito de resultado.

O leitor gera `ObservationContractError` para entrada inválida. As operações
não persistem decisões, geram IDs, fazem HTTP, alteram registros ou aplicam
 efeitos. Revalidar observações na desserialização. Os modelos são congelados
por campo; payload JSON não constitui formato persistente profundamente imutável.

O chamador autentica e verifica escopo antes de consultar decisão lógica.
PL-02 consulta essa decisão: replay idêntico já commitado retorna a decisão
sem mutação, mesmo após avanço da revisão. **Não executar validação do contexto
atual antes dessa decisão de replay histórico.** Para novo consumo, #640 valida
autorização lógica atual, operação/resultado, plano/step e alvo/contexto e
compromete condicionalmente pelo protocolo recuperável acordado.

Na mesma chamada original, novos attempts HTTP, plano/step substitutos e
diagnósticos físicos atualizados não alteram a identidade do resultado.
Conteúdo, referência, proveniência ou contrato diferentes alteram. A comparação
não cria chave de consumo nem prova compromisso. Uma operação pode servir a
consumos distintos autorizados; não deduplicar globalmente por operation_id ou
plan_id.

#639 fornece correlação/entrega via journal existente e caminho síncrono/retido.
#640 mantém identidade lógica de consumo, decisões de replay/conflito/obsolescência
e compromisso durável de decisão/efeito/progresso. Não se cria journal,
protocolo de persistência ou gerador de slot, nem proveniência, versão de
provider, digest, endpoint ou estado wire inexistente.

## Fixtures, versões e limites

O corpus sintético versionado e seus oráculos independentes ficam em
`libs/core/tests/fixtures/correlated-observation/v1`, e os da `1.1.0` em `v1.1`,
ao lado. Exercitam seleção de leitor,
recusas de escopo/binding, contradições, reentrega, conflito, contexto obsoleto
para novo consumo, cancelamento e incerteza, sem mutação lógica. Não são
respostas reais de provider nem checkpoints históricos. Os fixtures
`core640/v1` da #1089 permanecem intactos.

Mudanças nas regras de aceite ou campos incompatíveis exigem identidade/versão
e fixtures explícitos novos; não reescrever v1 ou hashes históricos. A expansão
do seletor requer coordenação dos contratos/leitores suportados. Não se infere
adapter para janela histórica não suportada.

Não há execução HTTP integrada, qualificação de provider/cancelamento,
recuperação de storage/crash ou prova de compromisso lógico nesta entrega.
Status candidato preservado, sem declarar G07/G08 ou prontidão de release.
SQLite-first, ADR-0040 `observe` e defaults de verificação/durabilidade
desabilitados permanecem; não se introduzem UUIDv7, watermarks ou retenção ilimitada.
