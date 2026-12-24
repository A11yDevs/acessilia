# AEP-0003 — Planejamento em ciclo fechado e compromisso lógico do Core

[English (authoritative)](AEP-0003-closed-loop-planning.md)

- **Identificador** AEP-0003, Reserved — decisão do mantenedor em 2026-12-06; endereço no [índice reservado]
- **Repositório e caminho canônicos** `A11yDevs/acessilia:docs/aep/AEP-0003-closed-loop-planning.md`
- **Issue de acompanhamento** [Core #640]
- **Release alvo** Core 0.3.0
- **Responsável e domínios afetados** A #640 possui planejamento/consumo lógico do Core; a aplicação possui adaptadores de persistência, a #632 o contrato de observação, a #639 correlação/entrega e Toolbox #322 a autoridade operacional. Responsabilidade arquitetural: Marcelo Akira; impactos em Aplicações são comunicados a Jonatha e em Observabilidade/Avaliação a Eduardo, conforme a [governança humana até 1.0.0 (#1077)]. Cada área decide autonomamente, sem aprovação interna/coletiva; suplências são referenciais. Preservar revisões independentes, avaliação proporcional ao risco, gates técnicos existentes e merge humano.
- **Local da decisão** O [índice de AEPs do Core](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md) e a #640 apontarão para eventual decisão humana de baseline no PR documental. Não existe baseline aceita desta AEP.
- **Corte de evidências e fontes** Baseline de produto Core `0a0643c534fb8d68dde6cccb44818c85e1e216b4`; base documental integrada da [PR #1101] em `e586799acbe96033e1ecb1cf2ceee773491bbe21`, preservando o merge #1099, a governança autônoma e os IDs reservados; fontes [S735] / [S640] recuperáveis em `03a472278222bb28ca5d8ea9b4333d460fb43d27`. A [ratificação de AEP-0001 R1] está registrada; a [integração/equivalência de R1] foi verificada e estabelece a baseline oficial de planejamento, com RV-01 resolvido. Esta AEP permanece Proposed, sem aceite próprio inferido.
- **Atualização de decisões, 2026-12-23** S1–S5 foram ratificados em 2026-12-14, e a implementação da PL-02 foi autorizada em 2026-12-23 para jobs novos que ativem a opção, desligada por padrão ([status da especificação][Especificação #1097], [#1237](https://github.com/A11yDevs/acessilia/pull/1237)). O mantenedor escolheu `pp-formulanet` como provider do piloto, depois da comparação pedida na [D5, 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7710243519) ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)). Esta AEP permanece Proposed, revisão R1 Draft: nenhuma dessas decisões a aceita.

## 1. Objetivo, restrições e escopo

Qualificar a contribuição da #640 para G08 sob `obligations@2.4` estático, usando **PL-01–PL-07 de [S640], acompanhados na [Core #640]** como fonte dos entregáveis e do aceite próprio. Esta AEP está Proposed, revisão R1 Draft; referencia os critérios sem duplicar sua especificação. [Core #735] e [AEP-0002] preservam qualificação integrada e aceite global. [Core #639] / [AEP-0001] e [Toolbox #322] preservam aceites separados de cliente e operação.

A antiga Toolbox #255 foi encerrada em 2026-12-12; seu trabalho residual de integração G07 está acompanhado na [Toolbox #322].

Preservar `PlanningEngine`, bootstrap como aquisição de conhecimento, invalidação seletiva de fórmulas da [ADR-0036], exportação canônica da [ADR-0026], objetivos do job separados do plano selecionado e recuperação conservadora F8/F9. Expiração da espera local F8 não é terminal nem permite nova execução. Planejamento causal permanece experimental; composição dinâmica, eliminação do bootstrap, competição de providers, planejamento hierárquico, controle integral por referências e otimização sistemática permanecem posteriores.

A [Constituição do Core], a [Constituição da Toolbox] emendada, ADRs aceitas aplicáveis e contratos publicados governam. Aplicar as disposições reconciliadas da [Core #1068]. Onde o texto anterior da #640 deixa tecnologia/protocolo em aberto, a direção piloto aceita da [ADR-0041] e os S1–S5 ratificados restringem a escolha; semânticas que eles deixam em aberto ainda exigem decisão humana.

| Fonte arquitetural | Status e aplicação |
| --- | --- |
| [ADR-0041], D1–D7 e C01–C18 | Direção Accepted, ratificada em 2026-12-06; somente escopos piloto mapeados da ADR-0020 são supersedidos. Decisão/efeito/progresso do agregado selecionado pertencem a uma transação SQLite da aplicação no `history.db` existente do Core. O journal operacional permanece a única autoridade de correlação do Core. Condições de implementação seguem abertas. |
| ADR-0041 A01–A03 → [Constituição da Toolbox] | Explicitamente ratificadas; emendas incorporadas via [Toolbox #260] (integrado). Substituição de executor stateless e separação de autoridade operacional/lógica continuam exigidas. |
| ADR-0041 A04–A05 → [ADR-0006 v2] | Explicitamente ratificadas; adendos incorporados via [Core #1098] (integrado). Preservar autoridade original na recuperação e exceção limitada do piloto. |
| [Especificação #1097], S1–S5 | **Ratificados pelo mantenedor em 2026-12-14** (unicidade semântica, retenção limitada, adoção/representação/compatibilidade, restauração e artefatos); cada seção aponta seu comentário na [#1068](https://github.com/A11yDevs/acessilia/issues/1068). Implementação da PL-02 autorizada em 2026-12-23 ([#1237](https://github.com/A11yDevs/acessilia/pull/1237)): jobs novos que ativem a opção, desligada por padrão, depois de alinhar o código existente a S1–S5. A qualificação O1–O7 está pendente. |

Core e Toolbox usam bancos SQLite piloto e autoridades independentes. Single-host qualifica a fronteira de persistência própria de cada componente; não exige colocalização nem bancos/volumes compartilhados. Nenhuma transação abrange armazenamento operacional, arquivos, artefatos, providers ou publicação externa. Não se introduz segundo journal/serviço, garantia distribuída exactly-once ou HA multi-host. Ratificação normativa, escolha semântica, autorização de implementação e qualificação são cortes separados.

## 2. Entregáveis PL-01–PL-07 e dependências

Os casos positivos/negativos detalhados estão fixados em [S640]; o acompanhamento permanece na [Core #640]. A matriz identifica passagens e evidências para sua contribuição G08, não uma lista de conclusão.

| Entrega / responsável | Escopo e evidência exigida | Entregável pré-requisito |
| --- | --- | --- |
| PL-01 — #640 validade/continuação do plano | Vínculo completo documento/problema/domínio/plano/contexto, invalidação seletiva, continuação independente válida e retomada na matriz de backends suportada. | Regressões `PlanningEngine` da #632; fixtures [#1089]; adaptadores #908 quando o caminho exigir. |
| PL-02 — #640 consumo lógico; aplicação/persistência | Unidade semântica autorizada e vínculos imutáveis; replay comprometido antes de validar contexto novo; conflito preservado; decisão/efeito/progresso atômicos condicionais, concorrência, progresso parcial e recuperação real nos cortes de persistência. | S1–S5 ratificados (2026-12-14) e implementação autorizada (2026-12-23); código alinhado a eles ([#1238](https://github.com/A11yDevs/acessilia/pull/1238)) e ligado ao fluxo opt-in ([#1241](https://github.com/A11yDevs/acessilia/pull/1241)); um job inscrito no piloto exige `obligations@2.4` até terminar; contrato [#1091], superfície de correlação/leitura [#1092] e oráculos independentes [#1093]. |
| PL-03 — dono do journal Core / #639; #640 consome recuperação | Vínculo recuperável original operação/trabalho/autoridade antes do envio; desconhecido difere de ausência provada; recuperação da mesma identidade ou suspensão sem journal paralelo. | SDK-01 da #639, correções/regressões qualificadas do journal e passagem estável chamada/alvo. Preservar suspensão F9 existente. |
| PL-04 — #640 falha/término | Elegibilidade por causa, cancelamento distinto de indisponibilidade, catálogo novo quando exigido, orçamentos finitos persistentes de falha/descoberta, replanejamento válido limitado ou término explícito. | Desfechos tipados #632/#639/Toolbox; entregáveis [Core #1003] cancelamento e [Core #940] catálogo aplicáveis ao caminho selecionado; limites/desfechos aprovados. |
| PL-05 — #640 bootstrap/exceções; #804 migração | A aquisição inicial permanece bootstrap, restrita à lista fechada da [AEP-0002], seção 1; preservar ADR-0036, ordem de exportação, objetivos pendentes e escalonamento human-review malsucedido/não validado sob autorização de plano válido. | Evidência #804 de computação remota/retirada; regressões existentes de bootstrap, fórmulas e exportação. |
| PL-06 — #640 cenário lógico; #735 integração | No caso consequente aprovado, provar observação aceita → efeito/progresso persistidos → estado simbólico alterado → novo plano válido gerado, preservando o efeito aceito; fixtures independentes qualificam a fronteira lógica e fornecem o traço para o ensaio real #735. Término sem alternativa é caso adicional, não substituto do novo plano. | Capacidade `math.recognize@2`, provider `pp-formulanet` ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)) e caso complementar Stale Observation ([decisão](https://github.com/A11yDevs/acessilia/issues/640#issuecomment-7664369461)), já aprovados; falta aprovar a semântica de saída. O ensaio real exige adicionalmente entregáveis #639/Toolbox publicados compatíveis e pertence somente à #735. |
| PL-07 — #640 evidência reprodutível | Corpus/configuração identificados, backends/contratos/modos de catálogo declarados, oráculos independentes, tolerâncias prévias, diferenças intencionais e limites de viabilidade. | Evidência de regressão dos executores e medições mínimas #370 aplicáveis; pesquisa ampliada continua fora do aceite. |

Dependências são contratos, decisões, adaptadores, fixtures e revisões exercitadas. Fechamento formal da #639, #322 ou #908, qualificação integrada e publicação da release não são pré-requisitos do aceite próprio da #640. Trabalho independente com fixtures pode avançar dentro de sua autorização; a implementação PL-02 segue os S1–S5 ratificados e não pode inferir o que eles deixam em aberto.

## 3. Referências e limites da evidência

| Referência | Contribuição disponível no corte | Evidência ainda exigida |
| --- | --- | --- |
| [#1089] (integrado) | Fixtures sintéticas v1 de plano/manifesto e falhas de journal, regressões de vínculo/continuação/cancelamento da baseline. | Revalidação completa durante execução, consumo lógico real e ciclo fechado persistente na matriz declarada. |
| [#1091] (integrado), [contrato de observação] | Envelopes/leitores correlacionados versionados e comparações de replay/conflito/vínculo atual. | Autorização e compromisso real; envelope validado não é efeito aceito. |
| [#1092] (integrado) | Correlação estável chamada/alvo, leitura sem escrita do journal e entrega correlacionada; evidência com double HTTP retentor. | Conexão autorizada dos chamadores de produção e integração Toolbox/provider real compatível; entrega não compromete estado lógico. |
| [#1093] (integrado), [oráculos PL-02] | Expectativas sintéticas privadas e helpers de oráculo independente para replay/conflito/concorrência e cortes decisão/efeito/progresso. | Testemunhos reais de transação/sobreposição/falha, inspeção independente de efeito/progresso e recuperação em processo novo contra adaptador autorizado. |
| [Especificação #1097] (documento integrado) | Decisões semânticas S1–S5, ratificadas em 2026-12-14 sob a direção ADR-0041. | Qualificação O1–O7 contra a transação e o adaptador reais; ratificação não é evidência de comportamento. |
| [#1238](https://github.com/A11yDevs/acessilia/pull/1238), [#1241](https://github.com/A11yDevs/acessilia/pull/1241) (integradas) | S1–S5 no código, ligados ao fluxo opt-in real, com testes de queda de processo contra uma Toolbox simulada. | Qualificação O1–O7, incluindo a restauração de S4, e o ensaio contra Toolbox e provider reais. |

**Nenhum desses artefatos demonstra o ensaio integrado da #735, e os testes da #1241 não substituem a qualificação O1–O7.** Preservar proveniência e versão das fixtures; não reinterpretar snapshots sintéticos, restauração de checkpoint, sucesso retornado ou flag `committed` autorreportada como evidência independente de compromisso. As expectativas detalhadas permanecem com os donos acima.

## 4. Aceite próprio, integração e transição

O aceite próprio da #640 exige testes lógicos PL-01–PL-07 aplicáveis, evidência real de fronteira de persistência, matriz perfil/backend aprovada, exceções documentadas, regressões/diferenciais e lacunas explícitas. Fornecer esse pacote como contribuição #640 para G08. A #639 prova separadamente interoperabilidade cliente/ciclo de vida; Toolbox #322 prova separadamente autoridade operacional e recuperação.

Vincular o pacote ao **único registro de evidências G07/G08 compartilhado na [Core #735]**, também referenciado pela [AEP-0002]. Não se cria segundo registro de ensaio aqui. A #735 exige Core/SDK/Toolbox/provider/contratos/armazenamento reais compatíveis, chamada remota selecionada real, recuperação operacional, compromisso lógico e o caso aprovado de novo plano consequente; término limitado explícito é exercitado adicionalmente quando não resta alternativa válida. Plano de descoberta antes do reconhecimento ou liberação de passo já planejado não prova novo plano derivado de aceite durável. O pacote compartilhado pode ter vários cenários/artefatos, sempre com a combinação compatível congelada efetivamente exercitada identificada; não combinar revisões incompatíveis para alegar a cadeia integrada. O caso PL-06 exige observação aceita → estado simbólico alterado → novo plano gerado; término limitado de outro caso não substitui esse requisito. Um efeito aceito gera plano novo enquanto restar objetivo selecionado aberto e houver orçamento. Quando não resta objetivo, o job é concluído: não há o que planejar. Por isso, a qualificação usa um documento em que um objetivo continua aberto depois do efeito aceito. O caso complementar Stale Observation prova o contrário: a observação é rejeitada, o estado lógico não muda e nenhum plano novo é gerado. Um caso não substitui o outro.

Adotar somente o perfil de persistência opt-in explicitamente versionado para novos jobs sob ADR-0041. Manter jobs/checkpoints históricos em seus contratos registrados; sem backfill de compromissos inferidos, opt-in implícito ou downgrade por flag. Retenção, backup consistente com WAL, restauração coerente, disponibilidade de artefatos e rollback suportado devem seguir as decisões S1–S5 ratificadas e sua qualificação; estado ausente/ambíguo suspende em vez de ressuscitar trabalho. A janela do piloto é a de 7 dias ratificada em S2; esta AEP não seleciona outra janela numérica, codificação de chave, schema ou adaptador.

A reserva do ID e a responsabilidade autônoma #1077 já estão registradas no [processo R1 reconciliado](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md). Decisões sobre revisões da AEP pertencem ao mantenedor da área, sem aprovação interna/coletiva; contatos de suplência são referenciais. Reavaliar a governança na preparação da 1.0.0. Aceite da AEP e exercício piloto não são gates de release. A [ratificação de AEP-0001 R1] e a [integração/equivalência de R1] resolvem RV-01: R1 é a baseline oficial de planejamento após o merge real da #1099 e a comparação dos bytes ratificados; a #639 preserva seus entregáveis e aceite próprio. Isso não aceita esta AEP nem autoriza implementação, deploy, ativação ou homologação; R2, S1–S5, PL-02 e #735 continuam separados. As fontes essenciais [S735]/[S640] já estão fixadas, com recuperação e limites de extração descritos na [AEP-0002]; mudanças posteriores exigem reconciliação explícita, sem substituição silenciosa. A implementação da PL-02 foi autorizada em 2026-12-23, dentro dos limites da tabela da seção 1. Sua qualificação sob ADR-0041 / S1–S5 e qualquer ativação continuam pendentes e exigem evidências e decisões próprias; nada disso promove este Draft. `observe` e durable-off permanecem. Este documento não declara homologação, conclusão de gate, permissão de merge, deploy ou ativação.

[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #639]: https://github.com/A11yDevs/acessilia/issues/639
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #1077]: https://github.com/A11yDevs/acessilia/issues/1077
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Core #940]: https://github.com/A11yDevs/acessilia/issues/940
[Toolbox #322]: https://github.com/A11yDevs/acessilia-toolbox/issues/322
[Toolbox #260]: https://github.com/A11yDevs/acessilia-toolbox/pull/260
[Core #1098]: https://github.com/A11yDevs/acessilia/pull/1098
[#1089]: https://github.com/A11yDevs/acessilia/pull/1089
[#1091]: https://github.com/A11yDevs/acessilia/pull/1091
[#1092]: https://github.com/A11yDevs/acessilia/pull/1092
[#1093]: https://github.com/A11yDevs/acessilia/pull/1093
[Especificação #1097]: ../architecture/core640-semantic-spec.pt-br.md
[contrato de observação]: ../architecture/correlated-observation-contract.pt-br.md
[oráculos PL-02]: ../architecture/core640-pl02-oracles.pt-br.md
[AEP-0001]: https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/AEP-0001-client-sdk.md
[AEP-0002]: AEP-0002-030-integration.pt-br.md
[Constituição do Core]: ../constitution.pt-br.md
[Constituição da Toolbox]: https://github.com/A11yDevs/acessilia-toolbox/blob/e8eadeeb64bdfb557c113e6249e4c743a8a3e652/docs/constitution.pt-br.md
[ADR-0006 v2]: ../adr/0006-availability-and-failover.pt-br.md
[ADR-0026]: ../adr/0026-strict-canonical-export-gate.pt-br.md
[ADR-0036]: ../adr/0036-formula-conversion-invalidation.pt-br.md
[ADR-0041]: ../adr/0041-pilot-logical-commitment.pt-br.md

[PR #1099]: https://github.com/A11yDevs/acessilia/pull/1099
[governança humana até 1.0.0 (#1077)]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#human-governance-until-100-1077
[índice/processo R1 reconciliado]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md
[S735]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-735-source.json
[S640]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-640-source.json
[índice reservado]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#initial-pilot-index
[ratificação de AEP-0001 R1]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/aep-0001-r1-decision.md
[integração/equivalência de R1]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/increment-1-r1-proposal.md#integrated-r1-planning-baseline--1099
[PR #1101]: https://github.com/A11yDevs/acessilia/pull/1101
