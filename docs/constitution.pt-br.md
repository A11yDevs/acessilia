# Constituição Arquitetural

Também disponível em **inglês (EUA)**: [English version](constitution.md)

- **Versão:** 5.0.1 (2026-12-26). Veja no [histórico de alterações](#9-histórico-de-alterações)
  como as versões são numeradas.

## 1. Propósito
Entregar a conversão de documentos e imagens para formatos acessíveis por meio de:
- **Extração e planejamento determinísticos** (ordenação e validação de tarefas baseada em PDDL)
- **Processamento de IA multiagente** (agentes especializados coordenados pelo Agno para visão, dados e descrições)
- Descrições de alta qualidade em inglês (EUA) ou português brasileiro (determinadas pelo locale do usuário)
- Uma experiência de usuário simples, com degradação progressiva em falhas de IA, por canais intercambiáveis: Telegram, painel web e linha de comando

## 2. Princípios inegociáveis
1. Alinhamento ao código-fonte: cada regra desta constituição deve ser rastreável até módulos reais.
2. Acessibilidade em primeiro lugar: todas as saídas devem suportar leitores de tela e estrutura semântica.
3. Tolerância a falhas: o sistema deve se degradar graciosamente com fallback textual quando a IA falha. A degradação é uma decisão de negócio visível e documentada. Uma capacidade operacional nunca cai silenciosamente para outra implementação (princípios P4 e P6).
4. Operação configurável: o comportamento deve ser dirigido por variáveis de ambiente e pastas locais. A configuração escolhe onde as capacidades rodam (por exemplo, o endpoint da Toolbox); ela não implica execução local (P4).
5. Extração determinística primeiro: PDFs com base textual devem preferir extração determinística antes de invocar IA. A extração determinística roda como capacidade da Toolbox, e não como executor operacional local no core (P4). Emendado pela [ADR-0028](adr/0028-operational-execution-in-the-toolbox.pt-br.md).
6. Determinismo e inteligência híbridos: o sistema combina planejamento determinístico (processamento PDDL, geração do manifesto) com execução dirigida por IA para garantir confiabilidade e flexibilidade. Funções determinísticas são a fonte de verdade; LLMs fornecem interpretação e descrição.
7. Validação reproduzível no CI: antes do merge, o gate automatizado de CI deve aprovar as suítes de testes aplicáveis no Python 3.12, com dependências instaladas a partir dos lockfiles versionados (seção 3.7). Antes da publicação, a imagem de produção deve ser construída, iniciar e passar no smoke test de saúde da API. A imagem de produção não precisa incluir dependências de teste nem a suíte completa.
8. **Documentação com prioridade ao inglês e português brasileiro como língua oficial secundária**: todo o código-fonte (identificadores, comentários, docstrings, mensagens de log), documentação Markdown, issues, pull requests e mensagens de commit devem ser escritos em inglês — a língua obrigatória e autoritativa. O português brasileiro é a língua oficial secundária: desejável para toda a documentação, e todo espelho `*.pt-br.md` deve ser atualizado no mesmo PR sempre que sua fonte em inglês mudar. Em caso de divergência, a versão em inglês é autoritativa. Tradução e suporte a outras línguas é um objetivo secundário importante (internacionalização/i18n), voltado a uma audiência-alvo ampla e inclusiva; conteúdo localizado em outras línguas é bem-vindo, mas nunca bloqueia um merge. Conteúdo voltado ao usuário (mensagens do Telegram, saída renderizada, prompts para os modelos de IA) deve ser localizado conforme o locale do usuário — incluindo inglês e português brasileiro, e estendido a outras línguas conforme o esforço de i18n avança. Materiais educacionais são um domínio prioritário para a internacionalização: devem ser produzidos na língua da audiência sempre que possível, com inglês e português brasileiro como as línguas primárias suportadas.

## 3. Regras de qualidade arquitetural
1. Separação de camadas (atualizada para a arquitetura PDDL + multiagente Agno):

   a. **Camada de interface:**
      - Handlers e middlewares do Telegram
      - Endpoints de CLI (comandos manifest, plan, run, benchmark)
      - Rotas web FastAPI

   b. **Camada de orquestração:**
      - `core/execution/` – agente executor; aplica planos PDDL com Agno Workflow
      - `core/planning/` – PlannerAgent; gera problemas PDDL e valida planos
      - `core/manifest/` – InformationalStructuralAgent; extrai o manifesto de processamento

   c. **Camada de agentes (multiagente Agno):**
      - VisionAgent (Agno) – descrições de imagens
      - DataAgent (Agno) – representação textual de tabelas e fórmulas

   d. **Pipeline canônico:**
      - `pipeline/` – construção e validação do documento canônico
      - Filtros de AST do Pandoc para acessibilidade: transformações puras em `docstruct.export.filters`, aplicadas por `export/pandoc_exporter.py` (o Pandoc em si roda na Toolbox)
      - `export` – gate de exportação e chamadas à Toolbox que renderizam as saídas
      - `schemas/` – schemas JSON/PDDL de manifesto, plano e relatório de execução

   e. **Persistência e suporte:**
      - `services/` – cache, fila, histórico, limpeza
      - `ai/` – registro de modelos Agno e templates de prompt
2. Configuração centralizada em [backend/config/settings.py](../backend/config/settings.py).
3. Toda operação potencialmente demorada deve ser assíncrona no runtime do bot.
4. As validações de arquivo devem acontecer antes do pipeline de IA.
5. A persistência de histórico deve registrar o início e o fim da conversão.
6. O documento canônico é a fonte de verdade de todo formato exportado.
7. Estratégia de testes:
   - **Desenvolvimento local:** execute os testes relevantes durante a implementação
     (`make test-file` e `make test-failed`), depois `make test-all` antes de
     abrir um pull request. Veja o [fluxo de testes](testing.pt-br.md).
   - **Gate de CI:** antes do merge, os testes unitários, de regressão, contrato
     e integração aplicáveis devem passar em [.github/workflows/ci.yml](../.github/workflows/ci.yml).
     O CI usa Python 3.12, verifica o `uv.lock` da raiz com `uv lock --check` e
     instala o ambiente a partir dele com `uv sync --locked --extra dev`.
     Executa as suítes principal e da biblioteca do core, da docstruct e do SDK nesse ambiente da
     raiz e rejeita testes pulados inesperadamente. Jobs adicionais de isolamento
     instalam docstruct, SDK e core a partir dos próprios lockfiles verificados,
     com `--no-editable`, e executam suas suítes.
   - **E2E:** testes marcados como `e2e` exigem uma Toolbox ou API do Core em
     execução, conforme o caso, e rodam separadamente do gate regular de merge.
     O job condicional de E2E em [.github/workflows/scheduled-tests.yml](../.github/workflows/scheduled-tests.yml)
     roda quando `TOOLBOX_BASE_URL` ou `CORE_BASE_URL` está configurada;
     desenvolvedores também podem executá-los explicitamente contra um
     ambiente configurado.
   - **Imagem de produção:** [infra/Dockerfile](../infra/Dockerfile) instala as
     dependências de runtime a partir do mesmo `uv.lock` da raiz, sem
     dependências de desenvolvimento nem a suíte de testes. Antes da publicação,
     [.github/workflows/delivery.yml](../.github/workflows/delivery.yml) e
     [.github/workflows/release.yml](../.github/workflows/release.yml) constroem
     a imagem, iniciam sua API e verificam `/api/v1/health`. Essas verificações
     operacionais por smoke tests complementam o gate de testes do CI.
   - Preserve os testes de regressão dos agentes existentes. A medição e a
     publicação da cobertura são acompanhadas na [#366](https://github.com/A11yDevs/acessilia/issues/366);
     o CI ainda não impõe um limite mínimo de cobertura.

## 4. Contratos de domínio
1. Ciclo de vida do processamento de documentos (estendido para a fase de planejamento):
   - **Fase de extração:** documento → InformationalStructuralAgent (estrutura extraída na Toolbox) → processing-manifest.json
   - **Fase de planejamento:** manifesto + restrições de domínio → PlannerAgent → nominal-plan.json
   - **Fase de execução:** plano + manifesto → executor (Agno Workflow) → execution-report.json
   - **Geração canônica:** resultados da execução → documento canônico (acessível)
   - **Fase de exportação:** documento canônico → renderizadores e adaptadores de exportação → artefatos de saída (txt/docx/pdf/pdf_ua/html/mp3), empacotados num zip
2. Contratos de manifesto de processamento e de plano:
   - O manifesto de processamento (1.1+) define regiões, tipos e obrigações de processamento
   - O domínio PDDL (v2.2+) codifica dependências e restrições de ordem entre tarefas
   - O plano é saída determinística do planejador (backend interno ou fast-downward)
   - O relatório de execução valida a aderência ao plano e registra o resultado das tarefas
3. O modo de processamento muda o comportamento dos prompts e da verbosidade. Os valores aceitos são `detalhado`, `medio` (com `normal` como alias), `baixo` e `ocr`; um valor desconhecido cai para `medio`. Eles correspondem aos prompts em `libs/core/src/acessilia_core/agents/prompts` e aos perfis de verbosidade em `docstruct.profiles`.
4. A extração é híbrida: extração de texto determinística primeiro, depois visão por IA para páginas escaneadas ou sem texto e para entradas de imagem (veja o princípio 2.5).
5. Os caches de página e de arquivo são otimizações, não fonte de verdade.
6. Os renderizadores só devem consumir dados canônicos validados.
7. Invariantes do planejador:
   - A geração do problema PDDL é determinística (sem envolvimento de LLM)
   - Sem plano válido não há execução: o trabalho no escopo do planejamento só roda sob um plano que passou na validação. Uma falha de planejamento faz o job falhar (seção 5.5)
   - O bootstrap (aquisição dos fatos que formulam o problema) antecede o planejamento e está fora desta regra. Exceções registradas em ADR aceita, como a [ADR-0036](adr/0036-formula-conversion-invalidation.pt-br.md), mantêm seu próprio escopo (DN-01, [#1068](https://github.com/A11yDevs/acessilia/issues/1068))

## 5. Resiliência e segurança operacional
1. Retry de rede para canais externos (Telegram/OpenRouter/Ollama).
2. Lock de processo em [frontend/run.py](../frontend/run.py) para impedir várias instâncias no mesmo host.
3. Limpeza periódica de arquivos temporários para evitar crescimento descontrolado do disco.
4. Desligamento consistente, com atualização do status das tarefas e do histórico.
5. Resiliência do planejamento PDDL:
   - Sem plano válido não há execução. Cada falha abaixo faz o job falhar de forma explícita, com a causa registrada no job
   - Timeout do planejador: a chamada ao planejador externo (fast-downward) tem limite de tempo; excedê-lo faz o job falhar
   - Problema inválido: se a geração manifesto → PDDL ou a validação falhar, o job falha
   - Queda do planejador: se o backend de planejamento configurado falhar, o job falha; não há troca automática para outro backend
   - A recuperação limitada pode produzir um novo plano válido dentro dos orçamentos de replanejamento; ela nunca autoriza execução sem plano
6. Indisponibilidade da Toolbox: a disponibilidade vem de réplicas da Toolbox atrás de um balanceador, com retries limitados no SDK para chamadas idempotentes ([ADR-0006](adr/0006-availability-and-failover.pt-br.md)). Quando uma capacidade continua indisponível, a etapa falha ou se degrada de forma visível, e a causa é registrada no job; não há fallback local.

## 6. Evolução arquitetural
1. Mudanças no pipeline devem atualizar os diagramas em docs/sequence e docs/state_machine, além dos documentos de visão geral da arquitetura.
2. Adicionar um novo agente Agno ou backend de planejamento exige:
   - Classe do agente em `core/agents/` ou `core/execution/`/`core/planning/`
   - Configuração em `config/settings.py` (seletor de modelo, timeouts)
   - Implementação do agente consumindo a classe base `agno.Agent`
   - Definições de ferramentas (para funções determinísticas como a extração do manifesto)
   - Arquivo de teste dedicado validando entradas, saídas e comportamento de fallback do agente
   - Atualizações em [architecture.pt-br.md](architecture.pt-br.md) e [patterns.pt-br.md](patterns.pt-br.md), e nos diagramas de sequência relevantes
   - Ao adicionar artefatos PDDL (novo domínio, novo planejador): atualizar `schemas/` e `core/planning/domains/`, além de `docs/pddl_pipeline.md`
3. Mudanças de PDDL/planejamento (schemas, domínio, backend do planejador):
   - Atualizações de domínio: modificar `core/planning/domains/domain_vX.Y.pddl` e incrementar a versão
   - Mudanças de schema: atualizar `schemas/processing_manifest.schema.json`, `schemas/nominal_plan.schema.json`, `schemas/execution_report.schema.json`
   - Backend do planejador: registrar em `core/planning/models.py` (enum PlannerBackend)
   - Validação: rodar `pytest tests/test_pddl_planning.py` (geração do plano) e `pytest tests/test_agno_executor.py` (execução)
   - Documentação: atualizar `docs/pddl_pipeline.md` com novos exemplos
4. Mudar o schema canônico ou os renderizadores exige atualizações em [README.pt-br.md](../README.pt-br.md), [architecture.pt-br.md](architecture.pt-br.md), [tests/README.pt-br.md](../tests/README.pt-br.md) e nos diagramas PlantUML.
5. Regressão de acessibilidade é tratada como defeito crítico.
6. Adicionar uma capacidade ou provider da Toolbox segue a seção 4 de [toolbox_integration.pt-br.md](toolbox_integration.pt-br.md), e decide onde cada parte do código fica com o guia do [ADR-0002](adr/0002-component-responsibilities.pt-br.md#decisão).
7. Uma decisão que muda responsabilidades ou dependências entre o core, o SDK, a docstruct e a Toolbox, que muda um contrato público, ou que abre uma exceção à seção 7, é registrada como ADR em [docs/adr/](adr/README.pt-br.md) antes da mudança ou junto com ela.

## 7. Princípios arquiteturais do ecossistema

Estes princípios regem como os quatro componentes do ecossistema dividem o
trabalho: o core (`libs/core`), o SDK (`libs/sdk`), a docstruct
(`libs/docstruct`) e a [Acessilia Toolbox](https://github.com/A11yDevs/acessilia-toolbox).
Cada um aponta para o ADR que o detalha e diz como a conformidade é verificada.
Uma exceção exige um ADR com justificativa, escopo, responsável e critério de
saída ([processo de ADR](adr/README.pt-br.md#processo)), revisado pelos donos
dos componentes afetados.

**Em uma frase:** o core decide e orquestra; o SDK fornece interfaces e acesso;
a docstruct implementa algoritmos estruturais reutilizáveis; a Toolbox executa
capacidades operacionais.

1. **P1 — Um dono por funcionalidade.**
   - **Regra:** cada funcionalidade tem um único dono arquitetural e uma
     implementação de referência. Interfaces Python, REST e MCP podem expor a
     mesma implementação; os componentes reutilizam bibliotecas compartilhadas
     em vez de copiar código.
   - **Detalhe:** [ADR-0002](adr/0002-component-responsibilities.pt-br.md).
   - **Verificado por:** revisão, com o checklist de conformidade do template
     de pull request, e o inventário de duplicações da
     [auditoria de outubro de 2026](architecture/audit-2026-10.pt-br.md).
2. **P2 — Separação de responsabilidades.**
   - **Regra:** o core reúne agentes, planejamento, estratégias, políticas e
     fluxos. O SDK reúne contratos, clientes, adaptadores, referências de
     artefatos e acesso ao contrato publicado da Toolbox, sem dependências
     pesadas obrigatórias. A docstruct reúne algoritmos estruturais
     determinísticos e independentes de infraestrutura. A Toolbox reúne o
     runtime operacional, providers, conversão, renderização, OCR, validação,
     artefatos, jobs, sidecars e interfaces REST/MCP.
   - **Detalhe:** [ADR-0002](adr/0002-component-responsibilities.pt-br.md).
   - **Emendado por:** [ADR-0028](adr/0028-operational-execution-in-the-toolbox.pt-br.md).
   - **Verificado por:** revisão, com o guia "onde fica o código novo?".
3. **P3 — Dependências direcionais.**
   - **Regra:** core → SDK, módulos de contrato da docstruct; SDK → o contrato
     publicado da Toolbox; runtime da Toolbox → docstruct; docstruct → nada do
     ecossistema. Sem dependências circulares e sem dependência dos detalhes
     internos de outro componente.
   - **Detalhe:** [ADR-0002](adr/0002-component-responsibilities.pt-br.md).
   - **Emendado por:** [ADR-0028](adr/0028-operational-execution-in-the-toolbox.pt-br.md).
   - **Verificado por:** `tests/test_architecture_layers.py`,
     `libs/docstruct/tests/test_purity.py` e `libs/sdk/tests/test_purity.py`.
4. **P4 — Core leve, execução remota.**
   - **Regra:** operações que exigem dependências pesadas ou infraestrutura
     especializada rodam na Toolbox. A política de produção é `remote_only`. O
     core não acrescenta fallbacks locais nem instala dependência pesada só
     para oferecer um.
   - **Detalhe:** [ADR-0003](adr/0003-remote-only-operational-capabilities.pt-br.md).
   - **Verificado por:** revisão e o `tests/test_architecture_layers.py`,
     que falha se o core ou o `backend/` importar o pacote da Toolbox, ou se
     o core, o `backend/` ou o `frontend/` importar uma biblioteca
     operacional. Ele não tem lista de
     exceções: uma exceção exige uma ADR, e uma lista de exceções, depois de
     criada, só pode diminuir.
5. **P5 — Processamento orientado a referências.**
   - **Regra:** artefatos persistidos são processados onde estão armazenados e
     trafegam como referências `ArtifactRef` tipadas e opacas. A materialização
     é explícita e verificada; as referências são imutáveis e têm escopo.
   - **Detalhe:** [ADR-0015](adr/0015-artifact-reference-v1.pt-br.md), que
     substitui a ADR-0005. O escopo por referência é um desvio registrado até
     o `artifact/reference@2`
     ([acessilia-toolbox#146](https://github.com/A11yDevs/acessilia-toolbox/issues/146)).
   - **Verificado por:** testes do SDK (`libs/sdk/tests/test_failover.py`,
     `libs/sdk/tests/test_reference.py`) e o modelo gerado do
     `artifact/reference@1`, conferido contra o schema publicado por
     `tests/test_sdk_bindings.py`.
6. **P6 — Confiabilidade sem duplicação operacional.**
   - **Regra:** a disponibilidade vem de infraestrutura redundante (réplicas
     atrás de um balanceador, compartilhando o armazenamento), timeouts,
     retries limitados e tratamento explícito de falhas, e não de executores
     duplicados no core. Não há fallbacks silenciosos.
   - **Detalhe:** [ADR-0006](adr/0006-availability-and-failover.pt-br.md).
   - **Verificado por:** testes de failover do SDK e um teste ponta a ponta com
     réplicas, previsto.
7. **P7 — Uma fonte de verdade por contrato.**
   - **Regra:** a docstruct é dona dos modelos e schemas documentais canônicos.
     A Toolbox é dona dos contratos operacionais da API (`ArtifactRef`, jobs,
     capacidades). O SDK consome os contratos da Toolbox, de preferência
     gerados. O core usa os contratos públicos sem redefini-los.
   - **Detalhe:** [ADR-0004](adr/0004-single-source-of-truth-for-contracts.pt-br.md).
   - **Verificado por:** `scripts/check_capability_contract.py`, para os
     contratos operacionais que o SDK consome (IDs de capacidade, versões
     exatas, providers). A propriedade dos modelos canônicos é verificada na
     revisão e pelo inventário de duplicações da #152.
8. **P8 — Evolução incremental.**
   - **Regra:** refatorações são pequenas e verificáveis. Extrair e reutilizar
     código antes de substituí-lo. Não misturar mudanças arquiteturais e
     comportamentais num mesmo pull request. Novas capacidades mantêm
     algoritmos, políticas e execução separados.
   - **Verificado por:** revisão e os testes de regressão, contrato e
     integração exigidos pela seção 3.7.
9. **P9 — Rastreabilidade e compatibilidade de contratos.**
   - **Regra:** contratos públicos são versionados e testados. Transformações
     documentais preservam proveniência. Os resultados identificam as versões
     relevantes de algoritmos, providers e parâmetros. Mudanças estruturais
     preservam compatibilidade ou declaram sua migração.
   - **Detalhe:** constituição da Toolbox, princípios 9 e 12.
   - **Verificado por:** as versões exatas de contrato no SDK
     (`TOOLBOX_CAPABILITIES`) e `scripts/check_capability_contract.py`.

## 8. Documentos relacionados

- [Registros de Decisão Arquitetural](adr/README.pt-br.md)
- [Bibliotecas (`libs/`)](../libs/README.pt-br.md)
- [Integração com a Toolbox](toolbox_integration.pt-br.md)
- [Constituição da Acessilia Toolbox](https://github.com/A11yDevs/acessilia-toolbox/blob/main/docs/constitution.md)

## 9. Histórico de alterações

As versões seguem `MAJOR.MINOR.PATCH`:

- **MAJOR:** um princípio ou regra é acrescentado, removido ou muda de
  sentido, de modo que código ou documentos que estavam em conformidade podem
  deixar de estar.
- **MINOR:** um acréscimo compatível, como uma seção, um exemplo ou uma
  verificação nova.
- **PATCH:** redação, links e traduções, sem mudança de sentido.

O texto sem versão anterior a 2026-10-18 conta como **1.0.0**.

- **5.0.1 (2026-12-26):** o propósito cita Telegram, painel web e linha de comando
  como canais, em vez de apresentar o Telegram como propósito (achado A10 do
  [quadro do G01](architecture/g01-disposition-ledger.md); decisão do mantenedor
  registrada em [#PRNUM](https://github.com/A11yDevs/acessilia/pull/PRNUM)).
  Nenhum princípio muda.
- **5.0.0 (2026-12-23):** o contrato 4.7 e a resiliência 5.5 proíbem a execução
  sem plano válido ([#1212](https://github.com/A11yDevs/acessilia/issues/1212),
  DN-01 na [#1068](https://github.com/A11yDevs/acessilia/issues/1068); decisão do
  mantenedor de 2026-12-23, registrada em
  [#1237](https://github.com/A11yDevs/acessilia/pull/1237)).
  Timeout do planejador, problema inválido ou queda do planejador agora fazem o
  job falhar, com a causa registrada. Isso retira as três saídas anteriores:
  execução sem plano, execução determinística e troca automática para o
  planejador interno. A regra muda de sentido e, portanto, exige uma versão
  maior. O código já se comportava assim; nenhum código muda.
- **4.0.0 (2026-12-14):** a P2, a P3 e o princípio 2.5 são emendados pela
  [ADR-0028](adr/0028-operational-execution-in-the-toolbox.pt-br.md) (#1219, #1068):
  a Toolbox passa a ser dona do runtime operacional, o SDK mantém contratos e
  acesso, o core depende apenas dos módulos de contrato da docstruct, e a
  extração determinística roda somente como capacidade da Toolbox. A emenda
  atinge a P2, a P3 e o item 5 da seção 2; a P5 da seção 7 (processamento
  orientado a referências) não muda, porque a ADR-0028 não a cita. Isso muda o
  sentido de princípios e, portanto, exige uma versão maior.
- **3.0.0 (2026-11-15):** o princípio 2.7 e a seção 3.7 substituem a exigência
  de executar a suíte completa em um container Docker pelo gate reproduzível
  de CI e pelas verificações de build, inicialização e saúde da API por smoke
  tests da imagem de produção (#190). Isso muda um princípio inegociável e,
  portanto, exige uma versão maior. A estratégia distingue desenvolvimento
  local, CI e E2E externo, preserva os testes de regressão, contrato e integração
  da P8, registra a instalação por lockfile entregue pela #405 / PR #539 e
  deixa a publicação de cobertura para a #366.
- **2.0.7 (2026-11-14):** a seção 4.3 passa a citar
  `libs/core/src/acessilia_core/agents/prompts` para os prompts dos modos, que o passo 2 da
  ADR-0016 moveu de `backend/ai/prompts`. Nenhum princípio muda.
- **2.0.6 (2026-11-09):** o "Verificado por" da P5 passa a citar os testes que
  agora existem para o `artifact/reference@1` (#185). Nenhum princípio muda.
- **2.0.5 (2026-11-09):** a seção 4.3 passa a citar `docstruct.profiles`
  para os perfis de verbosidade, já que a reexportação `verbosity_manager`
  do core foi removida (#191). Nenhum princípio muda.
- **2.0.4 (2026-11-09):** a seção 3.1 passa a citar `docstruct.export.filters`
  para os filtros de AST do Pandoc, já que o pacote de reexportação
  `export/filters` do core foi removido (#191). Nenhum princípio muda.
- **2.0.3 (2026-11-09):** a P5 passa a apontar a ADR-0015, que substitui a
  ADR-0005, o contrato passa a se chamar `artifact/reference@1`, e o escopo
  por referência fica registrado como desvio até o `@2`. Nenhum princípio
  muda.
- **2.0.2 (2026-10-20):** a P1 e a P4 passam a apontar as verificações que
  agora existem: o checklist de conformidade do template de pull request, a
  auditoria de outubro de 2026 e o teste de imports operacionais. Nenhum
  princípio muda.
- **2.0.1 (2026-10-19):** removidos o ReaderAgent e o EditorAgent da camada
  de agentes em 3.1 e da fase de extração em 4.1, junto com o motor legacy
  desativado ao qual pertenciam. Nenhum princípio muda.
- **2.0.0 (2026-10-18):** versão maior, porque os princípios 2.4 e 2.5 e o
  contrato 4.4 mudam de sentido. acrescentados os princípios arquiteturais do
  ecossistema P1–P9 (seção 7) e os ADRs que os detalham
  ([#152](https://github.com/A11yDevs/acessilia/issues/152)). Alinhados à
  execução remota os princípios 2.3–2.5, as descrições do ReaderAgent e dos
  filtros em 3.1, o contrato 4.4, a resiliência 5.6 e a evolução 6.6–6.7. Os
  números de versão e este histórico começam aqui. O espelho em português
  brasileiro passa a cobrir o documento inteiro.
- **1.0.0:** as revisões anteriores, sem versão; veja o histórico git deste
  arquivo.
