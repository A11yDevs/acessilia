# 0006. Disponibilidade por réplicas; failover no SDK como mecanismo secundário

Também disponível em **inglês (EUA)**: [English version](0006-availability-and-failover.md)

- **Status:** Aceito
- **Data:** 2026-10-18
- **Componentes:** core, SDK, Toolbox, infraestrutura
- **Issues:** [#150](https://github.com/A11yDevs/acessilia/issues/150), [#152](https://github.com/A11yDevs/acessilia/issues/152) (P6)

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

<!-- ADR-0041-SOURCE-ADDENDA -->
## Adendos ADR-0041 — ratificados em 2026-12-06

O mantenedor ratificou explicitamente [ADR-0041 A01–A05](0041-pilot-logical-commitment.pt-br.md#textos-de-emenda-constitucional--ratificados-explicitamente-em-2026-12-06)
em bloco em 2026-12-06. Esta revisão datada incorpora A04/A05 abaixo; o texto
original acima é preservado como histórico. Adendos regem somente o perfil piloto
explicitamente adotado onde indicado; demais cláusulas/escopos permanecem.
O [registro de incorporação](0041-pilot-logical-commitment.pt-br.md#registro-de-incorporação-na-origem--revisão-ratificada-2026-12-06)
separa versões documentais Core/Toolbox de ratificação e merge.

Core mantém soberania agêntica/lógica. Toolbox stateless quanto a workflow/
planejamento/sessão/decisões semânticas, substituibilidade de executores e
escalabilidade horizontal permanecem invariantes arquiteturais. Persistência
operacional é limitada e explicitamente contratada. Mecanismos de persistência
permanecem independentes de tecnologia na fronteira do domínio: SQLite é escolha
deste piloto, não imposição tecnológica permanente ou proposta de infraestrutura
adicional.

### A04 — ADR-0006, adendo ao mecanismo principal/estado compartilhado

> Réplicas stateless compatíveis atrás de balanceador permanecem objetivo de
> evolução arquitetural. Substituição deve preservar acesso à autoridade
> operacional original e artefatos/resultados retidos, além de compatibilidade de
> contrato; compatibilidade de artefatos/cache sozinha não basta. O piloto
> explicitamente adotado usa bancos SQLite independentes Core e Toolbox, cada um
> em sua fronteira de persistência single-host qualificada. Não exige co-localização
> ou bancos, volumes ou autoridades compartilhados. Esse piloto não entrega HA
> multi-host nem autoriza infraestrutura adicional. Topologia futura exige
> qualificação separada.

Aplicabilidade: exceção SQLite somente piloto; objetivo de executor stateless/
substituível permanece. Não se declara infraestrutura de réplicas entregue aqui.

### A05 — ADR-0006, adendo ao failover secundário

> Para operação identificada vinculada a uma autoridade, timeout, falha de rede,
> 503/504 ou catálogo compatível sozinhos não autorizam outra execução em
> autoridade independente. Recuperar/reconciliar por endpoint compatível que sirva
> a autoridade original ou suspender/recusar com segurança. No fluxo planejado,
> F8 (`ToolboxOperationWaitTimeout`) permanece não terminal, não ausência comprovada
> ou permissão de outra execução. Trocar endpoint não implica fallback silencioso
> ou reaplicação lógica.

Aplicabilidade: recuperação de operação vinculada no perfil piloto adotado,
síncrona ou assíncrona; sem novo endpoint/estado wire/política geral de retry/replan,
nem reescrita do comportamento de deployments independentes fora desse escopo.
Histórico e demais cláusulas ADR-0006 permanecem intactos.

Estes adendos não qualificam storage, restore ou runtime, ativam perfil, autorizam
implementação ou aceitam release. PL-02 exige aprovação dos pré-requisitos de
unicidade semântica, retenção, perfil/compatibilidade, restore e artefatos da
ADR-0041; observe/durable off permanecem. Não exige ou implica co-localização ou
banco, volume ou autoridade Core/Toolbox compartilhados.
<!-- /ADR-0041-SOURCE-ADDENDA -->
