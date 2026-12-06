## Objective and authority

Deliver a separately installable client SDK and integrate one representative durable Toolbox operation for the Core 0.3.0 milestone. Apply release strategy v1.1, DN-01–DN-07 in [Core #1068] and DO-01–DO-08 in [Toolbox #255]. [Core #735] owns integrated release acceptance. The constitutions and accepted ADRs retain architectural authority. Proposed ADRs retain their status. Recording this plan does not authorize implementation or default enablement.

## Scope and delivery ownership

| Owner | Deliverable |
| --- | --- |
| Core #639 | The distributed client, its dependencies, bindings, entry points and aliases. Implement submission, authoritative status lookup, result retrieval, cancellation, typed errors and correlated delivery. Integrate with the Core-owned journal and prove HTTP interoperability against a compatible published Toolbox revision. |
| [Core #632] | Coordinate the public REST boundary, interoperable contracts and fixtures with their owners. REST is the primary supported transport. MCP HTTP remains a non-blocking evolution. |
| [Toolbox #255] | Own and publish the operational contracts. Own admission, durable operational authority, persistence, workers, attempts, fencing, resource accounting, cancellation, recovery, retention and terminal publication. Provide independently verifiable runtime and contract evidence. |
| [Core #640] | Own observation validation against the current operation, target and context; durable idempotent application of the logical effect; symbolic state; and bounded replanning. |
| [Core #804] | Identify actual consumers and migrate or retire their operational paths. Supply differential and path-retirement evidence used to complete the client split. |
| [Core #908] | Own the distinct logical contract identity, historical checkpoints and plan bindings, and explicit adapters where the slice crosses that boundary. |
| [Core #1003] | Own the existing typed-cancellation correction in the SDK and affected consumers. Reuse its implementation and regression evidence here. |

## SDK-01 — Recoverable operational identity

Require a recoverable operation identity and operation-to-command correlation **before first submission**. The Core component that owns the journal persists the correlation between the logical work and its remote operation. #639 owns the integration of that persistence boundary with the client and its recovery behavior. Workflow state, plan bindings and logical decisions remain under Core authority.

A journal read or write failure, a lost response, an unavailable or inconclusive authoritative lookup, or expiry does not by itself authorize a new identity. Distinguish a contractually authoritative proof of absence from inability to recover state. After uncertain admission, preserve the original identity and reconcile with the operational authority. If the identity cannot be recovered or correlation cannot be verified, suspend execution through this path and return an explicit unresolved outcome. Apply only the recovery actions permitted by the published contract and the Core workflow. A stale or expired lookup cannot stand in for proven pre-admission refusal.

The current journal can fall back to a fresh identity after a failed lookup. This risk was identified by source inspection and remains pending reproduction and correction. Add negative tests that inject journal read and persistence failures before submission and after remote admission, including restart after a lost response. Before admission, verify that the client cannot submit without recoverable identity. After possible admission, verify that a failed journal or lookup cannot trigger a new identity, a duplicate execution or a switch to an independent authority. See the [existing Core journal](https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/backend/services/operation_journal.py).

## SDK-02 — Client package and operational boundary

Classify each symbol by purpose and reachable consumer. Verify the installed distribution and the actual Core and CLI entry points, including aliases, fallback and recovery paths. #804 owns migration or retirement of operational consumers. #639 owns the distribution, dependencies, entry points, bindings and compatibility aliases after that migration.

| Surface in the current SDK | Disposition to verify |
| --- | --- |
| `operations/formula.py` | Formula composition, crop preparation, local geometry and LaTeX candidate ranking. Identify the consumers and retire client operational execution after migration. Preserve legitimate Core decisions. |
| `operations/fusion.py` | Dual extraction composition and local Docstruct fusion. #804 covers client and direct Core consumers. Verify the distributed client and aliases no longer reach that operation. |
| `operations/page_judge.py` | Operational render-and-judge composition. Retain thin remote bindings and relocate or retire the composition through #804. |
| `cli.py` | Public formula and judgement commands currently reach the operational modules. Test the actual executable and every retained command or alias. |
| `toolbox/clients/pdf.py` | Classify `plan_downscale` and `downscale_image` separately. The former reads dimensions and derives a size locally; the latter delegates rendering. Justify retained transport or boundary preparation, or route operational derivation through #804. Preserve input validation and legitimate no-op behavior. |
| `toolbox/results/layout.py` | Binding and validation for the structured-document boundary. Preserve justified Docstruct contract and vocabulary dependencies, with #908's distinct logical identity where applicable. |
| `runtime.py` | Sync bridge for client coroutines. Preserve legitimate caller integration; it is not a capability worker. |
| REST client, transport, catalogue, DTOs and artifact references | Preserve thin transport, serialization, binding validation and interoperable references. Apply the durable client's error and failover rules to every supported entry point. |

G04 requires isolated installation **and** behavioral verification that no operational document composition is reachable, directly or indirectly, in the distributed client. Inventory legitimate and transitional dependencies and preserve justified contract dependencies. For each alias retained, demonstrate routing to the supported remote path and document consumers, compatibility and exit criteria. G05 requires independent Toolbox and Docstruct boundaries with directional dependency guards. Reference the independently owned Toolbox runtime evidence.

## SDK-03 — Cancellation and compatibility

Reuse [Core #1003]. Preserve the contractual mapping for `409 operation_cancelled`, distinguish it from other conflicts and from a provider failure, and verify behavior with and without an existing local task-cancel marker. A cancelled operation must not be treated as recoverable failure or automatically cause an execution retry, endpoint failover, a secondary-provider call or a vision fallback.

Distinguish a **cancellation request** from the **terminal cancellation of an operation**, from **workflow cancellation**, and from **physical termination** of the worker or provider. Preserve authorized status queries and retrieval of the terminal outcome. A cancellation acknowledgement does not prove physical work ended or that capacity was released. Apply [ADR-0035] when cancellation races publication. Preserve legitimate later Core decisions for a still-active workflow under a valid plan. Such a decision is separate from automatically retrying or substituting the cancelled operation.

## SDK-04 — Operational authority and version compatibility

Consume the lifecycle contracts published through [Toolbox #255] and the fixtures coordinated by [Core #632]. Exercise the compatible Toolbox revision over real HTTP. Identified synchronous and asynchronous calls of the selected capability use the same operational authority. Prevent silent failover to endpoints with independent authorities, including across mixed versions. An endpoint that cannot participate in the same authority must not become an implicit route to new execution.

Preserve [ADR-0019]: `attempt_id` identifies an HTTP attempt. A transport retry preserves `operation_id` and is distinct from redelivery of a persisted result and a new operational attempt. The Toolbox decides whether a new operational attempt is safe and permitted. Require authoritative status and result recovery after response loss. Apply the published recovery, deduplication and expiry windows. Test both cross-mode directions, endpoint incompatibility, explicit expiry, and rollout and rollback with pending operations. Keep a compatible recovery path, drain pending work, or refuse unsupported transitions explicitly. Verify that no path silently reexecutes under either the original or a new identity. Distributed exactly-once execution is outside the contract.

## SDK-05 — Incremental delivery and independent acceptance

1. Inventory the package, compatibility surface and reachable consumers with #804. Retire operational paths from the distribution as the corresponding published capabilities and consumer evidence become available.
2. Reuse the #1003 cancellation correction. Agree interoperable fixtures with #632 and Toolbox #255 for success, conflicting identity, uncertain admission, lookup unavailability, expiry and cancellation. Use #908 adapters and historical fixtures only where the slice crosses the changed logical contract.
3. Verify the client against those fixtures independently. Use the published Toolbox revision to demonstrate real HTTP submission, query, retrieval, cancellation, supported mixed-version and cross-mode behavior, and compatibility for supported synchronous and public paths. Exercise journal failure, response loss, restart and supported transition or rollback without implicit reexecution.
4. Provide the correlated result and evidence to #640 and the integrated record in #735. The shared G07/G08 run exercises the actual planned capability, operational recovery, logical application and bounded replanning. #639 contributes client evidence. #640 owns the logical checks and #735 owns the shared run and integrated acceptance.

**Own acceptance for #639:** G04 requires the installed client, entry points and retained aliases to be free of operational document composition and tested under failure and recovery. G05 requires dependency guards and independent runtime evidence from the respective owners. G06 requires versioned contract and validator compatibility, including synchronous paths and the applicable historical adapters. The client contribution to G07 requires real HTTP interoperability with a compatible Toolbox revision, durable recovery, correlated result delivery, cancellation and absence of unintended execution. These are dependencies on deliverables and observed behavior. Formal closure of #255 or #640, the joint qualification outcome and release publication are separate from #639 closure.

The preliminary preferred candidate is `math.recognize@1` through `formula-recognizer`. Demonstrate actual remote recognition and a recoverable typed result with provider provenance. Preserve `obligations@2.4`, bootstrap and the accepted ADR-0036 behavior. `document.structure.extract` may qualify asynchronous bootstrap recovery while remaining a bootstrap operation. Keep the final capability, provider, versions, persistence, topology, retention, numeric limits, rollout and rollback policy, any complementary scenario and default enablement pending approval.

## SDK-06 — Historical traceability

Preserve the [November review](https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7081737028), the [0.3.0 milestone decision](https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7087286488) and the [reconstruction of the original PR plan](https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7087800078). The earlier body follows verbatim in its original language. It records the rationale and earlier criteria. The active scope above records the current dispositions.

| Former delivery | Reconciled disposition |
| --- | --- |
| PR 1 — Client SDK and MCP client | Retain client separation. Use the supported REST boundary and thin bindings. Retain tested aliases with an explicit compatibility and retirement policy. |
| PR 2 — Toolbox runtime and local compositions | Retain runtime independence. Track operational consumers and migration in #804, and distribution, dependency and alias removal in #639. |
| PR 3 — Asynchronous contracts and events | Reuse ADR-0019 transport identities and consume Toolbox-owned versioned REST lifecycle contracts and fixtures coordinated by #632. |
| PR 4 — Durable queue and workers | Transfer operational durability, admission, workers and recovery to Toolbox #255. Evaluate the approved alternatives there without assuming a broker or final technology. |
| PR 5 — Asynchronous Core coordinator | Keep client submission, tracking and correlated delivery in #639. Assign logical application and replanning to #640 and shared qualification to #735. |

Reconciliation baselines are Core `f5ee6c730158d0244be738ac91a797dc280e01b1` and Toolbox `9043b0b30f192339277468e410389829af01526c`. Record separately the versions exercised for qualification.

<details>
<summary>Previous issue body preserved verbatim — archived 2026-12-05 UTC</summary>

- **Previous title:** [Refactor][0.3.0] Separar Core/Toolbox SDKs e implementar execução assíncrona de capacidades
- **Previous body SHA-256 (UTF-8):** `7daa5783b4fb1d1f5ef45e5688e37661902f1e02b670836de2725d5944be1af6`
- **Last recorded body revision:** 2026-11-23T00:24:04Z

# [Refactor][0.3.0] Separar Core/Toolbox SDKs e implementar execução assíncrona de capacidades

> **Nota (2026-11-22):** o texto original desta issue perdeu as seções 4 e 5, cortadas após a tabela de responsabilidades. As duas foram reescritas e estão marcadas como acréscimo. Elas seguem o plano consolidado (#735) e as ADRs 0027–0029 propostas em #739. Onde houver conflito, prevalece a #735.
>
> **Atualização (2026-11-23), conforme a [revisão da #735](https://github.com/A11yDevs/acessilia/issues/735#issuecomment-7088189117):** o "Toolbox SDK" passa a ser o **runtime operacional da Toolbox**, cujo dono é a Toolbox. O padrão é um pacote interno, `acessilia_toolbox.operations`. Um `acessilia-toolbox-sdk` distribuído separadamente só será criado se surgir um consumidor externo concreto. Por isso, §2, §4 (PR 2), §5 e §8 foram ajustados.

## 1. Contexto e motivação

Esta issue especifica a **segunda etapa de refatoração do ciclo 0.3.0**, dando continuidade à #632 e preparando a arquitetura para os experimentos neuro-simbólicos da #619.

A primeira etapa estabelece fronteiras, contratos e responsabilidades arquiteturais. Esta etapa deverá materializar duas evoluções:

1. Separar fisicamente as bibliotecas de integração e de execução operacional.
2. Introduzir execução assíncrona de capacidades na Toolbox, preservando a coordenação dos workflows no Core.

A decisão arquitetural fundamental permanece:

> **The Core owns the workflow; the Toolbox owns capability execution.**

A Toolbox não deverá assumir planejamento estratégico, coordenação global de planos ou decisões de replanejamento.

**Issues relacionadas:** #632 (primeira etapa) e #619 (pesquisa neuro-simbólica).

## 2. Objetivos

- [ ] Separar fisicamente `acessilia-core-sdk` e o runtime operacional da Toolbox (`acessilia_toolbox.operations` por padrão, ou `acessilia-toolbox-sdk` se houver consumidor externo; ver §4, PR 2), com distribuição e testes independentes.
- [ ] Preservar a compatibilidade pública de `acessilia-sdk` por uma camada de transição.
- [ ] Introduzir contratos versionados de comandos, estados, resultados e eventos assíncronos.
- [ ] Implementar filas duráveis e workers na Toolbox para execução operacional de capacidades.
- [ ] Adaptar o coordenador de workflows do Core para acompanhar resultados assíncronos.
- [ ] Preservar os fluxos atuais de processamento e as interfaces Web, Telegram e CLI.

**Escopo de release:** todas essas atividades pertencem ao ciclo **0.3.0**, não à 0.4.0.

## 3. Arquitetura-alvo

```
Frontend / Backend API
          |
          v
CORE
  +-- PlanningEngine (PDDL / futuro LLM)
  +-- Workflow Coordinator
  |      +-- Estado lógico do workflow
  |      +-- Dependências e subplanos
  |      +-- Replanejamento
  |
  +-- Core SDK / ToolboxClient
          |
          v
Toolbox API (REST/MCP)
          |
          v
Capability Command
          |
          v
Fila de execução assíncrona
          |
          v
Toolbox Workers
  +-- Toolbox SDK
  +-- Docstruct
  +-- Providers
          |
          v
Execution Result / Event
          |
          v
Core Workflow Coordinator
```

### Responsabilidades

| Componente | Responsabilidade |
|---|---|
| Core | Planejamento, coordenação, estado lógico, delegação e replanejamento |
| Core SDK | Integração com a Toolbox, descoberta, submissão e acompanhamento |
| Toolbox API | Validação e publicação de comandos operacionais |
| Fila | Entrega durável e distribuição de comandos |
| Workers | Execução de capacidades, retries técnicos e resultados |
| Toolbox SDK | Funções operacionais reutilizáveis |
| Docstruct | Algoritmos e estruturas documentais independentes |

## 4. Escopo e PRs

> *Seção acrescentada em 2026-11-22 (o texto original se perdeu).*

A implementação será dividida em cinco PRs. Cada PR pode ser dividido em fatias menores, sempre ligadas a esta issue.

### PR 1 — `acessilia-core-sdk`: integração com a Toolbox

**Repositório:** `acessilia` (`libs/`)

- [ ] Criar o pacote `acessilia-core-sdk` com o que o Core e os clientes externos consomem: contratos, configuração, transporte, erros tipados, referências de artefato (ADR-0015) e failover (ADR-0006).
- [ ] Incluir o **cliente genérico de capacidades** da ADR-0027: descoberta do catálogo, `invoke(capability_id, versão, entradas, identificadores)`, progresso e cancelamento, por MCP sobre HTTP.
- [ ] Manter os clientes tipados existentes como wrappers finos sobre o cliente genérico, congelados (nenhum novo).
- [ ] Sem dependências pesadas obrigatórias (constituição, P2). Instalação e testes isolados no CI.

**Critérios de aceite:** o pacote é instalável e testável sozinho; o Core passa a importá-lo no lugar de `acessilia_sdk.toolbox`; `tests/test_architecture_layers.py` cobre os imports.

### PR 2 — Runtime operacional da Toolbox: funções operacionais reutilizáveis

**Repositório:** `acessilia-toolbox` (dono do runtime). Do lado do `acessilia`, só a remoção das operações e a camada de compatibilidade.

- [ ] Criar o runtime operacional **dentro da Toolbox**, por padrão como `acessilia_toolbox.operations` (Alternativa A da revisão da #735). Motivo: as operações migradas não têm consumidor fora do Core, dos benchmarks e dos testes. Só distribuir um `acessilia-toolbox-sdk` separado se surgir um consumidor externo concreto (Alternativa B).
- [ ] Mover para ele as operações hoje em `acessilia_sdk.operations` (`formula`, `fusion`, `page_judge`), expostas como capacidades compostas.
- [ ] Separar transformações puras (delegadas ao Docstruct, instalado em versão fixada) de operações de I/O (chamadas a providers).
- [ ] O runtime não pode planejar, coordenar workflows nem depender do Core ou do Core SDK.
- [ ] O Core deixa de executar essas operações em processo (ADR-0028), e o `acessilia-sdk` mantém só um alias depreciado durante a transição.

**Critérios de aceite:**
- o runtime é testável sem instalar o Core;
- as capacidades compostas produzem o mesmo resultado que as operações atuais (testes diferenciais);
- o CI impede dependências do runtime no Core ou no Core SDK.

### PR 3 — Contratos assíncronos versionados

**Repositórios:** `acessilia-toolbox` (dono do contrato, ADR-0004) e `acessilia`

- [ ] Definir comando, estado operacional, resultado e evento de uma execução de capacidade, **estendendo** o que já existe em vez de criar modelos paralelos:
  - `task_id`, `operation_id` e `attempt_id` e o cancelamento remoto (ADR-0019);
  - o journal de operações e os checkpoints do Core (ADR-0020);
  - o envelope de resultado e a proveniência da Toolbox.
- [ ] Definir o mapeamento para MCP (`_meta`, progresso, cancelamento, conforme a ADR-0027) e para REST.
- [ ] Definir estados operacionais e transições: aceito, em execução, concluído, falhou, cancelado. Mantê-los distintos dos estados lógicos do workflow (#632).
- [ ] Publicar schemas versionados e um fixture de contrato consumido pelo SDK (`scripts/check_capability_contract.py`).

**Critérios de aceite:** schemas publicados e versionados; testes de serialização e compatibilidade; um comando duplicado com o mesmo `operation_id` é reconhecido.

### PR 4 — Filas duráveis e workers na Toolbox

**Repositório:** `acessilia-toolbox`

- [ ] ADR sobre a Toolbox com estado: backend de fila, retenção, recuperação e segurança. Hoje a Toolbox se declara *stateless*.
- [ ] Submissão assíncrona de capacidades, com despacho para workers e retries técnicos limitados.
- [ ] Deduplicação por `operation_id`; recuperação de comandos em execução após falha de worker.
- [ ] Limites de concorrência e backpressure; cancelamento cooperativo.
- [ ] Modo síncrono, sem fila, mantido para desenvolvimento, testes e capacidades rápidas.
- [ ] Assíncrono **desabilitado por padrão** até a validação de durabilidade e recuperação (§6).

**Critérios de aceite:** testes de entrega duplicada, de morte de worker e de reinício da Toolbox sem perda de resultado; documentação de implantação e rollback.

### PR 5 — Coordenador do Core com resultados assíncronos

**Repositório:** `acessilia`

- [ ] O coordenador submete comandos e acompanha resultados e eventos pelo Core SDK, usando o journal da ADR-0020 para a correlação.
- [ ] Um resultado atualiza o estado lógico uma única vez por `operation_id`; resultados duplicados ou atrasados são ignorados (ADR-0029).
- [ ] O acompanhamento é retomado após reinício do Core.
- [ ] Os contratos públicos de jobs e as interfaces Web, Telegram e CLI permanecem compatíveis.

**Critérios de aceite:** testes de integração Core ↔ Toolbox no modo síncrono e no assíncrono; retomada após reinício; validação em staging.

## 5. Dependências e organização

> *Seção acrescentada em 2026-11-22 (o início do texto original se perdeu; os três parágrafos finais são originais).*

| PR | Escopo | Repositório | Prioridade | Dependência |
|---|---|---|---|---|
| PR 1 | `acessilia-core-sdk` + cliente genérico (MCP) | acessilia | P0 | ADR-0027; MCP sobre HTTP na Toolbox |
| PR 2 | Runtime operacional da Toolbox + operações compostas | acessilia-toolbox (dono), acessilia | P0 | ADR-0028 |
| PR 3 | Contratos assíncronos versionados | acessilia-toolbox, acessilia | P0 | ADRs 0019/0020/0027 |
| PR 4 | Filas duráveis e workers | acessilia-toolbox | P0 | PR 3; ADR da Toolbox com estado |
| PR 5 | Coordenador do Core assíncrono | acessilia | P0 | PR 1, PR 3, PR 4 |

Os PRs 1 e 2 poderão ser desenvolvidos em paralelo.

O PR 3 deverá estabelecer os contratos antes da integração dos PRs 4 e 5.

As alterações em Core e Toolbox deverão usar versões compatíveis dos contratos e evitar que um repositório dependa de alterações ainda não publicadas do outro.

## 6. Escopo e calendário da versão 0.3.0

**Esta issue será implementada no mesmo ciclo 0.3.0 da issue #632.**

A divisão em etapas não representa uma mudança de milestone.

A sequência sugerida é:

1. Concluir ou estabilizar os contratos e interfaces necessários da #632.
2. Separar os SDKs e definir os contratos assíncronos.
3. Implementar filas e workers na Toolbox.
4. Integrar o coordenador de workflows do Core.
5. Executar testes, validar em staging e preparar a publicação.

A data de publicação deverá considerar a conclusão das duas etapas e os testes de compatibilidade.

**A release não deverá ser publicada com execução assíncrona habilitada por padrão sem validação de durabilidade, recuperação e segurança operacional.**

## 7. Fora do escopo

- [ ] Transferir o coordenador dos workflows para a Toolbox.
- [ ] Implementar um segundo planejador ou executor estratégico na Toolbox.
- [ ] Introduzir planejamento neuro-simbólico completo ou HTN/HDDL.
- [ ] Implementar síntese dinâmica de capacidades por LLMs.
- [ ] Executar código gerado dinamicamente sem mecanismos próprios de segurança.
- [ ] Refatorar integralmente SDK e Docstruct para programação funcional e imutabilidade.
- [ ] Criar obrigatoriamente repositórios Git independentes para cada SDK.
- [ ] Substituir integralmente REST por MCP.
- [ ] Reescrever os frontends existentes.

A evolução funcional dos SDKs e do Docstruct será tratada em um ciclo posterior, conforme a orientação arquitetural estabelecida na #632.

## 8. Critérios gerais de conclusão

- [ ] `acessilia-core-sdk` é instalável e testável separadamente.
- [ ] O runtime operacional da Toolbox é testável separadamente, sem instalar o Core, e pertence à Toolbox.
- [ ] `acessilia-sdk` permanece funcional durante o período de compatibilidade.
- [ ] Docstruct continua independente.
- [ ] Os contratos assíncronos são versionados e compartilhados.
- [ ] A Toolbox executa capacidades por filas e workers.
- [ ] Comandos duplicados e falhas de workers são tratados corretamente.
- [ ] Estados operacionais e resultados são recuperáveis.
- [ ] O Core coordena workflows utilizando execução assíncrona.
- [ ] O acompanhamento lógico pode ser retomado após reinícios.
- [ ] Os contratos públicos de jobs permanecem compatíveis.
- [ ] Testes unitários, de integração e regressão estão aprovados.
- [ ] Existe documentação de implantação e rollback.
- [ ] A implementação está validada em staging.
- [ ] Os PRs estão vinculados a esta issue e à milestone 0.3.0.

## 9. Resultado esperado

Ao concluir esta segunda etapa, o Acessilia deverá possuir:

1. Dois SDKs fisicamente independentes e reutilizáveis.
2. Compatibilidade temporária com a interface anterior.
3. Contratos explícitos para execução assíncrona.
4. Capacidades executadas por workers da Toolbox.
5. Workflows coordenados e acompanhados pelo Core.
6. Recuperação e rastreabilidade de resultados operacionais.
7. Uma arquitetura preparada para planejamento hierárquico, replanejamento e composição dinâmica de capacidades.

A entrega deverá reduzir o acoplamento entre inteligência e execução, melhorar a escalabilidade operacional e preparar uma base verificável para os experimentos da issue #619.

**Princípio arquitetural final:**

> **The Core plans and coordinates. The Toolbox executes asynchronously.**

---

**Issues relacionadas:** #632 e #619 · Plano consolidado: #735  
**Ciclo/Milestone:** `0.3.0`  
**Tipo:** Refatoração arquitetural  
**Prioridade:** Alta  
**Repositórios:** `A11yDevs/acessilia` e `A11yDevs/acessilia-toolbox`  
**Labels sugeridas:** `refactor`, `architecture`, `enhancement`



</details>

[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #632]: https://github.com/A11yDevs/acessilia/issues/632
[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #804]: https://github.com/A11yDevs/acessilia/issues/804
[Core #908]: https://github.com/A11yDevs/acessilia/issues/908
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Toolbox #255]: https://github.com/A11yDevs/acessilia-toolbox/issues/255
[ADR-0019]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0019-operation-identifiers-and-cancellation.md
[ADR-0035]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0035-cancellation-publication-boundary.md
