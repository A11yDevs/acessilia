# Documentação do Projeto Acessilia

Você também pode ler esta documentação em **inglês**: [English](README.md)

## Propósito
Esta documentação detalha a arquitetura do **Acessilia**, um sistema de acessibilidade de documentos que combina **planejamento determinístico** (ordenação e validação de tarefas baseada em PDDL) com **IA multiagente coordenada por Agno** para tarefas de visão, dados e descrição. As funções determinísticas são a fonte de verdade; os LLMs fornecem interpretação e descrição.

O sistema opera com o motor de pipeline `pddl` (o fluxo manifest → plan → execution), selecionado pela opção `PIPELINE_ENGINE`, cujo padrão é `pddl`. O antigo motor `legacy` está desativado: `backend/service.py` aceita apenas `pddl` (o antigo alias `pmv` é normalizado para ele, mas está depreciado: gera um aviso no log ao iniciar e será removido) e recusa qualquer outro valor; o código dele foi removido. Veja [architecture.pt-br.md](architecture.pt-br.md).

---

## Navegação

1. [Constituição Arquitetural](constitution.pt-br.md) — princípios inegociáveis e regras de qualidade, incluindo os princípios do ecossistema P1–P9 (seção 7), que dividem o trabalho entre o core, o SDK, a docstruct e a Toolbox. (Inglês: [English version](constitution.md))
2. [Especificação de Arquitetura](architecture.pt-br.md) — camadas, o motor de pipeline PDDL e o fluxo de processamento. (Inglês: [English version](architecture.md))
3. [Padrões de Design e Integração](patterns.pt-br.md) — padrões recorrentes e sua justificativa. (Inglês: [English version](patterns.md))
4. [Casos de Uso](use_cases.pt-br.md) — atores e operações visíveis ao usuário. (Inglês: [English version](use_cases.md))
5. [Endpoints e APIs](endpoints.pt-br.md) — a API REST, o painel web e o runtime AgentOS. (Inglês: [English version](endpoints.md))
6. [Suíte de Testes Automatizada](../tests/README.pt-br.md) — estratégia e cobertura de testes. (Inglês: [README](../tests/README.md))
7. [Execução com Docker](docker-compose.pt-br.md) — construções locais somadas às imagens prontas do GHCR (`main`, `main-slim`, `sha-<commit>`). (Inglês: [English guide](docker-compose.md))
8. [Ambiente de homologação (systemd timer)](homologacao-systemd.pt-br.md) — como as atualizações de homologação incorporam novas imagens do Docker automaticamente. (Inglês: [English guide](homologacao-systemd.md))
9. [Relatório de revisão técnica — PR #14](pr-14-review.pt-br.md) — achados classificados por severidade e uma lista de verificação de aceite para a mudança de pipeline PDDL/Agno. (Inglês: [English report](pr-14-review.md))
10. [Internacionalização (i18n)](i18n.pt-br.md) — o que é localizado, onde os arquivos de strings por locale ficam e guias passo a passo para adicionar strings, internacionalizar um arquivo e adicionar um novo locale. (English: [English guide](i18n.md))
11. [Harness de benchmark](bench.pt-br.md) — roda e pontua o core no Dr.DocBench (e em outros datasets) com `python -m scripts.bench`. (English: [English guide](bench.md))
12. [Benchmark Dr.DocBench](drbench.pt-br.md) — benchmark de provedores de extração de estrutura (Docling vs MinerU), métricas e resultados. (English: [English guide](drbench.md))
13. [Integração de ferramentas da Toolbox](toolbox_integration.pt-br.md) — como integrar ao core uma ferramenta nova da Toolbox: contrato HTTP, bibliotecas vs. capacidades da Toolbox e os dois cenários de integração. (English: [English guide](toolbox_integration.md))
14. [Registros de Decisão Arquitetural](adr/README.pt-br.md) — decisões que atravessam componentes (responsabilidades, execução remota, contratos, referências de artefatos, disponibilidade, modelo do manifesto e conversão para MathML e verbalização de fórmulas) e como propor uma nova. (English: [English version](adr/README.md))
15. [Auditoria de arquitetura, outubro de 2026](architecture/audit-2026-10.pt-br.md) — o que ainda está implementado duas vezes entre os componentes, as dependências operacionais restantes, as proteções arquiteturais e as métricas iniciais, com dono e destino para cada achado. (English: [English version](architecture/audit-2026-10.md))
16. [Inventário do modelo do processing manifest](architecture/manifest-model-inventory.pt-br.md) — cada classe e campo do manifesto classificados em documento, origem, processo e envelope, com os invariantes e as diferenças entre as cópias do core e da Toolbox (#203, etapa 5). (English: [English version](architecture/manifest-model-inventory.md))
17. [Migração dos dados do core, 0.1.0 para 0.2.0](data-migration-0.1.0-to-0.2.0.pt-br.md) — concluída antes da promoção para a 0.2.0; mantida como registro de como os downloads não expirados e seus registros foram migrados. (English: [English version](data-migration-0.1.0-to-0.2.0.md))

18. [Preparação e ativação de produção](production-systemd.pt-br.md) — configuração, promoção por digest, prontidão e rollback. (English: [English guide](production-systemd.md))

19. [Interface Telegram](telegram.pt-br.md) — criar e configurar o bot, testá-lo em conversa privada e fazê-lo responder em grupos e tópicos, incluindo o modo de privacidade. (English: [English guide](telegram.md))

20. [Fluxo local de testes](testing.pt-br.md) — os comandos `make` suportados, tempos de linha de base, timeouts e artefatos da CI para o ciclo de editar–testar–corrigir. (English: [English version](testing.md))
21. [Baseline de qualidade arquitetural, novembro de 2026](architecture/quality-baseline.pt-br.md) — a instrumentação reproduzível e as primeiras medições da #656: tamanho, complexidade, dependências entre componentes, duplicatas estruturais e hotspots do core, SDK, docstruct, backend e frontend, com o snapshot legível por máquina. (English: [English version](architecture/quality-baseline.md))
22. [Classificação de duplicatas e consolidações, novembro de 2026](architecture/duplication-consolidation.pt-br.md) — PR 2 da #656: a triagem dos grupos do baseline, as consolidações implementadas desde então e os candidatos restantes com seus riscos. (English: [English version](architecture/duplication-consolidation.md))
23. [Otimização da suíte de testes](testing/optimization.pt-br.md) — PR 1 da #644: o baseline reproduzível das suítes da aplicação, docstruct, SDK e core, a comparação de paralelismo, os testes mais lentos e os limites da medição. (English: [English version](testing/optimization.md))
24. [Sobreposição de cobertura e candidatos à redundância](testing/overlap.pt-br.md) — PR 2 da #644: os contextos de cobertura por teste, a matriz de Jaccard, a subsunção de cobertura por assinatura e por que nenhum teste é removido apenas com evidência de cobertura. (English: [English version](testing/overlap.md))
25. [Mutation testing e subsunção de testes](testing/mutation.pt-br.md) — PR 3 da #644: o experimento limitado de mutação em `flood` e `equations`, os três mutantes sobreviventes de fronteira, a matriz de subsunção e seu custo-benefício. (English: [English version](testing/mutation.md))
26. [Resultados da otimização de testes](testing/optimizations.pt-br.md) — PR 4 da #644: as especificações de campo em cache que reduziram o tempo da suíte da docstruct, os três testes de fronteira que elevaram o mutation score do `flood_guard` para 100% e a comparação medida antes/depois. (English: [English version](testing/optimizations.md))
27. [Seleção de testes orientada pela arquitetura (modo observação)](testing/impact-selection.pt-br.md) — a matriz de dependências da #644, as regras por caminho e o job de CI somente observação que registra quais suítes uma alteração deveria acionar. (English: [English version](testing/impact-selection.md))
28. [Variabilidade do baseline e sobreposição exaustiva](testing/variability.pt-br.md) — as medianas e faixas de três execuções e a diferença entre a análise exaustiva de subsunção por assinatura e a busca de similaridade limitada por cap. (English: [English version](testing/variability.md))
29. [Experimento de CI: baseline, paralelo e seleção em observação](testing/ci-experiment.pt-br.md) — a primeira comparação de tempo de parede e job-minutes antes e depois da #762, com a decisão de manter a suíte completa como gate. (English: [English version](testing/ci-experiment.md))
30. [Baseline de desempenho, fatia de viabilidade do 0.3.0](performance.pt-br.md) — a instrumentação da fase 0 da #370 (registros por estágio e de cache no log, fila e chamadas de modelo via `GET /api/v1/metrics`), o corpus de quinze documentos registrado por hash e contagem de páginas, os comandos que repetem a medição e os limites do registro. (English: [English version](performance.md))
30. [Localização do runtime da Toolbox e primeiras fatias de migração](architecture/toolbox-runtime-placement.pt-br.md) — o inventário de fontes, as fronteiras de bibliotecas/implantação e os critérios de migração operacional da ADR-0032 (#913). (English: [English version](architecture/toolbox-runtime-placement.md))
31. [Consumidor remoto de normalização](architecture/norm-fix-consumer.pt-br.md) — invariantes dos lotes, aceite, retomada, upgrade e medições da #929. (English: [English version](architecture/norm-fix-consumer.md))
32. [Inventário causal e baseline do planejamento](architecture/causal-planning-inventory.pt-br.md) — quais regras Python decidem hoje a composição dos workflows, classificadas, com o baseline medido de onde a #934 parte (ADR-0037). (English: [English version](architecture/causal-planning-inventory.md))
33. [Piloto do planejamento causal: fórmulas](architecture/causal-planning-formulas.pt-br.md) — a família de fórmulas no perfil causal: fragmentos de produção, os fatos e sua evidência, o snapshot do catálogo, o planejamento com Fast Downward, o contrato do plano e seu validador independente, o ciclo fechado, seus checkpoints e retomada, e o que ainda não está ligado (#934 PRs 2, 3a, 3b e 3c-1). (English: [English version](architecture/causal-planning-formulas.md))
34. [Comparação dos perfis 2.4 e causal](architecture/causal-planning-comparison.pt-br.md) — o método que compara os dois perfis nos casos diferenciais: cenários com catálogo versionado, indisponibilidade e falhas, o comparador semântico e os campos voláteis que ele nunca pode usar para esconder uma diferença de acessibilidade, e as chamadas contadas por família, fase, tentativa e resultado aceito (#934 PR 4a, #1010). (English: [English version](architecture/causal-planning-comparison.md))
35. [Especificação semântica do consumo lógico](architecture/core640-semantic-spec.pt-br.md) — as decisões S1–S5 ratificadas em 2026-12-14 para a #640 (unicidade, retenção limitada, perfil/rollback, restore e artefatos) e o que ainda falta qualificar.

---

## Arquitetura PDDL + Agno

O pipeline baseado em planejamento e sua incorporação são documentados separadamente:

1. [O pipeline PDDL — Agno, manifest, PDDL e execução nominal](pddl_pipeline.pt-br.md) — o ciclo mínimo `documento → manifest → plano PDDL → relatório de execução → documento canônico` e como o Agno coordena as ferramentas determinísticas. (English: [English version](pddl_pipeline.md))
2. [Plano de incorporação PDDL + Agno](plano_incorporacao_pddl_agno.pt-br.md) — o plano bloco a bloco usado para trazer a camada de planejamento ao código-base. (English: [English plan](plano_incorporacao_pddl_agno.md))
3. [Algoritmos de docstruct](docstruct_algorithms.pt-br.md) — como funcionam os algoritmos determinísticos (fusão multi-provider / Tree Differ, auditoria canônica, classificação de regiões, re-inferência) e como os agentes os invocam. (English: [English version](docstruct_algorithms.md))
4. [Ordem de leitura por XY-cut em páginas multicoluna](reading_order_xycut.pt-br.md) — etapa opcional da fusão que corrige a ordem de leitura em páginas multicoluna: o problema, os portões, como ligar, o experimento em lote pequeno no Dr.DocBench e as limitações. (English: [English version](reading_order_xycut.md))
---

## Diagramas UML (PlantUML)

Cada diagrama é um auxílio visual; a descrição vinculada resume seu conteúdo em texto.

1. **Arquitetura:** [architecture/architecture.puml](architecture/architecture.puml) — componentes do motor PDDL, os frontends e os serviços de Toolbox e IA que eles chamam.
2. **Sequência de Processamento:** [sequence/document_processing_sequence.puml](sequence/document_processing_sequence.puml) — fluxo passo a passo de uma conversão de documento: extração do manifesto na Toolbox, planejamento, execução do plano e exportação.
3. **Máquina de Estados da Tarefa:** [state_machine/task_state_machine.puml](state_machine/task_state_machine.puml) — ciclo de vida de uma tarefa de processamento (processando, concluída, erro, cancelada).
4. **Casos de Uso:** [use_cases/use_cases.puml](use_cases/use_cases.puml) — atores e as principais operações visíveis ao usuário.
5. **Dependências entre Componentes:** [architecture/dependencies.puml](architecture/dependencies.puml) — quais entre core, SDK, docstruct e Toolbox podem depender de quais, e os testes que proíbem as outras direções. Texto: [architecture/dependencies.pt-br.md](architecture/dependencies.pt-br.md).
6. **Chamada Remota com Failover:** [sequence/remote_failover_sequence.puml](sequence/remote_failover_sequence.puml) — como o SDK repete, faz failover entre deploys independentes da Toolbox e reporta uma falha, sem fallback local. Texto: [sequence/remote_failover_sequence.pt-br.md](sequence/remote_failover_sequence.pt-br.md).

---

## Escopo Abrangido

- **`backend/`** — Lógica de negócio agnóstica da interface.
  - `core/` — a camada de planejamento: `manifest/` (extração Informacional-Estrutural pela Toolbox → `processing-manifest.json`), `planning/` (PlannerAgent → problema PDDL e `nominal-plan.json`), `execution/` (Executor via Agno Workflow → `execution-report.json`).
  - `agents/` — o orquestrador PDDL e os agentes que ele usa (`VisionAgent`, `DataAgent`).
  - `api/` — a API REST standalone (jobs, download, history, health).
  - `pipeline/` + `export/` — construção, validação e renderizadores de formato do documento canônico.
  - `ai/`, `services/`, `tools/` — registro de modelos Agno e prompts, serviços de infraestrutura (cache, queue, history, cleanup, email, tokens) e utilidades compartilhadas.
- **`frontend/`** — Clientes da API: bot do Telegram (`frontend/telegram/`), painel web (`frontend/web/`), CLI (`frontend/cli/`), o cliente compartilhado `frontend/clients/api_client.py` e o runtime AgentOS (`frontend/agent_os.py`).
- **`infra/`** — Dockerfile e configurações do Docker Compose.
- **`tests/`** — Suíte de testes unitário e de integração (`pytest`).

---

## Matriz de Rastreabilidade

- **Casos de Uso para Implementação:** [use_cases.pt-br.md](use_cases.pt-br.md)
- **Padrões de Design e Evolução:** [patterns.pt-br.md](patterns.pt-br.md)
- **Estratégia e Cobertura de Testes:** [../tests/README.pt-br.md](../tests/README.pt-br.md)
