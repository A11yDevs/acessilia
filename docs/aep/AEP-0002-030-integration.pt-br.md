# AEP-0002 — Integração do Core 0.3.0

[English (authoritative)](AEP-0002-030-integration.md)

- **Identificador** AEP-0002, Reserved — decisão do mantenedor em 2026-12-06; endereço no [índice reservado]
- **Repositório e caminho canônicos** `A11yDevs/acessilia:docs/aep/AEP-0002-030-integration.md`
- **Issue de acompanhamento** [Core #735]
- **Release alvo** Core 0.3.0
- **Responsável e domínios afetados** A #735 coordena evidências de Core, SDK, Toolbox, Docstruct e providers. Os responsáveis executores estão abaixo. Responsabilidade arquitetural: Marcelo Akira; impactos em Aplicações são comunicados a Jonatha e em Observabilidade/Avaliação a Eduardo, conforme a [governança humana até 1.0.0 (#1077)]. Cada área decide autonomamente, sem aprovação interna/coletiva; suplências são referenciais. Preservar revisões independentes, avaliação proporcional ao risco, gates técnicos existentes e merge humano.
- **Local da decisão** O [índice de AEPs do Core](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md) e a #735 apontarão para eventual decisão humana de baseline no PR documental. Não existe baseline aceita desta AEP.
- **Corte de evidências e fontes** Baseline de produto Core `0a0643c534fb8d68dde6cccb44818c85e1e216b4`; base documental integrada da [PR #1101] em `e586799acbe96033e1ecb1cf2ceee773491bbe21`, preservando o merge #1099, a governança autônoma e os IDs reservados; fontes [S735] / [S640] recuperáveis em `03a472278222bb28ca5d8ea9b4333d460fb43d27`. A [ratificação de AEP-0001 R1] está registrada; a [integração/equivalência de R1] foi verificada e estabelece a baseline oficial de planejamento, com RV-01 resolvido. Esta AEP permanece Proposed, sem aceite próprio inferido.
- **Atualização de decisões, 2026-12-23** S1–S5 foram ratificados em 2026-12-14, e a implementação da PL-02 foi autorizada em 2026-12-23 para jobs novos que ativem a opção, desligada por padrão ([status da especificação][especificação #1097], [#1237](https://github.com/A11yDevs/acessilia/pull/1237)). O mantenedor escolheu `pp-formulanet` como provider do piloto, depois da comparação pedida na [D5, 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7710243519) ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)). Esta AEP permanece Proposed, revisão R1 Draft: nenhuma dessas decisões a aceita.

## 1. Objetivo e escopo

Coordenar os entregáveis da 0.3.0 e seus cortes de integração usando G01–G10 de [S735], acompanhados na [Core #735]. Esta AEP está Proposed, revisão R1 Draft. A #735 preserva progresso, índice de evidências dos gates, condições abertas e decisão de aceite global do mantenedor. Os planos executores preservam seus entregáveis e aceites próprios; este documento os referencia sem substituir suas listas nem criar outro registro de evidências.

Preservar a responsabilidade do Core por workflow, planejamento válido, estado lógico e aceite de resultados; da Toolbox pelo processamento documental operacional e seu desfecho; e a independência do Docstruct. REST é primário. A baseline suportada é `obligations@2.4`, preservando bootstrap e [ADR-0036]. Qualificar uma fatia assíncrona durável representativa sob a DN-06 revisada da [Core #1068]. `math.recognize@2` por `formula-recognizer`, atendida por `pp-formulanet`, é a capacidade e o provider do piloto. O mantenedor o escolheu depois da comparação pedida na [D5, 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7710243519), registrada na [#1245](https://github.com/A11yDevs/acessilia/pull/1245): um documento nascido digital com 16 fórmulas, sem página digitalizada. A [Toolbox #339](https://github.com/A11yDevs/acessilia-toolbox/pull/339) vincula o provider à `@2`; `rapid-latex-ocr` continua selecionável e `docling-math` recusa `@2`. Versões compatíveis ainda exigem decisão humana. O caso complementar é o Stale Observation, observação obsoleta ([decisão de 2026-12-13](https://github.com/A11yDevs/acessilia/issues/640#issuecomment-7664369461)).

Composição dinâmica de fragmentos, promoção do perfil causal, eliminação do bootstrap, controle integral por referências, competição de providers, planejamento hierárquico e otimização sistemática permanecem fora deste aceite. Entrega síncrona/assíncrona não determina participação em PDDL.

### Preparação antes do primeiro plano

A [Constituição do Core], contrato 4.7, proíbe execução sem plano válido. Obter os fatos com que o problema de planejamento é formulado vem antes desse escopo. Em 2026-12-23, o mantenedor escolheu uma preparação fixa, com lista fechada:

- Antes do primeiro plano, o Core só obtém ou representa o conteúdo original. Reconhecer, descrever, corrigir ou julgar conteúdo exige plano.
- A lista tem sete capacidades: `media.inspect`; `document.structure.extract`, sem opções do provider; `document.fusion.candidate`; `document.structure.arrange`; `document.structure.repair`, só com `dry_run`; `document.text.repair_unicode`, só no modo `detect`; e `document.visual.context`, só com `analyze_ownership`. `acessilia_core.planning.preparation` a declara, com a versão 1 do contrato de cada uma e os quatro reparos que podem ser detectados, e um teste de guarda a verifica ([#1251](https://github.com/A11yDevs/acessilia/pull/1251)). A guarda vê o que o Core pede, não as opções que a configuração da própria Toolbox dá a um provider de extração; essa parte é acompanhada em [#1262](https://github.com/A11yDevs/acessilia/issues/1262) e [Toolbox #352](https://github.com/A11yDevs/acessilia-toolbox/issues/352).
- Todo o cálculo desses passos é da Toolbox (G02/G03). O Core mantém a ordem dos passos, a validação das respostas e a derivação de observações e obrigações.
- Acrescentar uma capacidade, um modo ou uma opção à lista é decisão de arquitetura, com revisão material desta AEP.

A eliminação do bootstrap fica na 0.4.0 ([#816](https://github.com/A11yDevs/acessilia/issues/816)).

## 2. Autoridade e dependências de integração

A [Constituição do Core], a [Constituição da Toolbox], ADRs aceitas aplicáveis e contratos publicados pelos donos governam. A [Core #1068] possui a reconciliação normativa e a atribuição de verificação por requisito; sua conclusão não demonstra conformidade do produto. A [ADR-0041] registra a direção piloto D1–D7/A01–A05 ratificada, com condições de implementação ainda abertas. A [ADR-0044] transversal está aceita só para o piloto em um único servidor. Encaminhar conflitos normativos à #1068; esta AEP não altera status normativo.

| Entregável | Responsável / plano executor | Dependência exigida e evidência de passagem |
| --- | --- | --- |
| Fronteira REST e de observações publicada | [Core #632], donos de contratos Toolbox | Contratos, validadores e fixtures de interoperabilidade versionados e publicados pelo dono antes de vincular consumidores; distinguir validação contratual de aceite lógico. |
| Cliente independente e ciclo operacional durável | [Core #639] / [AEP-0001]; [Toolbox #322] | Correlação recuperável com operação/autoridade original, revisão Toolbox publicada compatível, evidência independente de runtime e ciclo de vida. Cada plano aplica seu aceite próprio. |
| Consumo lógico de observações e ciclo fechado | [Core #640] / [AEP-0003] | Fixtures #632/#639 acordadas, semântica de compromisso e adaptador autorizados, decisão/efeito/progresso persistentes e planejamento limitado. Sem depender do fechamento formal da #639. |
| Consumidores migrados e caminhos operacionais retirados | [Core #804], [Core #758], [Core #643] | Capacidades publicadas, inventário e testes diferenciais/negativos dos caminhos alcançáveis, incluindo cancelamento, recuperação e exportação. Reutilizar [Core #1003] para cancelamento tipado. |
| Contrato lógico e compatibilidade histórica | [Core #908] | Identidade versionada distinta, adaptadores explícitos, fixtures reais de checkpoint/vínculo de plano e saída documentada da exceção ADR-0031 quando aplicável. |
| Evidência mínima reprodutível de viabilidade | [Core #370] (proposta de milestone pendente) | Corpus, configuração, versões e medições/limites acordados identificados; sem exigir otimização mais ampla. |
| Candidata congelada de integração | [Core #735] | Revisões compatíveis exercitadas dos entregáveis acima, evidências vinculadas e transição/rollback declarados. Fechamento de issue e publicação da release são cortes separados. |

A antiga Toolbox #255 foi encerrada em 2026-12-12; seu trabalho residual de integração G07 está acompanhado na [Toolbox #322], que cobre apenas G07. O G05 permanece sob a autoridade do dono do runtime da Toolbox.

## 3. Matriz G01–G10 e índice de evidências

Critérios completos e cenários obrigatórios de falha estão fixados em [S735]; acompanhamento e evidência integrada permanecem na [Core #735]. A tabela encaminha evidências ao **único índice de evidências dos gates** daquela issue; não informa nenhum gate aprovado. Cada entrada deve identificar requisito, responsável, revisões exatas exercitadas, ambiente/configuração, resultado observável, link imutável do artefato e condições restantes.

| Gate | Donos da evidência | Corte de integração / destino no índice |
| --- | --- | --- |
| G01 — Governança | #1068; donos das normas afetadas | Disposições aprovadas efetivamente incorporadas nos dois repositórios, exceções com escopo/dono/saída e mapeamento de verificação → #735 G01. |
| G02 — Migração operacional | #804, #643; donos de capacidades | Todos os caminhos operacionais suportados alcançáveis executam remotamente ou estão comprovadamente retirados; evidência negativa de falha/cancelamento/fallback → #735 G02. |
| G03 — Fronteira Docstruct | #758, #804, #639; dono do Docstruct | Inventário por símbolo/finalidade, guardas diretas/indiretas e comportamento G02; usos justificados de vocabulário/contrato e independência da biblioteca → #735 G03. |
| G04 — SDK cliente | #639 | Cliente instalado isoladamente, sem composições operacionais, aliases/bindings/erros tipados suportados e recuperação → #735 G04. |
| G05 — Independência do runtime | Dono do runtime da Toolbox; dono do Docstruct | Instalação/testes do runtime sem Core/SDK cliente, guardas direcionais e versão Docstruct compatível fixada → #735 G05. |
| G06 — Contratos | #632, #639, #908; donos de contratos Toolbox | Uma fonte de autoridade por contrato, versões/validadores publicados, interoperabilidade de ciclo de vida e evidência de adaptadores históricos → #735 G06. |
| G07 — Execução durável | Toolbox #322, #639 | Ciclo durável real, recuperação, cancelamento, concorrência física limitada e entrega correlacionada → **único registro compartilhado G07/G08 na #735**. |
| G08 — Planejamento em ciclo fechado | #640 | `obligations@2.4`, bootstrap/ADR-0036, vínculo válido, efeitos duráveis idempotentes e replanejamento/término limitados → **mesmo registro G07/G08**. |
| G09 — Qualidade | #804, #643, #639, #640; dono da exportação | Evidência diferencial independente de conteúdo, estrutura, acessibilidade, identidade, proveniência, erros/checkpoints e ordem de exportação da [ADR-0026] → #735 G09. |
| G10 — Qualificação integrada | #735; donos participantes | Core/SDK/Toolbox/Docstruct/provider/contratos congelados, ensaio real entre repositórios, recuperação pendente/histórica, limites de viabilidade e transição/rollback suportados → #735 G10. |

O registro G07/G08 compartilhado é **exigido e não estabelecido por este Draft**. A #735 possui sua localização e identidade; as duas entradas dos gates e todas as contribuições executoras devem apontar para o mesmo registro. Manter evidências brutas de desfecho/recuperação operacional separadas da decisão de observação do Core, efeito/progresso, checkpoint e plano resultante dentro desse registro. Seguir os casos obrigatórios da #735: perda/reinício/falha de worker, cortes de persistência, duplicadas/tardias/obsoletas, cancelamento/publicação, saturação e replanejamento consequente. Replanejar por descoberta antes do reconhecimento não prova replanejamento causado por aceite durável. Fixtures, double HTTP, CI por repositório e documentação integrada não substituem esse ensaio.

O pacote único pode conter vários cenários e artefatos. Cada garantia entre fronteiras deve identificar a combinação compatível congelada efetivamente exercitada; não juntar revisões incompatíveis para simular uma cadeia completa. O caso PL-06 aprovado deve demonstrar **observação aceita → efeito/progresso persistidos → estado simbólico alterado → novo plano válido gerado**, preservando o efeito aceito. Término limitado em outro cenário continua exigido quando aplicável e não substitui essa demonstração de novo plano. Um efeito aceito gera plano novo enquanto restar objetivo selecionado aberto e houver orçamento. Quando não resta objetivo, o job é concluído: não há o que planejar. Por isso, a qualificação usa um documento em que um objetivo continua aberto depois do efeito aceito. O caso complementar Stale Observation prova o contrário: a observação é rejeitada, o estado lógico não muda e nenhum plano novo é gerado. Um caso não substitui o outro.

### Reconciliação com as fontes congeladas

[S735] e [S640] não mudam. Onde diferem de decisões posteriores, vale este texto:

| Fonte | Reconciliação |
| --- | --- |
| Citam `math.recognize@1` e a Toolbox #255. | O piloto usa `math.recognize@2`; o trabalho restante do G07 está na [Toolbox #322]. |
| O G04 pede um SDK sem composições operacionais. | Dois marcos. Na 0.3.0, o SDK distribuído não executa nenhuma composição local. Os nomes `formula` e `judge`, já marcados como obsoletos, saem na próxima versão principal do SDK. O G04 da 0.3.0 é avaliado pelo primeiro marco. |
| O G06 lista os erros de operação publicados. | A [Toolbox #344](https://github.com/A11yDevs/acessilia-toolbox/pull/344) acrescenta o código terminal `409 operation_interrupted_before_execution`: há prova de que a interrupção ocorreu antes da execução no provider. Ele não autoriza reenvio automático. O pacote candidato em `docs/adr/candidate/` é cópia congelada e não o lista. |
| O envelope de observação está na versão `1.0.0`. | `math.recognize@2` usa a `1.1.0` ([#1240](https://github.com/A11yDevs/acessilia/pull/1240)); a `1.0.0` não muda. |
| G02/G09 preservam os formatos entregues. | Limite conhecido da 0.3.0: quando a requisição do HTML passa do limite da Toolbox, o documento é entregue sem o HTML, com aviso (decisão do mantenedor, 2026-12-24). Qualquer outra falha de TXT ou HTML continua derrubando o job. |

## 4. Cortes de aceite, transição e decisões restantes

1. **Revisão documental:** o mantenedor responsável pela área registra eventual decisão sobre os bytes exatos conforme o [processo do índice](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md); os três IDs já estão Reserved. Aceite da AEP e exercício piloto não são gates de release nem pré-requisitos para trabalho 0.3.0 autorizado independentemente. As fontes essenciais #735/#640 estão fixadas abaixo; qualquer mudança posterior exige reconciliação explícita, sem substituir silenciosamente os snapshots.
2. **Aceite executor:** cada plano vinculado prova sua fronteira contra contratos, fixtures e revisões compatíveis específicos. #639, #640 e Toolbox #322 não exigem fechamento formal mútuo nem publicação da release.
3. **Qualificação integrada:** a #735 recebe entregáveis compatíveis e o único registro G07/G08 compartilhado, além de evidências G01–G10, com lacunas e limites acordados explícitos.
4. **Aceite global / habilitação:** o mantenedor autorizado decide na #735; aceite documental, autorização de implementação, habilitação por padrão e release continuam decisões separadas.

Preservar autoridade operacional original e trabalho pendente na transição. Aplicar os limites de compatibilidade, retenção, restauração e rollback por perfil da [ADR-0041] e dos planos executores; drenar, manter recuperação compatível ou recusar transições não suportadas. Não inferir ausência ou permissão de reenvio a partir de expiração, estado indisponível ou rollback. S1–S5 estão ratificados na [especificação #1097]; sua qualificação O1–O7 está pendente. Permanecem em aberto semântica de saída, matriz suportada, limites numéricos e envelope de rollout/rollback. Não se declara homologação nem conclusão de gate. `observe` e durable-off permanecem; este Draft, por si, não autoriza implementação, merge, deploy ou ativação; a autorização da PL-02 de 2026-12-23 é decisão separada e não cobre ativação.

## 5. Fontes recuperáveis e dependência documental

[S735] e [S640] são os únicos snapshots compartilhados destas fontes, reutilizados pelas duas AEPs. Cada JSON preserva o corpo exato em `body_lines`, origem, consulta, SHA-256/bytes e limites de extração por caracteres/bytes/linhas. Recuperar o corpo juntando `body_lines` com LF, sem acrescentar outra quebra. `reconciled_scope` contém os critérios atuais capturados; `archived_previous_body` é histórico; `post_history_references` resolve as referências da fonte. Hash do corpo difere do hash do arquivo JSON. Links vivos continuam servindo ao progresso, sem alterar os bytes fixados.

O [índice/processo R1 reconciliado] preserva a governança autônoma e os IDs reservados; a [ratificação de AEP-0001 R1] conserva a decisão humana original, e a [integração/equivalência de R1] registra o efeito após o merge real da [PR #1099]. A governança será reavaliada na preparação da 1.0.0. A [ratificação de AEP-0001 R1] aceita os bytes imutáveis da [AEP-0001] em `0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7`; A integração em `975bc01089071d6cbac04c156852c3b864f0ac08` e a equivalência dos 29.963 bytes foram verificadas: R1 é a baseline oficial de planejamento e RV-01 está resolvido; a #639 preserva seus entregáveis e aceite próprio. Ratificação não autoriza implementação, deploy, ativação ou homologação, nem decide R2, S1–S5, PL-02 ou aceite integrado da #735. A AEP R1 e o modelo de governança não são repetidos aqui; esta branch as preserva, acrescentando apenas o contexto das candidatas no índice ao README reconciliado. A integração deve manter esse conteúdo e o registro R1/RV-01, sem restaurar versões anteriores.

[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #1077]: https://github.com/A11yDevs/acessilia/issues/1077
[Core #632]: https://github.com/A11yDevs/acessilia/issues/632
[Core #639]: https://github.com/A11yDevs/acessilia/issues/639
[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #804]: https://github.com/A11yDevs/acessilia/issues/804
[Core #758]: https://github.com/A11yDevs/acessilia/issues/758
[Core #643]: https://github.com/A11yDevs/acessilia/issues/643
[Core #908]: https://github.com/A11yDevs/acessilia/issues/908
[Core #370]: https://github.com/A11yDevs/acessilia/issues/370
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Toolbox #322]: https://github.com/A11yDevs/acessilia-toolbox/issues/322
[AEP-0001]: https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/AEP-0001-client-sdk.md
[AEP-0003]: AEP-0003-closed-loop-planning.pt-br.md
[Constituição do Core]: ../constitution.pt-br.md
[Constituição da Toolbox]: https://github.com/A11yDevs/acessilia-toolbox/blob/e8eadeeb64bdfb557c113e6249e4c743a8a3e652/docs/constitution.pt-br.md
[ADR-0026]: ../adr/0026-strict-canonical-export-gate.pt-br.md
[ADR-0036]: ../adr/0036-formula-conversion-invalidation.pt-br.md
[ADR-0041]: ../adr/0041-pilot-logical-commitment.pt-br.md
[ADR-0044]: ../adr/0044-recoverable-identified-operations.pt-br.md
[especificação #1097]: ../architecture/core640-semantic-spec.pt-br.md

[PR #1099]: https://github.com/A11yDevs/acessilia/pull/1099
[governança humana até 1.0.0 (#1077)]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#human-governance-until-100-1077
[índice/processo R1 reconciliado]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md
[S735]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-735-source.json
[S640]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-640-source.json
[índice reservado]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#initial-pilot-index
[ratificação de AEP-0001 R1]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/aep-0001-r1-decision.md
[integração/equivalência de R1]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/increment-1-r1-proposal.md#integrated-r1-planning-baseline--1099
[PR #1101]: https://github.com/A11yDevs/acessilia/pull/1101
