# ADR-0040: Classificar saída inválida antes da recuperação de disponibilidade

- Estado: Aceito
- Data: 2026-12-01
- Responsáveis: mantenedores da Toolbox e do SDK/Core (revisão conjunta dos PRs)
- Relacionados: [Toolbox #117](https://github.com/A11yDevs/acessilia-toolbox/issues/117),
  [ADR-0006](0006-availability-and-failover.pt-br.md),
  [ADR-0035](0035-cancellation-publication-boundary.pt-br.md)
- Original normativo: [inglês](0040-provider-output-validation.md)

## Contexto

O manifesto de capacidade da Toolbox declara um schema de saída. A validação
ocorre depois da normalização específica do provedor, antes da publicação e da
gravação no cache, e nos documentos restaurados do cache de execução. Um sidecar
pode responder com sucesso e devolver documento inválido; repetir esse resultado
como se o endpoint estivesse fora do ar esconde divergências do contrato. O status
HTTP 502 sozinho não distingue as situações.

## Decisão

A Toolbox valida a saída contra o schema publicado e os invariantes dos DTOs
operacionais existentes. Cada schema escolhe seu draft JSON Schema declarado;
a validação não busca schemas remotos. Schema ausente ou inválido é erro de
configuração, diferente de saída inválida do provedor. Exceções publicadas para
descritores e formatos externos permanecem explícitas e não contam como validadas.

O padrão de implantação é `observe`: registrar falha sanitizada e contador,
preservando o resultado. `enforce` produz HTTP 502 com `provider_output_invalid`
antes de qualquer gravação de artefato ou cache. Documentos do cache seguem a
mesma regra; enforce recusa explicitamente uma entrada inválida sem reexecutar
o provedor, alterar ou excluir a entrada antiga. Permanecem as regras existentes
de no-cache, disponibilidade do armazenamento, cancelamento e propriedade de
artefatos imutáveis. Os testes usam enforce, salvo os casos explícitos de rollout;
o consumidor continua validando o contrato recebido.

O SDK verifica `provider_output_invalid` antes das regras genéricas de status e
lança `ToolboxProviderOutputInvalid`, uma `ToolboxContractViolation`. Ela não é
falha de disponibilidade ou timeout. Esse erro não aciona repetição automática
no mesmo endpoint, failover, reenvio de artefato ou de entrada direta. Uma
estratégia do Core pode decidir explicitamente outra ação; este ADR não cria tal
estratégia. O SDK não inclui detalhes arbitrários da resposta na mensagem dessa
exceção.

Todo caminho dual-provider do SDK e do Core exclui essa exceção da sua
classificação genérica de falha por provedor, para que ela nunca ganhe
repetição, failover, reenvio, resultado degradado ou replanejamento para
método alternativo apenas por bater em uma verificação isinstance mais
abrangente: o `extract_dual_payloads` do SDK (`_extract_with_fallback`,
`_collect_outcomes`, `DualFusionUnavailable`), o `ToolboxManifestExtractor` do
Core (`_provider_failure`, `_handle_secondary_failure`), seu handler do método
`dual-provider-fusion` e o executor de obrigações
(`ExecutorAgent._run_obligation_handler`) relançam essa exceção antes de
qualquer dessas decisões, do mesmo modo que cada um já faz para
`ToolboxOperationCancelled` (ADR-0035, #1003). Ela permanece um tipo distinto
desse cancelamento: ambos são excluídos da recuperação implícita, mas só o
cancelamento é um desfecho intencionalmente terminal; `ToolboxProviderOutputInvalid`
é uma violação de contrato sobre a qual uma futura estratégia do Core,
explicitamente revisada, ainda pode decidir agir.

`ocr-result@1` mantém caixas com quatro coordenadas. Texto de OCR sem posição
permanece intacto no provedor: não se inventam coordenadas nem se descarta texto.
Observe registra essa degradação existente; enforce rejeita o resultado inteiro
que não cumpre o contrato. Aceitar itens sem posição como saída válida exige
contrato versionado e revisão separada, sem relaxar silenciosamente a versão 1.

## Implantação e verificação

Mesclar a classificação do SDK e a barreira coordenada da Toolbox antes de ativar
enforce em uma implantação. Manter observe até avaliar saídas representativas,
válidas e degradadas; contador vazio após reinício não constitui evidência.
A exportação autenticada de contadores locais do processo permite essa avaliação
sem payload, identificadores de requisição, nomes de arquivo ou caminhos de schema
como rótulos de métricas.

Os testes cobrem saída nova normalizada, falhas de schema e semântica em cache,
publicação por referência, ausência de gravações em recusas enforce, diagnósticos
sanitizados e classificação HTTP para SDK com contagem exata de tentativas e
failover. Testes de disponibilidade preservam a recuperação normal. Não se adiciona
versão de capacidade, entrada de catálogo, direção de dependência, executor local
ou serviço operacional.
