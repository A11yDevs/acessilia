# Arquitetura

Também disponível em **inglês (EUA)**: [English version](architecture.md)

## Visão geral
O sistema converte documentos em formatos acessíveis por meio de um pipeline de extração multiagente (extração estrutural por meio das capacidades da Acessilia Toolbox, mais agentes de visão e de dados de IA multimodal conduzidos por Agno), um pipeline de documento canônico, validação determinística e renderizadores específicos de formato. A arquitetura é modular: **backend/** guarda a lógica de domínio e a API REST que a expõe, **frontend/** guarda os clientes de interface (Telegram, Web, CLI) que conversam com essa API, e **infra/** guarda o Dockerfile (o arquivo Compose fica na raiz do repositório).

O sistema combina **planejamento determinístico com execução guiada por IA**: as funções determinísticas (extração, geração do problema PDDL, validação de contrato) são a fonte da verdade, e os LLMs fornecem interpretação e descrição. Os documentos passam pelo motor de pipeline **`pddl`** (`PIPELINE_ENGINE`, padrão `pddl`): um manifesto de processamento é extraído, um plano PDDL é gerado e validado, e um executor Agno Workflow o aplica. Veja [pddl_pipeline.pt-br.md](pddl_pipeline.pt-br.md).

O antigo motor **`legacy`** (`AccessibilityOrchestrator`: Reader → Vision/Data → Editor) está desativado: `backend/service.py` aceita apenas `pddl` (o antigo alias `pmv` é normalizado para ele, mas está depreciado: gera um aviso no log ao iniciar e será removido) e recusa qualquer outro valor. O código dele foi removido.

---

## Camadas

### 0. Core e serviço (`libs/core/src/acessilia_core`, `backend/`) — lógica de negócio agnóstica de interface e pipeline de IA

O core é o pacote `acessilia_core` em `libs/core` ([ADR-0016](adr/0016-core-package.pt-br.md)); o serviço em `backend/` monta a sua configuração e as suas portas e entrega os seus resultados.

#### 0.1. Pipeline Multiagente e Orquestração (`libs/core/src/acessilia_core/agents/`)
- [libs/core/src/acessilia_core/agents/vision_agent.py](../libs/core/src/acessilia_core/agents/vision_agent.py): `VisionAgent` utiliza o Agno (`agno.agent.Agent`) e as capacidades multimodais do LLM (`agno.media.Image`) para produzir alt-text detalhado e descrições em áudio para elementos visuais e páginas escaneadas.
- [libs/core/src/acessilia_core/agents/data_agent.py](../libs/core/src/acessilia_core/agents/data_agent.py): `DataAgent` utiliza o Agno (`agno.agent.Agent`) e as capacidades do LLM para converter tabelas complexas e fórmulas matemáticas em representações Markdown e LaTeX estruturadas.
- [backend/agents/state_manager.py](../backend/agents/state_manager.py): máquina de estados em memória para tarefas com suporte a cancelamento cooperativo (o estado dos jobs do serviço; fica fora do core).

#### 0.2. Integração do Cliente de IA (`libs/core/src/acessilia_core/agents/ai_client.py`)
- [libs/core/src/acessilia_core/agents/ai_client.py](../libs/core/src/acessilia_core/agents/ai_client.py): inicializador central `get_agno_model(models, toolbox)` que instancia envelopes de Model do Agno para Ollama, OpenRouter ou o gateway VLM da Toolbox (`AI_CLIENT=toolbox`, [ADR-0012](adr/0012-agents-reach-the-vlm-through-the-toolbox.pt-br.md)) a partir da `ModelConfig` e da `ToolboxConfig` da execução ([ADR-0016](adr/0016-core-package.pt-br.md), passo 3).
- [libs/core/src/acessilia_core/agents/prompt_tools.py](../libs/core/src/acessilia_core/agents/prompt_tools.py): carregador de prompt e resolutor de templates sobre os prompts em [libs/core/src/acessilia_core/agents/prompts/](../libs/core/src/acessilia_core/agents/prompts/).

**Deadline de chamada do DataAgent (#276, etapa 1).** Cada chamada de
`process_region` aguarda `Agent.run` por até `DATA_AGENT_TIMEOUT_SECONDS + 30`
segundos. O cliente HTTP continua usando `DATA_AGENT_TIMEOUT_SECONDS`; a margem
adicional limita a espera assíncrona mesmo se o provider mantiver o timeout de
leitura HTTP sendo reiniciado ao enviar bytes aos poucos. Com
`AI_CLIENT=toolbox`, o timeout também inclui a espera por uma vaga no gateway
VLM, por isso deve comportar essa fila (veja a
[ADR-0012](adr/0012-agents-reach-the-vlm-through-the-toolbox.pt-br.md)).

Nos clientes OpenRouter e Toolbox compatíveis com OpenAI, os retries implícitos
estão desativados (`max_retries=0`): as duas tentativas adicionais do SDK OpenAI
são removidas. Ollama não consome essa opção e mantém sua política de retries
existente. Uma falha transitória de transporte retorna `None` pelo caminho
existente de degradação com registro em log. Respostas bem-sucedidas continuam
passando pela validação de saída estruturada e do tipo da região. As releituras
de tabela (`_TABLE_REREAD_ATTEMPTS`) e a passagem `_retry_failed` mantêm suas próprias
políticas; o deadline limita uma chamada de modelo, não toda a tabela ou o
documento.

Uma tabela que é só imagem é pedida primeiro na forma curta (`TableGrid`, um texto por
célula). Por isso, uma chamada de `process_region` pode fazer duas chamadas de modelo,
cada uma com o seu deadline: a forma longa (`DataOutput`) vem quando a resposta curta não
é uma grade completa com pelo menos as colunas da tabela reconhecida (#370).

**Execução compartilhada de modelos (#276, etapa 2).** VisionAgent e DataAgent
recebem por composição a interface `ModelCallRunner` do core. A aplicação é
dona da implementação, `backend.services.model_calls.ModelCallExecutor`,
independentemente dos event loops. Cada execução recebe o seu runner
explicitamente: `PddlAccessibilityOrchestrator.execute(..., config=,
model_calls=, ports=)` exige o `CoreConfig` da execução, o runner e os
`RunPorts` da execução (passo 4 da ADR-0016), e abre o
`model_call_scope` do runner para os agentes que constrói (passo 3 da
ADR-0016). Nada recorre ao executor do processo mantido pelo serviço nem às
configurações. Os agentes não leem configurações de capacidade de execução. Os agentes Agno
separados do chat AgentOS ficam fora desse caminho de execução.

`QUEUE_MAX_CONCURRENT` (padrão 1) limita quantos jobs a fila roda ao mesmo
tempo. Rodar mais de um job tem um portão: a configuração recusa um valor acima
de 1 a menos que `QUEUE_MULTI_JOB_EXPERIMENTAL=true` aceite explicitamente que a
#238 W1 ainda deve a justiça por origem, a API pública de cancelamento e as
decisões de isolamento de memória/falhas. A produção o mantém em 1; o opt-in é
separado do dimensionamento para que mudar um único valor de tamanho não habilite
o modo multi-job. A fábrica e o construtor da fila revalidam a mesma invariante,
de modo que um objeto de configuração mutado após a construção ainda não consegue
iniciar uma fila multi-job. O limite é nominal e local à instância da fila:
enquanto o trabalho bloqueante de um job cancelado ainda está terminando,
`_can_start_item` admite um substituto, então até
`QUEUE_MAX_CONCURRENT + 1` itens podem ser contabilizados como em processamento
nessa transição; cancelamentos repetidos continuam limitados. O dimensionamento
de chamadas ao modelo descreve o caso nominal
`QUEUE_MAX_CONCURRENT × VISION_CONCURRENCY`, não essa sobreposição, e uma segunda
réplica teria sua própria fila. O aviso é explicitamente nominal; quando essa
demanda está coberta, nenhum aviso adicional de sobreposição é emitido, e a
checagem conservadora `(J + 1) × V` não foi adotada por ora (#968, #238 W1).
A configuração do processo registra um aviso quando o modo é autorizado;
ele não se repete por fila ou por job. `MODEL_CALL_WORKERS` (padrão 4) limita as reservas de workers
entre jobs e loops transitórios; `MODEL_CALL_MAX_PENDING` (padrão 4, ou o maior
valor `QUEUE_MAX_CONCURRENT × VISION_CONCURRENCY − MODEL_CALL_WORKERS` quando não
definido ou -1) limita chamadas adicionais em espera. São configurações do processo,
não valores de CoreConfig por execução. Somente reservas de workers chegam ao
ThreadPoolExecutor. Chamadas pendentes ficam numa fila FIFO limitada que remove
prontamente as closures canceladas ou expiradas; uma chamada pendente não pode
iniciar inferência após ser abandonada. A saturação gera `ModelCallRejected`
explícito. Com capacidade pendente zero, cada worker ocupado conta imediatamente
para a saturação.

Capacidade que não admite os jobs configurados é informada uma vez no startup,
sem recusá-la: `QUEUE_MAX_CONCURRENT × VISION_CONCURRENCY` não deve exceder
`MODEL_CALL_WORKERS + MODEL_CALL_MAX_PENDING`. O produto pressupõe uma etapa de
enriquecimento por job de cada vez (imagens e cada método de fórmula usam um
semáforo de etapa; tabelas rodam sequencialmente enquanto o executor PDDL mantém
seus passos sequenciais), então é o limite superior nominal da demanda de
chamadas, não o pior caso absoluto do processo nem um pico medido. A sobreposição
de cancelamento pode manter temporariamente um job adicional, então rejeições de
admissão continuam possíveis mesmo quando a verificação nominal é satisfeita; o
runner continua limitando o trabalho admitido. Subplanos de enriquecimento
paralelos somariam suas chamadas em voo; antes de habilitá-los, dê a cada job um
único orçamento agregado de chamadas e dimensione a capacidade pendente a partir
dele, em vez de multiplicar executores ou filas (#831). Uma rejeição é pressão de
admissão local, não saúde do provider: os agentes a tentam de novo uma vez, como
um timeout, sem consumir uma tentativa de resposta. Se persistir, a etapa registra
`admission_rejected`, deixa o breaker compartilhado do provider intacto e mantém
a execução fora do cache para que uma nova execução a retente. Dentro de um
plano, os métodos de enriquecimento tipam esse motivo como
`failure_kind="admission_rejected"`; o executor mantém a obrigação pendente sem
registrar o método como tentado, e o replanejador repete a mesma ação dentro do
orçamento de recuperação de falhas, não o de discovery (#828); o checkpoint do
plano mantém os ids adiados através da troca de plano ou retomada. O método
continua elegível, mas o planejador pode escolher outro admissível.
Indisponibilidade do provider, timeout e resposta insuficiente continuam
falhas comuns. Fechar o runner gera o subtipo
`ModelCallClosed`; os agentes não o retentam e as etapas abortam, porque
shutdown é ciclo de vida, não degradação de objeto.

O deadline por tentativa inclui a espera na fila local e a execução; com a
Toolbox inclui também a espera por uma vaga no gateway. `VISION_CONCURRENCY`
continua limitando uma etapa de um documento, e a Toolbox é dona independente
das vagas do provider. Dimensione os workers do Core para a capacidade desse
gateway e mantenha o timeout do modelo suficiente para esperas legítimas. As
releituras de tabela e o retry de timeout do VisionAgent continuam separados do
mecanismo de execução.

Cada submissão copia suas ContextVars, incluindo o locale da requisição. Os
handlers síncronos de região/página preservam esse contexto na ponte de loops
transitórios. `run_blocking`, cache e extração estrutural mantêm seus executores
e políticas de cancelamento atuais. Logs localizados registram saturação,
expiração do prazo, abandono, tempo de fila e duração da execução. `snapshot()`
expõe reservas de workers ativas, chamadas pendentes/abandonadas, rejeições e
expirações; o `GET /api/v1/metrics` autenticado publica esse snapshot com a
capacidade, retries/recuperações de admissão, objetos adiados/degradados e a
profundidade da fila de jobs para operadores e benchmarks (#829,
[ADR-0034](adr/0034-model-call-admission-metrics.pt-br.md)), sem registrar
imagens ou prompts.

Uma chamada expirada/cancelada já em execução retém sua reserva, thread,
conexão e Agent/cliente até o provider terminar. O resultado tardio é descartado.
`asyncio.run()` nunca aguarda esse pool da aplicação. O shutdown da API/CLI
usa `close(wait=False)` para fechar a admissão, remover pendências e acordar
chamadores pendentes e ativos com `ModelCallClosed`. As threads dos providers
ativos continuam, retêm suas reservas até terminar e têm seus resultados tardios
descartados. O fechamento não mata
threads nem garante o término imediato do processo: Python ainda aguarda as
threads do executor ao sair. Um provider que nunca retorna pode exigir
interrupção externa do processo. Outro ciclo de vida da aplicação no mesmo
processo não pode substituir um pool fechado enquanto houver workers
abandonados; chamadas são rejeitadas até eles terminarem. Usuários independentes
criam e fecham seu runner explicitamente. Veja a
[ADR-0021](adr/0021-bounded-model-call-execution.pt-br.md).

#### 0.3. Serviços de Infraestrutura (`backend/services/`)
- [backend/services/cache.py](../backend/services/cache.py): cache de texto por hash de arquivo em `var/temp/cache`.
- [backend/services/history_service.py](../backend/services/history_service.py): persistência SQLite (modo WAL) para conversões e logs de auditoria, em `var/data/history.db`.
- [backend/services/queue_service.py](../backend/services/queue_service.py): fila de processamento assíncrona unificada com limites de concorrência.
- [backend/services/cleanup_service.py](../backend/services/cleanup_service.py): limpeza periódica de arquivos temporários.
- [backend/services/email_service.py](../backend/services/email_service.py): envio de e-mail SMTP assíncrono (confirmação + resultado com anexos ZIP).
- [backend/services/download_token_service.py](../backend/services/download_token_service.py): geração de token para links de download seguro na Web.
- [backend/services/validators.py](../backend/services/validators.py): validação de upload (extensão e tamanho de arquivo).
- [backend/services/access_log_filter.py](../backend/services/access_log_filter.py) e [backend/services/filenames.py](../backend/services/filenames.py): o filtro do log de acesso e os nomes de arquivo de saída limitados.

#### 0.4. Utilitários do Core e Adaptadores da Toolbox (`libs/core/src/acessilia_core/`)
- [libs/core/src/acessilia_core/toolbox/](../libs/core/src/acessilia_core/toolbox/): os adaptadores do core sobre a Toolbox, pelo SDK (cliente a partir das configurações, matemática, inspeção de mídia, auditoria PDF/UA, spans de texto, payload de visão).
- [libs/core/src/acessilia_core/config.py](../libs/core/src/acessilia_core/config.py): o `CoreConfig`, a configuração do core em grupos congelados, que o serviço monta a partir das suas configurações em [backend/config/core_config.py](../backend/config/core_config.py) (ADR-0016, passo 3).
- [libs/core/src/acessilia_core/ports.py](../libs/core/src/acessilia_core/ports.py): o `RunPorts`, o estado do serviço que uma execução alcança (o cache de regiões, os checkpoints do job e o seu registro de operações remotas), montado pelo serviço para cada job em [backend/services/run_ports.py](../backend/services/run_ports.py); o `RunPorts.none()` não guarda estado (ADR-0016, passo 4).
- [libs/core/src/acessilia_core/logger.py](../libs/core/src/acessilia_core/logger.py): configuração centralizada do logger loguru; o nível e o diretório de logs são passados no início do processo por [backend/config/process_setup.py](../backend/config/process_setup.py), junto com os idiomas oferecidos (ADR-0016, passo 3).
- [libs/core/src/acessilia_core/formula_tools.py](../libs/core/src/acessilia_core/formula_tools.py): o rótulo da fórmula falada.
- [docstruct.text.paragraphs](../libs/docstruct/src/docstruct/text/paragraphs.py): normalização de texto e parsing de Markdown.

#### 0.5. Camada de Planejamento (`libs/core/src/acessilia_core/`) — motor PDDL

Este é o único motor ativo. Ele transforma a estrutura do documento em um plano explícito antes de qualquer IA rodar, de modo que a ordem e as dependências das tarefas sejam determinísticas e auditáveis.

- `libs/core/src/acessilia_core/manifest/`: o agente Informacional-Estrutural extrai um `processing-manifest.json` do documento (regiões, tipos e obrigações de processamento) pela Toolbox (`ToolboxManifestExtractor`, capacidade `document.structure.extract`). Os extratores locais Docling/PyMuPDF estão desativados neste motor.
- `libs/core/src/acessilia_core/planning/`: o `PlannerAgent` compila o manifesto mais um domínio PDDL em um problema, gera um `nominal-plan.json` (planejador interno ou backend Fast Downward) e o valida. A geração do problema PDDL é determinística — nenhum LLM escreve PDDL. O caminho de coordenação pede planos ao protocolo `PlanningEngine` (`planning/engine.py`); o motor padrão, `PddlPlanningEngine`, envolve o `PlannerAgent` e concentra a escolha do backend. Um motor injetado o substitui no planejamento e no replanejamento, e sua identidade entra no checkpoint de planejamento e no `mode` do relatório.
- `libs/core/src/acessilia_core/execution/`: o Executor aplica o plano validado como um Agno Workflow, invocando os agentes Vision/Data onde o plano os exige, e produz um `execution-report.json`.
- O método PDDL `dual-provider-fusion` reutiliza `acessilia_core.pipeline.fusion.extract_fused` e só é admissível quando `FUSION_MODE=dual`. Os algoritmos determinísticos de `docstruct` em que ele e os handlers se apoiam já foram envolvidos como ferramentas Agno no `FusionAgent` (`fuse_providers`, `audit_document`, `classify_block`, `needs_reinfer`); depois que as migrações C-04 e C-05 (#1119, #1130) moveram seus chamadores para `docstruct` e para as capacidades do toolbox diretamente, esse envoltório foi aposentado (#1137). Veja [docstruct_algorithms.pt-br.md](docstruct_algorithms.pt-br.md) para saber como funcionam esses algoritmos.
- `libs/core/src/acessilia_core/pipeline/orchestrator.py`: `PddlAccessibilityOrchestrator.execute()` coordena as fases manifesto → plano → execução. Uma falha no planejamento faz a tarefa falhar; não há fallback para extração determinística. O [inventário](architecture/pddl-orchestrator-inventory.pt-br.md) dele atribui cada parte ao core, ao docstruct ou ao SDK (#402). Como o estado observado vira o problema PDDL está em [pddl-state-projection.pt-br.md](architecture/pddl-state-projection.pt-br.md), e como o enriquecimento que roda antes do planejamento vira ações planejadas, depois do bootstrap, está desenhado em [workflow-actions.pt-br.md](architecture/workflow-actions.pt-br.md).

O domínio PDDL vive em `libs/core/src/acessilia_core/planning/domains/`. Os fragmentos de domínio curados e sua composição (`planning/fragments.py`, schema `planning/schemas/domain-fragment-1.schema.json`) estão descritos na [ADR-0038](adr/0038-domain-fragment-contract.pt-br.md); ainda não estão ligados ao runtime. Os esquemas JSON (manifesto, plano, comparação, relatório de execução) ficam em `schemas/` na raiz do repositório e são gerados por `scripts/generate_pddl_schemas.py`.

---

### 1. Frontend (`frontend/`) — clientes de interface e runtimes

#### Bot Telegram (`frontend/telegram/`)
- [frontend/telegram/bot.py](../frontend/telegram/bot.py): inicializa o Bot/Dispatcher do aiogram, registra roteadores, middlewares e hooks de ciclo de vida.
- [frontend/telegram/handlers/start.py](../frontend/telegram/handlers/start.py): comandos de controle (/start, /help, /status, /health, /feedback, modos, /cancelar).
- [frontend/telegram/handlers/document.py](../frontend/telegram/handlers/document.py): recebe arquivos/fotos, valida, dispara o processamento e envia as saídas.
- [frontend/telegram/handlers/errors.py](../frontend/telegram/handlers/errors.py): tratamento global de exceções.
- [frontend/telegram/adapters/status_tracker.py](../frontend/telegram/adapters/status_tracker.py): barra de progresso específica do Telegram.
- [frontend/telegram/adapters/file_service.py](../frontend/telegram/adapters/file_service.py): auxiliares de download/upload de arquivo no Telegram.

#### Painel Web (`frontend/web/`)
- [frontend/web/app.py](../frontend/web/app.py): painel HTML renderizado no servidor. É um cliente fino da API REST — upload, status e download são delegados a `backend/api` via `frontend/clients/api_client.py`.

#### Interface de Linha de Comando (`frontend/cli/`)
- [frontend/cli/run.py](../frontend/cli/run.py): ponto de entrada dos console scripts; delega para `frontend.run`, então os dois comandos iniciam as mesmas interfaces e compartilham o lock de processo.

#### API REST (`backend/api/`)
- A API JSON autônoma que todas as interfaces consomem: envio e status de jobs, download, histórico e saúde. Ela possui a fila de processamento e o pipeline. O bot Telegram e o painel Web são clientes dela. Referência completa de endpoints em [endpoints.md](endpoints.md).

#### Runtime AgentOS (`frontend/agent_os.py`)
- Um runtime Agno opcional que expõe os agentes Vision e Data para inspeção (chat, sessões, memória, métricas, traces) via painel AgentOS ou agent-ui. Ele não executa o pipeline; veja [endpoints.md](endpoints.md).

---

### 2. Pipeline de Documento Canônico e Exportação (`libs/core/src/acessilia_core/pipeline/`, `libs/core/src/acessilia_core/export/`)

- [libs/core/src/acessilia_core/pipeline/assembly.py](../libs/core/src/acessilia_core/pipeline/assembly.py): pede à Toolbox a montagem das páginas, dos blocos e do documento canônico (`document.canonical.prepare@1`). Não há montagem local. São no máximo duas chamadas: a primeira responde com o documento e com o que falta às fórmulas, e a segunda o repete com as conversões. Aceita só as versões em `SUPPORTED_ASSEMBLY_VERSIONS` e recusa uma resposta que perca um elemento ou devolva uma chave que não foi enviada.
- [libs/core/src/acessilia_core/pipeline/assembly_wire.py](../libs/core/src/acessilia_core/pipeline/assembly_wire.py): o que é enviado de cada elemento. Os outros metadados ficam no core e voltam ao documento; uma chave que ninguém listou fica no manifesto e é registrada no log pelo nome.
- [libs/core/src/acessilia_core/pipeline/delivery.py](../libs/core/src/acessilia_core/pipeline/delivery.py): de uma execução terminada, ou de uma guardada no cache, ao documento que o serviço entrega. É uma fase depois do plano, fora da recuperação automática ([ADR-0020](adr/0020-job-resumption-and-operation-journal.pt-br.md)).
- [libs/core/src/acessilia_core/pipeline/canonical_builder.py](../libs/core/src/acessilia_core/pipeline/canonical_builder.py): as conversões das fórmulas do documento e o documento construído de texto puro, para scripts.
- `docstruct.types.CanonicalDocument` e `CanonicalSection` são dataclasses de compatibilidade descontinuadas desde 0.5.3 ([ADR 0024](adr/0024-legacy-canonical-type-deprecation.pt-br.md)). Classes originais e reexports da raiz mantêm construtores, campos, métodos e caminhos de pickle, com metadados informativos de descontinuação e imports/construção silenciosos. O pipeline usa dicionários produzidos pelo builder e descritos pelo schema empacotado; `CanonicalBlock` e demais objetos de valor dos algoritmos continuam ativos. Remover os nomes legados exige decisão separada de versão incompatível e migração de consumidores.
- [docstruct.text.sanitize](../libs/docstruct/src/docstruct/text/sanitize.py): limpa o texto bruto, remove vazamentos de prompt e artefatos de Markdown.
- [libs/core/src/acessilia_core/pipeline/validators.py](../libs/core/src/acessilia_core/pipeline/validators.py): valida estrutura canônica, hierarquia de títulos, links e texto de saída; `audit_canonical_document` classifica problemas estruturais e de acessibilidade como `BLOCKER` ou `WARNING`.
- [docstruct.schemas](../libs/docstruct/src/docstruct/schemas/__init__.py) é dona do JSON Schema de documento acessível empacotado. Seu accessor retorna um dicionário novo de um recurso fixo; o schema da raiz é uma cópia gerada idêntica em bytes, conferida pelo teste de contrato do core. `validate_against_schema(document, validator)` chama um motor injetado. `jsonschema` é apenas dev; o [ADR 0023](adr/0023-packaged-canonical-schema.pt-br.md) registra a exceção de leitura e a API. Testes validam saídas do builder, incluindo filhos, e a CI verifica o wheel instalado fora do checkout. O Core 0.2.0 chama a API injetada após normalização/auditoria e antes do perfil/renderer; entradas inválidas passam a falhar com diagnóstico localizado de JSON Pointer/palavra do schema ([ADR 0026](adr/0026-strict-canonical-export-gate.pt-br.md)). Fallback puro, restrições do schema e goldens E1.0 permanecem iguais.
- [libs/core/src/acessilia_core/export/pandoc_exporter.py](../libs/core/src/acessilia_core/export/pandoc_exporter.py): coordenador único de exportação para validação, filtragem e envio à Toolbox, que renderiza todos os arquivos; atua como guardiã determinística que interrompe a exportação quando a auditoria retorna qualquer `BLOCKER`.
- Responsabilidade por formatos ([ADR 0025](adr/0025-format-catalogue-ownership.pt-br.md)): docstruct define identidade pura `FormatSpec`; `acessilia_core.export.catalog` define metadados imutáveis de entrega e referências ao SDK; `backend.api.export_plan` define ordem, flags, progresso e política de falhas. Downloads/web reutilizam MIME, rótulos e nomes. Produção, download e legado são papéis distintos: `pdf` segue apenas baixável; ZIP, empacotamento. Labels públicos, sufixos, filtros, validação e ordem do pacote são preservados.
- [libs/core/src/acessilia_core/export/canonical_export.py](../libs/core/src/acessilia_core/export/canonical_export.py): TXT e HTML, renderizados na Toolbox por `document.export.canonical@1` (DOCX e PDF/UA também são renderizados lá). Envia o documento normalizado, sem filtro e sem o `metadata` (o TXT vai também sem as imagens embutidas, que ele não mostra), aceita só as versões de runtime em `SUPPORTED_EXPORT_VERSIONS` e não deixa arquivo quando a exportação é recusada, falha ou é cancelada. Um documento que passa de 96 MiB como requisição de HTML, com as imagens embutidas, é entregue sem o HTML e com um aviso; qualquer outra falha do HTML, e toda falha do TXT, falha o job.
- [libs/core/src/acessilia_core/export/delivery_operations.py](../libs/core/src/acessilia_core/export/delivery_operations.py): a identidade, no journal do job, de cada chamada da entrega à Toolbox (as exportações, a auditoria do PDF/UA e o áudio). Um job retomado repete a operação que já tinha, só na autoridade registrada, e um cancelamento a alcança ([ADR-0020](adr/0020-job-resumption-and-operation-journal.pt-br.md#entrega-de-um-job-retomado)).
- [docstruct.export.walk](../libs/docstruct/src/docstruct/export/walk.py): travessia compartilhada de seções/filhos e despacho por tipo para os serializadores puros TXT, HTML, AST Pandoc e Markdown de benchmark ([ADR 0022](adr/0022-export-walker-contract.pt-br.md)). Os visitors dos formatos definem seleção e renderização; assinaturas públicas e saídas de referência E1.0 permanecem iguais. TXT mantém seu filtro de perfil e política atual de rótulos de fórmulas nos filhos. HTML coleta blocos, aplica o filtro global existente de perfil/links e então renderiza com sumário, numeração de tabelas e IDs reservados locais ao documento. Pandoc/Markdown não ganham filtro de perfil. TXT/HTML/Pandoc omitem apenas o primeiro título legado correspondente; Markdown omite todo heading que coincida com o título da seção. Mudanças de comportamento ficam na #161.
- [libs/core/src/acessilia_core/export/exporters/](../libs/core/src/acessilia_core/export/exporters/): os adaptadores de exportação chamados pelo worker, incluindo `audio_exporter.py`, que produz o MP3 pelo `audio.synthesize@1` da Toolbox, e `pdf_exporter.py`, que produz o PDF/UA, o único PDF. [libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py](../libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py) o audita com o veraPDF na Toolbox (`pdf.validate.pdf_ua`) para o e-mail de resultado.

---

## Empilhamento e Direção de Dependência

A base de código segue uma arquitetura em camadas pragmática com fluxo de cima para baixo: Interface → Orquestração → Extração → Documento Canônico → Saída. Os serviços de infraestrutura e as ferramentas compartilhadas sustentam várias camadas, mas não possuem decisões de negócio. Existe uma exceção controlada: o orquestrador coordena tanto preocupações de processamento quanto de infraestrutura (cache, histórico).

### Bibliotecas e a Toolbox (`libs/`)

Os modelos pesados rodam num serviço separado, a [Acessilia Toolbox](https://github.com/A11yDevs/acessilia-toolbox). Entre ela e este core ficam duas bibliotecas, mantidas em `libs/`. As dependências só apontam para baixo:

| Camada | Pacote | Papel | Pode depender de |
|---|---|---|---|
| 0 | `libs/docstruct` (`acessilia-docstruct`) | Algoritmos puros de estrutura de documentos (fusão, tabelas, ordem de leitura), sem dependências próprias | nada |
| 1 | Toolbox (repositório separado) | Providers pesados, armazenamento de artefatos, execução de capacidades por REST/MCP | docstruct |
| 2 | `libs/sdk` (`acessilia-sdk`) | Allowlist de capacidades, transporte HTTP, verificações do catálogo, referências de artefatos, retries e failover; infraestrutura genérica de i18n (parsing/normalização de locales, negociação, contexto de requisição e tradução de catálogo); a configuração é injetada | o **contrato publicado** da Toolbox (IDs de capacidade, versões, schemas), nunca o pacote dela |
| 3 | Core (`libs/core/src/acessilia_core`) | Agentes, planejamento PDDL, obrigações, políticas | SDK, docstruct |

- **O core decide o que fazer e quando; o SDK define como acessar uma operação; a Toolbox fornece onde e com quais recursos ela roda.** Obrigações, métodos admissíveis e custos são política de planejamento do core: a Toolbox relata o que encontrou, e o core deriva as obrigações ([#138](https://github.com/A11yDevs/acessilia/pull/138)).
- **Capacidades operacionais rodam só na Toolbox.** A política de produção é `remote_only`: o core não mantém fallback local para Pandoc, TeX Live, veraPDF, renderização com PyMuPDF, inspeção de mídias ou OCR, e a Toolbox não depende do SDK ([ADR-0002](adr/0002-component-responsibilities.pt-br.md), [ADR-0003](adr/0003-remote-only-operational-capabilities.pt-br.md)).
- **A disponibilidade vem de réplicas da Toolbox** atrás de um balanceador, que compartilham o armazenamento de artefatos, com retries limitados no SDK; o failover multi-endpoint do SDK fica reservado a deploys independentes ([ADR-0006](adr/0006-availability-and-failover.pt-br.md)). Artefatos persistidos trafegam como referências `ArtifactRef` ([ADR-0015](adr/0015-artifact-reference-v1.pt-br.md)).
- **Uma fonte de verdade por contrato:** a docstruct é dona dos modelos documentais canônicos; a Toolbox, dos contratos operacionais da API; o SDK os consome ([ADR-0004](adr/0004-single-source-of-truth-for-contracts.pt-br.md)). Decisões que atravessam componentes ficam registradas em [docs/adr/](adr/README.pt-br.md).
- **O catálogo da Toolbox só restringe.** Os métodos que chamam a Toolbox são conferidos contra o catálogo vivo antes de cada documento ser planejado (`TOOLBOX_AVAILABILITY_GATE`); uma capacidade fora da allowlist do SDK nunca fica disponível. Veja [toolbox_integration.pt-br.md](toolbox_integration.pt-br.md).
- **A docstruct é distribuída como wheel de release.** O core a instala a partir deste checkout. A Toolbox fixa a wheel de um GitHub Release `docstruct-vX.Y.Z` pela URL e pelo `#sha256=` ([Releases](../libs/docstruct/README.pt-br.md#releases)). O SDK ainda não é publicado; seus consumidores neste repositório são o core, o serviço, o frontend e os scripts de benchmark.
- **Garantido por testes:** `libs/docstruct/tests/test_purity.py` e `libs/sdk/tests/test_purity.py` importam todos os módulos com as camadas de cima bloqueadas; `tests/test_architecture_layers.py` falha se o `backend` importar o pacote da Toolbox.

---

## Fluxo Principal de Processamento

1. O usuário envia um documento via API REST diretamente, ou por meio do bot Telegram, do painel Web ou da CLI (que chamam a API).
2. O manipulador de interface valida a extensão e o tamanho do arquivo.
3. O arquivo é salvo e colocado na `ProcessingQueue`.
4. O worker retira a tarefa da fila; `backend/service.py::process` a registra no `StateManager` e consulta o cache de processamento.
5. Se não houver cache, executa o orquestrador PDDL (`PddlAccessibilityOrchestrator.execute()`):
    - Inspeciona a mídia de origem (`media.inspect`) e extrai o manifesto de processamento pela Toolbox (`document.structure.extract`); uma apresentação é extraída sem fusão dual e estruturada slide a slide.
    - Enriquece imagens e tabelas, monta e valida um plano PDDL para as obrigações do manifesto e o executa, replanejando quando um método falha.
    - Constrói o documento canônico a partir do manifesto executado.
6. Os validadores canônicos verificam a adesão ao esquema, a hierarquia de títulos e a segurança da saída.
7. Os renderizadores e adaptadores de exportação constroem os artefatos de saída (TXT, DOCX, PDF/UA, HTML, MP3).
8. Os arquivos de saída são empacotados e entregues ao usuário (via mensagem Telegram, link de download na Web ou e-mail).

---

## Ativação de Interfaces

A variável de ambiente `ENABLED_INTERFACES` controla quais superfícies sobem na inicialização (padrão `"api,telegram,web"`):
- `api`: a API REST (`backend/api`) em `API_PORT` (padrão 8000) — o pipeline e a fila vivem aqui.
- `telegram`: o bot Telegram (um cliente da API).
- `web`: o painel Web HTML (`frontend/web`) em `WEB_PORT` (padrão 8001), também um cliente da API.

O runtime AgentOS não faz parte de `ENABLED_INTERFACES`; ele é iniciado separadamente com `python -m frontend.agent_os`.

---

## Dependências Externas

- **Framework Agno:** orquestração multiagente e interface unificada de LLM multimodal.
- **Provedores de IA:** API Ollama (modelos locais como LLaVA/Qwen-VL), API OpenRouter (modelos em nuvem como Claude/GPT-4o) ou o gateway VLM da Toolbox, que repassa os chats a um provider VLM da Toolbox sob o limite de concorrência dele.
- **Bibliotecas de Processamento:** aiogram, FastAPI.
- **Nenhum executor operacional local resta** ([ADR-0003](adr/0003-remote-only-operational-capabilities.pt-br.md)); o último, o exportador de áudio com edge-tts, passou ao `audio.synthesize@1` da Toolbox (#643, [acessilia-toolbox#73](https://github.com/A11yDevs/acessilia-toolbox/issues/73)). Os demais saíram com a [#150](https://github.com/A11yDevs/acessilia/issues/150): o manifesto é extraído só pelo `ToolboxManifestExtractor`, e o PyMuPDF é uma dependência de desenvolvimento, usada pelos testes para gerar PDFs. O `tests/test_architecture_layers.py` falha se `backend/` ou `frontend/` importar uma biblioteca operacional (PyMuPDF, Pillow, OpenCV, Docling, pypdf, python-docx, RapidOCR, edge-tts, reportlab). Pandoc, TeX Live, veraPDF e as bibliotecas de OCR e de mídia já saíram da imagem, porque o DOCX e o PDF/UA só são renderizados na Toolbox; o NumPy e o OpenCV saíram das dependências junto com os scripts de experimento do Dr.DocBench (tag `drbench-2026-snapshot`); o Pillow e o pypdf saíram das dependências de execução junto com o reportlab e o renderizador PDF local, e o Pillow ficou só no extra `dev`, para as imagens de página que os testes ponta a ponta da Toolbox enviam.

---

## Decisões Arquiteturais Principais

1. **Domínio independente de interface:** os pacotes de domínio — `libs/core/src/acessilia_core` (manifesto, planejamento, execução, pipeline, agentes, adaptadores da Toolbox, exportação e i18n), `backend/services`, `backend/config` e `backend/agents` (o estado dos jobs) — não têm dependência de frameworks de interface (sem aiogram, sem FastAPI). A única exceção é `backend/api`, que é a camada FastAPI que expõe o domínio via HTTP; tudo em `frontend/` é um cliente dessa API. Manter a fronteira ali significa que uma nova interface nunca exige tocar no domínio.
2. **Arquitetura Multiagente Modular:** Separa leitura estrutural, descrição visual, formatação de dados e edição de texto em agentes distintos.
3. **Documento Canônico Fonte da Verdade:** Todos os renderizadores consomem o esquema do documento canônico validado para garantir compatibilidade com leitores de tela.
