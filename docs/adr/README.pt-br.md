# Registros de Decisão Arquitetural

Também disponível em **inglês (EUA)**: [English version](README.md)

Um Registro de Decisão Arquitetural (ADR, do inglês *Architecture Decision
Record*) documenta uma decisão arquitetural relevante: o contexto, a decisão em
si e suas consequências. Este diretório é a **fonte única de verdade das
decisões que atravessam as fronteiras entre componentes** do ecossistema
Acessilia: o core (`libs/core`, pacote `acessilia_core`), o SDK (`libs/sdk`), a docstruct
(`libs/docstruct`) e a [Acessilia Toolbox](https://github.com/A11yDevs/acessilia-toolbox).

Cada repositório pode manter ADRs sobre seus próprios detalhes internos. Esses
ADRs apontam para os daqui em vez de repeti-los.

## Índice

| ADR | Título | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.pt-br.md) | Registrar decisões arquiteturais | Aceito |
| [0002](0002-component-responsibilities.pt-br.md) | Responsabilidades dos componentes e direção das dependências | Aceito |
| [0003](0003-remote-only-operational-capabilities.pt-br.md) | Capacidades operacionais rodam remotamente, sem fallbacks locais | Aceito |
| [0004](0004-single-source-of-truth-for-contracts.pt-br.md) | Uma fonte de verdade por contrato | Aceito |
| [0005](0005-artifact-references.pt-br.md) | Processamento orientado a referências com `ArtifactRef` | Substituído pela [0015](0015-artifact-reference-v1.pt-br.md) |
| [0006](0006-availability-and-failover.pt-br.md) | Disponibilidade por réplicas; failover no SDK como mecanismo secundário | Aceita; adendos piloto v2 A04–A05 ratificados em 2026-12-06, integrados na [#1098](https://github.com/A11yDevs/acessilia/pull/1098) |
| [0007](0007-manifest-model-and-mathml-conversion.pt-br.md) | Modelo canônico do manifesto, e conversão para MathML e verbalização de fórmulas | Aceito |
| [0008](0008-math-capabilities-on-mathjax-and-mathcat.pt-br.md) | As capacidades de matemática rodam sobre MathJax e MathCAT | Aceito |
| [0009](0009-legacy-unicode-repair.pt-br.md) | A reparação Unicode de PDFs legados é um estágio puro da docstruct orquestrado pelo core | Aceito |
| [0010](0010-word-internal-spacing-diacritics.pt-br.md) | Acentos espaçadores internos à palavra são reparados; os isolados exigem evidência no documento | Aceito |
| [0011](0011-inline-math-from-font-runs.pt-br.md) | Math inline viaja como `$…$` na prosa e é detectado pelas fontes matemáticas do PDF | Aceito |
| [0012](0012-agents-reach-the-vlm-through-the-toolbox.pt-br.md) | Os agentes podem chegar ao modelo de visão pelo gateway VLM da Toolbox | Aceito |
| [0013](0013-source-files-for-independent-toolboxes.pt-br.md) | Arquivos de origem para implantações independentes da Toolbox | Aceito |
| [0014](0014-artifact-download-not-found-failover.pt-br.md) | Buscar downloads ausentes em outros endpoints | Aceito |
| [0015](0015-artifact-reference-v1.pt-br.md) | O contrato de referência de artefato, `artifact/reference@1`, em fases | Aceito |
| [0016](0016-core-package.pt-br.md) | O core como um pacote próprio, `acessilia_core` | Aceito |
| [0017](0017-operational-sdk-and-agentic-core.pt-br.md) | Fronteiras entre o SDK operacional e o core agêntico | Aceito |
| [0018](0018-core-uses-sdk-public-api.pt-br.md) | O core usa só a API pública do SDK | Aceito |
| [0019](0019-operation-identifiers-and-cancellation.pt-br.md) | Identificadores de operação e cancelamento remoto | Aceita |
| [0020](0020-job-resumption-and-operation-journal.pt-br.md) | Retomar um job a partir do seu checkpoint durável | Aceita; escopos piloto afetados substituídos por [0041](0041-pilot-logical-commitment.pt-br.md) |
| [0021](0021-bounded-model-call-execution.pt-br.md) | Execução limitada de chamadas de modelo pertencente à aplicação | Aceita |
| [0022](0022-export-walker-contract.pt-br.md) | Um walker de exportação compartilhado com política de renderização do consumidor | Aceita |
| [0023](0023-packaged-canonical-schema.pt-br.md) | Empacotar o schema canônico com motor de validação injetado | Aceita |
| [0024](0024-legacy-canonical-type-deprecation.pt-br.md) | Descontinuar dataclasses canônicas legadas preservando compatibilidade | Aceita |
| [0025](0025-format-catalogue-ownership.pt-br.md) | Compartilhar identidade e entrega de formatos com plano do worker | Aceita |
| [0026](0026-strict-canonical-export-gate.pt-br.md) | Validar o schema canônico no gate de exportação do Core | Aceita |
| [0027](0027-mcp-core-toolbox-contract.pt-br.md) | Contratos versionados de capacidades, invocados por MCP, entre o core e a Toolbox | Proposta |
| [0028](0028-operational-execution-in-the-toolbox.pt-br.md) | Toda computação documental roda na Toolbox | Aceita |
| [0029](0029-symbolic-core-every-step-planned.pt-br.md) | O core planeja e coordena: todo passo semântico do workflow é planejado | Aceita |
| [0030](0030-providers-compete-per-capability.pt-br.md) | Providers competem por capacidade; as suítes de estrutura ficam estruturais | Aceito |
| [0031](0031-job-goals-and-plan-selection.pt-br.md) | Metas do job sobrevivem à seleção de um plano | Aceita |
| [0032](0032-toolbox-runtime-library-placement.pt-br.md) | Operações da Toolbox usam bibliotecas locais em famílias de implantação | Aceita |
| [0033](0033-page-normalization-goals.pt-br.md) | Planejar normalização de prosa como coortes por página | Aceita |
| [0034](0034-model-call-admission-metrics.pt-br.md) | Métricas de admissão de chamadas de modelo pertencem ao serviço | Aceita |
| [0035](0035-cancellation-publication-boundary.pt-br.md) | O cancelamento consolida um resultado lógico sem desfazer a publicação | Aceita; emenda [0019](0019-operation-identifiers-and-cancellation.pt-br.md) |
| [0036](0036-formula-conversion-invalidation.pt-br.md) | Conversões de fórmula são invalidadas seletivamente e regeneradas fora do plano | Aceito |
| [0037](0037-causal-planning-profile.pt-br.md) | Um perfil de planejamento causal: o domínio decide a composição | Proposta; propõe emendas à [0029](0029-symbolic-core-every-step-planned.pt-br.md) e, só para o perfil causal, à [0036](0036-formula-conversion-invalidation.pt-br.md) |
| [0038](0038-domain-fragment-contract.pt-br.md) | Fragmentos de domínio curados: o contrato planning/domain-fragment@1 | Aceita |
| [0040](0040-provider-output-validation.pt-br.md) | Classificar saída inválida antes da recuperação de disponibilidade | Aceito |
| [0041](0041-pilot-logical-commitment.pt-br.md) | Compromisso lógico atômico para um piloto limitado | Aceita — direção e A01–A05 explicitamente ratificadas; pré-requisitos de implementação permanecem |
| [0042](0042-benchmark-adapter-compatibility.pt-br.md) | Compatibilidade temporária para o adaptador fixado do Benchmark | Proposta |
| [0043](0043-dataset-reference-contract.pt-br.md) | Propriedade e migração do contrato de referências do Dataset | Proposta |
| [0044](0044-recoverable-identified-operations.pt-br.md) | Operações Identificadas Recuperáveis | Proposta ([#1083](https://github.com/A11yDevs/acessilia/pull/1083)) |
| [0045](0045-text-to-speech-provider.pt-br.md) | O Piper fala os documentos; o edge-tts é um provedor secundário, desligado por padrão | Aceito |

## Processo

1. **Quando escrever um ADR.** Para uma decisão que muda responsabilidades ou
   dependências entre componentes, acrescenta ou remove um modo de execução
   (por exemplo, um executor local), muda um contrato público ou abre uma
   exceção a um princípio da [constituição](../constitution.pt-br.md).
2. **Formato.** Copie o [template.md](template.md) (o
   [template.pt-br.md](template.pt-br.md) serve para o espelho). Use o próximo
   número livre e um slug curto em kebab-case, em inglês: `NNNN-title.md`, com
   o espelho em `NNNN-title.pt-br.md`. Seja breve e aponte para issues e código
   para os detalhes.
3. **Idioma.** O inglês é normativo. O espelho `.pt-br.md` é escrito no mesmo
   pull request, conforme o princípio 8 da constituição.
4. **Status.** O status no arquivo é o estado que o ADR terá depois do merge
   do seu pull request, porque a revisão desse pull request é a revisão do ADR
   (passo 5). Um pull request que registra uma decisão a marca como `Accepted`
   (aceito). Use `Proposed` (proposto) só para fazer merge de um ADR cuja
   decisão ainda está em aberto, para que ela seja discutida em pull requests
   seguintes. Os status posteriores são `Superseded by NNNN` (substituído) e
   `Deprecated` (obsoleto). Um ADR aceito não é reescrito: uma decisão alterada
   ganha um novo ADR que o substitui. Corrigir erros de digitação e links é
   permitido.
5. **Revisão.** Um ADR que atravessa componentes é revisado pelos donos de
   todos os componentes afetados. Cada equipe mantém sua autonomia técnica
   dentro do próprio componente.
6. **Exceções.** Uma exceção a um princípio da constituição é registrada como
   um ADR com a justificativa, o escopo (qual capacidade, qual deploy), o
   responsável e o critério de saída. Sem esse ADR, o princípio vale.
