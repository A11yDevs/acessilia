# 0006. Disponibilidade por réplicas; failover no SDK como mecanismo secundário

Também disponível em **inglês (EUA)**: [English version](0006-availability-and-failover.md)

- **Status:** Aceito
- **Data:** 2026-10-18
- **Revisão:** v2 — adendos piloto A04–A05, 2026-12-06
- **Ratificação:** Ratificados explicitamente pelo mantenedor em 2026-12-06 somente para o perfil piloto limitado.
- **Componentes:** core, SDK, Toolbox, infraestrutura
- **Issues:** [#150](https://github.com/A11yDevs/acessilia/issues/150), [#152](https://github.com/A11yDevs/acessilia/issues/152) (P6)

> **Precedência no piloto:** Os [adendos v2](#v2--adendos-piloto-ratificados-2026-12-06)
> qualificam as cláusulas de mecanismo principal/estado compartilhado e failover
> secundário somente para o piloto explicitamente adotado. A decisão original e
> sua auditoria abaixo ficam preservadas como histórico e continuam aplicáveis
> fora desse escopo.

## Contexto

Sem os fallbacks locais
([ADR-0003](0003-remote-only-operational-capabilities.pt-br.md)), o core
depende de a Toolbox estar acessível. A Toolbox já foi pensada para ser
stateless: os artefatos ficam em armazenamento de objetos e os caches no
Valkey (constituição da Toolbox, princípios 2 e 6). Ela também permite
failover técnico entre réplicas equivalentes (princípio 5). O failover do lado
cliente entre deploys independentes da Toolbox foi acrescentado ao SDK no
[#153](https://github.com/A11yDevs/acessilia/pull/153).

## Decisão

**Mecanismo principal: réplicas atrás de um balanceador.**
- Um deploy da Toolbox roda réplicas stateless e compatíveis atrás de um
  único balanceador.
- As réplicas compartilham o armazenamento de artefatos (MinIO/S3) e o cache e
  os locks (Valkey), então todo `ArtifactRef` continua válido qualquer que
  seja a réplica que responda.
- O core e o SDK enxergam um único `base_url` (`TOOLBOX_BASE_URL`), que aponta
  para o balanceador.

**Responsabilidades:**

| Componente | Responsável por |
|---|---|
| Toolbox | Réplicas compatíveis, health checks, execução distribuída, capacidades idempotentes |
| Infraestrutura | Balanceamento, armazenamento compartilhado, recuperação de falhas |
| SDK | Timeouts, retries limitados com backoff (só em chamadas idempotentes), mapeamento uniforme de erros |
| Core | O que fazer quando uma capacidade está indisponível: falhar a etapa ou degradá-la de forma visível, como decisão de negócio |

**Mecanismo secundário: failover no SDK entre deploys independentes.**
- O failover multi-endpoint do SDK (`endpoints=`) fica reservado a deploys
  independentes da Toolbox, por exemplo em outro site.
- Ele só passa para o próximo endpoint quando uma instância não conseguiu
  atender a requisição (timeout, erro de rede, 503, 504). Erros 4xx e
  violações de contrato são levantados na hora.
- Ele só usa um endpoint secundário se o catálogo desse endpoint publicar a
  capacidade na versão de contrato esperada, para o provider pedido.
- Quando todos os endpoints falham, ele reporta todas as causas num único
  erro (`ToolboxUnavailable`).
- O reenvio automático de um artefato desconhecido por outro deploy não é um
  mecanismo de failover. Ele vem desligado por padrão
  (`resend_file_on_missing_artifact`), porque aumenta o tráfego e a
  complexidade e arrisca artefatos inconsistentes.

**Sem fallbacks silenciosos.** Nenhum caminho produz um resultado
silenciosamente por outra implementação. Os failovers são observáveis: o SDK
chama um hook `on_failover` e o core o registra no log.

## Consequências

- **Trabalho de infraestrutura:** é preciso um deploy com réplicas, um
  balanceador e MinIO/Valkey compartilhados. Isso está registrado como issue
  de infraestrutura no backlog da #152.
- **F1 da #150:** mantém o `TOOLBOX_BASE_URL` como único endpoint primário. Um
  `TOOLBOX_BASE_URLS` opcional serve só para deploys independentes.
- **Auditoria da [#938](https://github.com/A11yDevs/acessilia/issues/938) (2026-12-01):** produção fixa `TOOLBOX_BASE_URL` e
  `TOOLBOX_BASE_URLS` vazio; staging usa por padrão a Toolbox local do host, mas
  não sobrescreve a lista, então um `.env` herdado pode acrescentar secundários
  independentes. Esses arquivos provam um endpoint por padrão, não um
  balanceador ou conjunto de réplicas vivo: réplicas compatíveis atrás de um
  balanceador continuam a arquitetura pretendida, mas o estado dos servidores
  não foi auditado. A inspeção só do catálogo primário fica alinhada ao
  endpoint em que a execução começa quando a lista está vazia. Secundários
  independentes continuam uma limitação documentada; o gate não une catálogos.
- **Verificado hoje:** `libs/sdk/tests/test_failover.py` cobre os gatilhos de
  failover, o descarte de secundários incompatíveis, os retries limitados com
  backoff, o erro combinado e o reenvio desligado por padrão.
- **Verificação prevista:** uma verificação ponta a ponta com duas réplicas
  da Toolbox atrás de um balanceador, em que parar uma réplica não pode fazer
  um job falhar.

## v2 — Adendos piloto ratificados (2026-12-06)

O mantenedor ratificou explicitamente A04–A05 em **2026-12-06**. Esta revisão
acrescenta esses adendos à ADR canônica sem apagar a decisão de 2026-10-18
ou a auditoria de 2026-12-01. Aplica-se somente ao perfil piloto explicitamente
adotado, versionado e opt-in para novos jobs descrito pela ADR-0041. Não migra
jobs legados/não selecionados, ativa perfil, autoriza implementação, merge ou
deploy, nem declara gate de runtime/release satisfeito.

### A04 — Mecanismo principal e estado compartilhado

> Réplicas stateless compatíveis atrás de balanceador permanecem objetivo de
> evolução arquitetural. Substituição deve preservar acesso à autoridade
> operacional original e artefatos/resultados retidos, além de compatibilidade de
> contrato; compatibilidade de artefatos/cache sozinha não basta. O piloto
> explicitamente adotado usa bancos SQLite independentes Core e Toolbox, cada um
> em sua fronteira de persistência single-host qualificada. Não exige co-localização
> ou bancos, volumes ou autoridades compartilhados. Esse piloto não entrega HA
> multi-host nem autoriza infraestrutura adicional. Topologia futura exige
> qualificação separada.

Single-host delimita a persistência qualificada de **cada componente separadamente**.
Core e Toolbox podem executar em hosts diferentes: não há exigência de
co-localização nem banco, volume ou autoridade compartilhados entre eles. Nenhum
componente abre ou altera o armazenamento do outro. O `history.db` pertencente à
aplicação Core e o banco operacional da Toolbox permanecem independentes,
acessados pelos respectivos contratos.

O Core mantém soberania lógica e agêntica: workflow, planejamento, decisões
semânticas e efeitos/progresso lógicos pertencem ao Core e à persistência de sua
aplicação. A Toolbox permanece stateless quanto a esse estado; instâncias de
executores permanecem substituíveis. Somente registros operacionais limitados e
explicitamente contratados (admissão, binding de comando, ownership da execução,
cancelamento e resultado/payload-referência-digest) podem persistir na fronteira
qualificada própria da Toolbox, independentemente de uma instância executora.
Cache, locks e presença de artefatos não são resultados operacionais autoritativos
nem prova de compromisso lógico. Garantias de retenção e recuperação continuam
explícitas e limitadas; nenhuma janela numérica ou garantia perpétua é introduzida.

SQLite é a escolha limitada do piloto, não dependência arquitetural permanente
dessas garantias. Os mecanismos de persistência mantêm independência tecnológica:
contratos expressam garantias de domínio em vez de exigir um engine específico.
Escalabilidade horizontal por executores stateless compatíveis e substituíveis
permanece objetivo arquitetural. Este piloto single-host não qualifica HA
multi-host nem sobrevivência à perda de host/disco, e não declara conjunto de
réplicas implantado. Mecanismos/topologias futuros exigem qualificação separada
sem transferir autoridade semântica do Core à Toolbox.

### A05 — Failover secundário e recuperação de operação vinculada

> Para operação identificada vinculada a uma autoridade, timeout, falha de rede,
> 503/504 ou catálogo compatível sozinhos não autorizam outra execução em
> autoridade independente. Recuperar/reconciliar por endpoint compatível que sirva
> a autoridade original ou suspender/recusar com segurança. No fluxo planejado,
> F8 (`ToolboxOperationWaitTimeout`) permanece não terminal, não ausência comprovada
> ou permissão de outra execução. Trocar endpoint não implica fallback silencioso
> ou reaplicação lógica.

Isso qualifica a recuperação de operações identificadas vinculadas no piloto
adotado, síncronas ou assíncronas. Um endpoint substituto deve preservar a
autoridade operacional original e o acesso ao resultado/artefato retido;
compatibilidade de endpoint ou catálogo sozinha não estabelece essa continuidade.
Se a recuperação estiver indisponível ou inconclusiva, suspender/recusar com
segurança em vez de submeter outra execução a autoridade independente. F8 não
prova falha, ausência, cancelamento ou conclusão terminal. Outro endpoint ou
identificador de operação não concede outra aplicação lógica.

Este adendo não introduz endpoint, estado wire ou política geral de retry/replan
nem reescreve comportamento de deployments independentes fora do piloto. As
demais cláusulas ADR-0006, incluindo observabilidade e ausência de fallbacks
silenciosos, permanecem intactas. Ownership de operações ADR-0019, fronteiras de
cancelamento/publicação ADR-0035 e classificação de output inválido ADR-0040
permanecem inalterados.

### Referências cruzadas e proveniência da revisão

- **Core ADR-0041:** [EN](https://github.com/A11yDevs/acessilia/blob/fa6df47a85534584d825f62113c7a73e50afd5de/docs/adr/0041-pilot-logical-commitment.md) / [PT](https://github.com/A11yDevs/acessilia/blob/fa6df47a85534584d825f62113c7a73e50afd5de/docs/adr/0041-pilot-logical-commitment.pt-br.md),
  fonte A04–A05 no [Draft PR #1096](https://github.com/A11yDevs/acessilia/pull/1096),
  lida no HEAD `fa6df47a85534584d825f62113c7a73e50afd5de`. Esse snapshot registra ratificação
  explícita A01–A05 pelo mantenedor; esta revisão datada incorpora A04–A05
  em sua fonte canônica. Ratificação da direção, ratificação das emendas, autorização de
  implementação e aceite de runtime/release continuam separados.
- **Constituição Toolbox A01–A03@1 (2026-12-06):**
  [Draft PR #260](https://github.com/A11yDevs/acessilia-toolbox/pull/260) separada,
  lida no HEAD `79d1518b365c10973ab0675bff1a46ada751b411`; [EN](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.md) / [PT](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.pt-br.md).
  Sua Identidade e princípios 2/6 são donos do texto Toolbox correspondente; esta
  revisão Core não edita essa constituição nem transfere sua autoridade.
- **Contratos relacionados preservados:** [ADR-0019](0019-operation-identifiers-and-cancellation.pt-br.md),
  [ADR-0035](0035-cancellation-publication-boundary.pt-br.md),
  [ADR-0040](0040-provider-output-validation.pt-br.md).

### Histórico de revisões

- **v1 — 2026-10-18:** Aceitos disponibilidade por réplicas e failover SDK secundário.
- **2026-12-01:** Auditoria de configuração/catálogo #938 mantida acima.
- **v2 — 2026-12-06:** Ratificação explícita A04–A05 pelo mantenedor, limitada ao
  piloto adotado; texto original e escopos não afetados preservados. Somente
  documentação; nenhuma implementação ou qualificação de runtime registrada.
