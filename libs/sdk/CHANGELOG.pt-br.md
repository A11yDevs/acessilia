# Histórico de alterações

Também disponível em **inglês (EUA)**: [English version](CHANGELOG.md)

O SDK é uma API pública para scripts e benchmarks (#402). As mudanças visíveis
para quem o usa ficam registradas aqui, das mais novas para as mais antigas.

## Não lançado

- **Adicionado** `ToolboxCanonicalExportClient`, `ToolboxDocxClient` e `ToolboxPdfUaClient`
  recebem `object_markers`, as palavras dos marcadores em torno de cada imagem, tabela e
  fórmula (#1305). Uma Toolbox sem a opção recusa o pedido. A versão em desenvolvimento é
  a 0.9.1, para que um Core que usa a opção possa exigi-la.
- **Alterado** As quatro exportações recusam, antes do download, uma resposta cujo
  `provenance.input_fingerprints` não identifique os bytes enviados (#1305). O `source`
  identifica só o documento, não as opções.
- **Alterado** O provedor padrão de `audio.synthesize` é o `piper-tts` (ADR-0045);
  era o `edge-tts`. `ToolboxAudioClient.synthesize` aceita ficar sem `voice` para usar a
  voz padrão do provedor.
- **Alterado** `read_normalization` também aceita `docstruct-text` 1.1.1 com o
  Docstruct 0.6.8, cujo `norm_fix` é o mesmo do 0.6.7 (#1307).
- **Alterado** `read_normalization` também aceita `docstruct-text` 1.1.1 com o
  Docstruct 0.6.7, cujo `norm_fix` é o mesmo do 0.6.6 (#1307).
- **Alterado** `read_normalization` também aceita `docstruct-text` 1.1.1 com o
  Docstruct 0.6.6, cujo `norm_fix` é o mesmo do 0.6.5 (#1302).
- **Alterado** `read_normalization` também aceita `docstruct-text` 1.1.1 com o
  Docstruct 0.6.5, cujo `norm_fix` é o mesmo do 0.6.4 (#1282).
- **Removido** `acessilia_sdk.operations` (`formula`, `page_judge` e `fusion`,
  com `Step`, `FormulaCrop` e os demais tipos de resultado) e a execução por trás
  dos comandos `formula` e `judge` (#639, #804). O SDK não compõe mais operação
  sobre o documento. Os dois comandos não chamam a Toolbox, informam na saída de
  erro as capacidades a chamar no lugar e terminam com o código 3; os nomes saem
  na próxima versão principal. `formula_document` e `judge_document` saem do
  `acessilia_sdk.cli`. Os clientes atômicos não mudam, e "Comandos
  descontinuados", no README, liga cada nome removido às chamadas dele.
- **Incompatível** `ToolboxDocxClient` e `ToolboxPdfUaClient` chamam a versão 2
  das suas capacidades (AEP-0002, tarefa 12A-3). O `export` recebe o documento
  canônico com `revision` e `lang`, não uma AST do Pandoc, e o do PDF/UA recebe
  `max_attempts`, as renderizações que a Toolbox pode gastar com fórmulas
  recusadas (0 a 8). Uma requisição acima de `MAX_REQUEST_BYTES` (16 MiB) levanta
  `ToolboxUploadTooLarge` sem fazer a chamada. Uma Toolbox sem a versão 2 é
  recusada.
- **Removido** `acessilia_sdk.toolbox.clients.pandoc_export`, com
  `PandocExportClient` e `pandoc_payload`.
- **Adicionado** `ToolboxCanonicalPrepareClient`, para
  `document.canonical.prepare@1` (AEP-0002, tarefa 12B): envia elementos aceitos,
  páginas montadas antes ou texto puro, e recusa uma resposta de outra
  capacidade, provider ou contrato, ou cuja origem ou cujos digests não conferem.
  As versões de runtime ficam no envelope para quem chama aceitar.
  `toolbox_canonical_prepare_provider` usa `docstruct-canonical` por padrão, e
  `toolbox_canonical_prepare_timeout_seconds`, 60.
- **Adicionado** `ToolboxCanonicalExportClient` para `document.export.canonical@1`
  (AEP-0002, tarefa 12A-2): envia um documento canônico com o perfil que o
  chamador autoriza, recusa a resposta de outra capacidade ou provider, ou que não
  traga a mesma origem, revisão, digest, formato e perfil, e baixa o TXT ou HTML verificado. O recibo não é baixado, e
  as versões de runtime ficam no `provenance` do envelope para o chamador
  aceitar. `toolbox_canonical_export_provider` usa `docstruct-export` por padrão,
  e `toolbox_canonical_export_timeout_seconds` é o timeout próprio do cliente.
  `document_digest` calcula o `source.digest`. Uma requisição acima de
  `MAX_REQUEST_BYTES` (96 MiB, o limite da capability) levanta
  `ToolboxUploadTooLarge` sem fazer a chamada.
- **Adicionado** `download_artifact(size_bytes=...)` recusa um arquivo cujo
  tamanho não é o declarado, antes de substituir o destino.
- **Adicionado** `SplitInfo.deprecated` nos resultados de dataset, um campo
  opcional que a Toolbox passou a publicar.
- **Adicionado** `endpoint_serves`: se um endpoint publica as capacidades e os
  providers informados e está com o armazenamento de artefatos disponível, lido
  do catálogo dele e do item `storage` de `/v1/ready`.

## 0.8.0 (2026-12-24)

- **Adicionado** `ToolboxStructureArrangeClient` para `document.structure.arrange@1` (#804), com a configuração `toolbox_structure_arrange_provider` (padrão `docstruct-arrange`), e `ToolboxError.capability`, que quem chama várias capacidades pode preencher para dizer qual falhou.
- **Adicionado** `grant_recovery`, `recovery_permission`, `may_submit` e o protocolo `RecoveryPermission` em `acessilia_sdk.toolbox.recovery` (#1068). O dono de uma recuperação automática pode pôr nela uma permissão que diz quais chamadas podem ser enviadas. Sem ela, a recuperação recusa todo envio, como antes.
- **Adicionado** `ToolboxProviderExecutionFailed`, subclasse de `ToolboxError` para `502 provider_execution_failed`: o provider foi alcançado e falhou nesta entrada. Como antes, não há nova tentativa nem failover, e `except ToolboxError` continua capturando. Código que compara `type(exc) is ToolboxError` precisa incluí-la.
- **Alterado** O provider padrão de `math.recognize@2` (`toolbox_math_recognize_v2_provider`) é `pp-formulanet` em vez de `rapid-latex-ocr` (#1068, D5). Ele exige uma Toolbox que vincule `pp-formulanet` à versão 2 (A11yDevs/acessilia-toolbox#339); uma anterior recusa a requisição. Quem define o provider não é afetado.
- **Corrigido** O `read_normalization` aceita as versões que a Toolbox publica para
  `document.text.normalize@1`: `docstruct-text` 1.1.1 com Docstruct 0.6.3 ou
  0.6.4, além de 1.0.0 com 0.5.8. `SUPPORTED_RUNTIMES` lista os pares aceitos, e
  qualquer outro continua recusado. `NormalizationProvenance.provider_version` é a
  versão recebida, e um `model_versions.provider` diferente é recusado. `PROVIDER_VERSION` e `DOCSTRUCT_VERSION` mantêm seus valores e
  agora nomeiam só a primeira combinação aceita.
- **Corrigido** O `make_client` leva `toolbox_math_recognize_v2_provider` de
  `ToolboxClientConfig.providers` para o `ToolboxMathClient`, que ignorava a
  chave e sempre pedia o padrão. Uma configuração que já define um provider ali
  passa a chamá-lo: se ele não atende ao `math.recognize@2`, a chamada falha com
  o erro tipado da Toolbox e nenhum outro provider é tentado. Chave ausente ou
  vazia mantém o padrão (`pp-formulanet`), um `recognize_v2_provider`
  explícito continua vencendo e `toolbox_math_recognize_provider` escolhe só a
  versão 1.
- **Adicionado** `ToolboxDurableClient.confirm_provider` e `toolbox.catalog.published_providers` (#1068): se o endpoint primário atende uma versão de uma capacidade com um provider, lido do catálogo. `/v1/providers` não informa a versão, então um snapshot não permite saber.
- **Adicionado** `ToolboxDurableClient.submission_authority` (#1068): a autoridade do endpoint primário quando ele aceita submissões duráveis de uma capacidade, confirmada sem admitir nada, e `ToolboxAuthorityUnconfirmed` caso contrário.
- **Adicionado** `ToolboxAudioClient` para `audio.synthesize@1` (#643): envia o texto, repassa a voz e o idioma e baixa o artefato MP3 verificado que a Toolbox armazena. A configuração `toolbox_audio_provider` tem padrão `edge-tts`, e `toolbox_audio_timeout_seconds` é o timeout próprio do cliente.
- **Incompatível** `acessilia_sdk.operations.fusion.extract_dual_fused` é um alias descontinuado sobre `document.fusion.candidate@1` (#1136, D-F3-5): o argumento `policy` foi removido e o argumento nomeado `candidate` (`ToolboxFusionCandidateClient`) passou a ser obrigatório; uma chamada que passe `policy=` ou omita `candidate` levanta `TypeError`. O candidato roda sua estratégia `default`; quem precisa de uma `FusionPolicy` chama `extract_dual_payloads` e funde os dois payloads por conta própria. Emite `DeprecationWarning` ao ser aguardado e é removido quando nenhum chamador de primeira parte restar e pelo menos uma versão minor do SDK tiver sido publicada com a descontinuação, ou na próxima major do SDK, o que ocorrer primeiro.
- **Alterado** A cadeia de fórmulas chama `math.recognize@2` e `pdf.render@3`
  (#1131, C-08). `recognize_formula` envia a região por referência de artefato
  — o artefato do próprio render — em vez de subir um recorte temporário, lê o
  documento publicado `artifact/math-recognition-result@2` (`outcome`,
  `candidates`, `equation_number`, `provenance`) e não ordena nada localmente:
  `FormulaCandidates` é substituído por `FormulaRecognition`. `crop_formula_region`
  envia a caixa como `raw_clip` com `clip_min_side` e `clip_policy`, então a
  Toolbox aplica o recorte best-effort; `FormulaCrop` guarda o artefato e os
  bytes. `ToolboxPdfClient.render` ganha os parâmetros do `pdf.render@3`
  (`shrink_to`, `raw_clip`, `clip_min_side`, `clip_policy`) e chama a versão 3
  apenas quando um deles vem, então todo chamador existente continua chamando
  `pdf.render@2`; `RenderedPage` informa `applied`, `no_op_reason` e um `image`
  que é `None` quando o render não produziu nada. `ToolboxMathClient` ganha
  `recognize_v2`/`recognize_v2_result` com chave de provider própria
  (`toolbox_math_recognize_v2_provider`, padrão `rapid-latex-ocr`).
- **Removido** `plan_downscale` de `acessilia_sdk.toolbox.clients.pdf`: ele lia
  dimensões PNG/JPEG com `docstruct.imaging` para planejar um `max_side`, que a
  Toolbox agora decide para `shrink_to`. `validate_shrink_to` é a substituição pura
  — nenhuma imagem é decodificada e nenhuma biblioteca de imagem é importada — e
  `raster_suffix` rotula o upload pelos primeiros bytes.
- **Adicionado** Várias versões de contrato de um mesmo id de capacidade no
  registro do SDK (`pdf.render@2`/`@3`, `math.recognize@1`/`@2`): cada cliente
  nomeia a versão contra a qual foi escrito, os auxiliares sem versão mantêm a
  entrada padrão do id, e `ToolboxPdfClient`/`ToolboxMathClient` chamam a sua
  versão explicitamente. Um `Requirement` também nomeia a versão que chama, então
  `missing_requirements` verifica aquela revisão publicada em vez da padrão do id.

- **Alterado** O código 413 `payload_too_large` agora levanta
  `ToolboxUploadTooLarge`, o mesmo tipo do teto de upload `upload_too_large`,
  de propósito: os dois recusam a extensão da requisição, nenhum sofre retry ou
  failover, e a mensagem levantada diz qual teto respondeu. O código informa o
  teto de entrada mais restrito da própria capacidade, publicado pela Toolbox
  em A11yDevs/acessilia-toolbox#311; classificá-lo mantém a fixture do
  mapeamento em dia com essa versão. Nenhum erro público novo, nenhuma mudança
  na semântica existente de `upload_too_large`, e a fixture de contrato do SDK
  agora fixa o par.
- **Descontinuado** Os comandos `formula` e `judge` do `python -m acessilia_sdk`
  (#639, #804). Eles serão removidos na próxima versão principal. Cada um
  imprime na saída de erro uma linha, também mostrada na ajuda e quando os
  argumentos são inválidos, com as capacidades a chamar pelos clientes Python no
  lugar: `pdf.render@3`, `math.recognize@2`,
  `math.convert` e `math.verbalize` para o `formula`; `pdf.render@2` e
  `document.adjudicate.page` para o `judge`. O JSON na saída padrão e os códigos
  de saída não mudam, e os dois ainda rodam a composição no SDK. Essa
  composição sai depois que uma versão minor for lançada com este aviso e antes
  do gate G04 da release 0.3.0 do Core, que pode vir antes da versão principal; "Comandos descontinuados", no README, descreve
  os dois passos.
- **Descontinuado** `acessilia_sdk.operations.formula`: `crop_formula_region`,
  `recognize_formula`, `convert_formula`, `verbalize_formula`, `speak_formula`
  e `formula_chain` emitem um `DeprecationWarning` quando aguardadas (`await`)
  e, no mais, se comportam como antes. Chame `ToolboxPdfClient.render` (a caixa
  como `raw_clip`), `ToolboxMathClient.recognize_v2_result`, `convert` e
  `verbalize` no lugar; nenhuma capacidade composta as substitui. O módulo não
  importa mais docstruct: seu tipo de caixa é estrutural e sua regra de origem
  é local, fixada contra a comparação do próprio docstruct por um teste. O
  comando `formula` não emite esse aviso; a descontinuação dele está acima. O alias é removido quando não restar
  nenhum chamador do próprio projeto e pelo menos uma versão minor do SDK
  tiver sido lançada com a descontinuação, ou na próxima versão major do SDK,
  o que ocorrer primeiro; `FormulaCrop` e `Step` então passam a módulos
  próprios. O README informa os consumidores conhecidos (#1136, D-F3-5).
- **Adicionado** `conversion_text` e `verbalization_text` em
  `acessilia_sdk.toolbox.clients.math`: os leitores de uma resposta de
  `math.convert` (por direção) e de uma resposta de `math.verbalize`, movidos
  das operações de fórmula para que o core e o alias os leiam do mesmo jeito.
- **Descontinuado** `acessilia_sdk.operations.page_judge`: `render_judge_page`,
  `judge_page` e `page_judgement` emitem um `DeprecationWarning` quando
  aguardadas (`await`) e, no mais, se comportam como antes. Chame
  `ToolboxPdfClient.render` e `ToolboxAdjudicateClient.judge_page` no lugar;
  nenhuma capacidade composta as substitui. O comando `judge` não
  emite esse aviso; a descontinuação dele está acima. O alias é removido quando não restar nenhum chamador do próprio projeto
  e pelo menos uma versão minor do SDK tiver sido lançada com a
  descontinuação, ou na próxima versão major do SDK, o que ocorrer primeiro. O
  README informa os consumidores conhecidos (#1136, D-F3-5).
- **Alterado** O texto voltado ao chamador levantado ou impresso por
  `acessilia_sdk.toolbox.catalog`, `acessilia_sdk.toolbox.client` e
  `acessilia_sdk.cli` agora é resolvido via `acessilia_sdk.i18n` (catálogos
  pt-BR e en em `acessilia_sdk/toolbox/locales/`) em vez de strings
  escritas à mão, conforme a decisão do mantenedor sobre a política de
  idioma para a #1120. Cada módulo mantém seu próprio idioma padrão
  anterior: as mensagens de `catalog`, antes fixas em português (incluindo o
  helper compartilhado `capability_unavailable_reason` introduzido pela
  #1114), continuam padrão `pt_BR` — sem mudança, pois
  `test_toolbox_availability_gate.py` do Core depende exatamente desse
  texto; as mensagens de `client` e `cli` continuam padrão `en_US`, o que
  vale para todas as suas mensagens menos duas: as mensagens de timeout e de
  falha de conexão do `health()` de `client` eram elas próprias fixas em
  português antes desta mudança (nenhum chamador dependia desse texto) e
  agora são em inglês por padrão, com o texto em português anterior movido
  para a tradução `pt_BR`. Os dois idiomas agora estão disponíveis para cada
  mensagem convertida, selecionáveis por tarefa com
  `acessilia_sdk.i18n.context.set_request_locale(...)`. Nenhum tipo de
  exceção, condição de levantamento ou formato de retorno mudou; apenas o
  texto das mensagens passa a vir dos catálogos.
- **Alterado** `TOOLBOX_CAPABILITIES` agora vincula `math.convert` e
  `math.verbalize` a `contract_version=2` (reutilizando `mathml@1` e
  `verbalized@1`), consumindo o preparo in-process de `bare_latex` e
  `named_operators` da Toolbox (Lote 2a/2b). Uma Toolbox que publique apenas
  `@1` é rejeitada de forma fail-closed pelo gate de disponibilidade `#848` e
  pelas checagens de failover, enquanto a coexistência `@1` + `@2` é aceita
  (#1112).
- **Adicionado** `ToolboxFusionCandidateClient` (`acessilia_sdk.toolbox.clients`)
  para a capacidade publicada `document.fusion.candidate@1`, junto com o
  provider padrão `toolbox_fusion_candidate_provider` (`docstruct-fusion`) e o
  vínculo de resultado (`fusion-candidate-result@1`). O cliente apenas
  transporta o envelope JSON de requisição/resposta; parsing, verificação e
  qualquer decisão de adoção permanecem no Core (#1117, #804 F1b).
- **Alterado** `CatalogSnapshot.capabilities` (`acessilia_sdk.toolbox.catalog`)
  agora rastreia toda versão publicada pela Toolbox por capacidade como um
  `frozenset[int]`, em vez de reduzi-las à mais alta. O novo helper público
  `capability_unavailable_reason` passa a embasar `missing_requirements` e
  `_require_published` com verificações de pertencimento de versão, de modo
  que uma Toolbox publicando `@1` e `@2` juntas não rejeita mais um cliente
  que ainda exige `@1`. O `catalog_document` (comando
  `python -m acessilia_sdk ... catalog`) agora imprime as versões de cada
  capacidade como uma lista ordenada em vez de um único inteiro; é uma
  mudança não versionada de saída de inspeção, não um contrato público
  (#1114).
- **Alterado** 409 `operation_cancelled` agora levanta `ToolboxOperationCancelled`,
  um `ToolboxError` direto fora das famílias de indisponibilidade e violação de
  contrato e excluído de `FAILOVER_ERRORS`: nunca sofre retry ou failover.
  `acessilia_sdk.operations.fusion.extract_dual_fused` propaga esse erro sem
  alterações a partir de qualquer um dos provedores, em vez de degradar para o
  provedor sobrevivente ou levantar `DualFusionUnavailable`, e cancela a
  extração irmã ainda em execução em vez de deixá-la terminar em segundo plano
  (#1003).
- **Alterado** Os demais códigos publicados da Toolbox agora têm erros tipados
  no SDK: 404 `dataset_not_found`, `split_not_found`, `item_not_found` e
  `operation_not_found` levantam suas próprias classes `Toolbox*NotFound` em
  vez de cair em `ToolboxArtifactNotFound`; 409 `provider_not_bound` levanta
  `ToolboxProviderNotBound` (um `ToolboxCapabilityError`); 413
  `upload_too_large` levanta `ToolboxUploadTooLarge`. Nenhum sofre retry ou
  failover, e 404 sem código/legados continuam em `ToolboxArtifactNotFound`.
  Uma base compartilhada `ToolboxResourceNotFound` mantém o failover de
  artefato/id tratando qualquer 404 tipado de recurso como ausente. O
  mapeamento `(status, código)` é fixado por uma fixture anotada com a geração
  da taxonomia da Toolbox, e o CI a compara com a fonte publicada da Toolbox;
  502 `dataset_provider_error` continua `ToolboxProviderUnavailable` para
  preservar retry/failover.
- **Corrigido** Metadados de clip do `pdf.render@2` e números de span do
  `document.text.spans@1` agora recusam inteiros fora do intervalo finito de
  float, além de NaN e infinito nos spans, com `ToolboxContractViolation`;
  nenhum `OverflowError` escapa (#1016).
- **Alterado** Um HTTP 404 com `capability_not_found` agora levanta
  `ToolboxCapabilityNotFound`, e um com `provider_not_found` levanta
  `ToolboxProviderNotFound`; ambos herdam de `ToolboxCapabilityError`. As
  respostas 400 legadas com esses códigos passam pelos mesmos tipos. Um 404
  sem eles, incluindo `artifact_not_found`, continua
  `ToolboxArtifactNotFound`. Nenhum dos erros tipados de configuração é
  repetido. A execução de capacidade não sofre failover por eles; o download de
  artefato avança para o próximo endpoint compatível, como a ADR-0014 define
  para 404, e uma falha mista em todos os endpoints mantém cada causa tipada
  (#949).
- **Corrigido** `plan_downscale` recusa qualquer inteiro positivo antes de
  convertê-lo para float, então um inteiro fora do intervalo de float não
  levanta mais `OverflowError`; escalas não positivas e não finitas continuam
  levantando o `ValueError` documentado (#864).
- **Corrigido (revisão da 0.7.1)** A construção direta de `NormalizationBatch`
  agora valida correspondência canônica de payload/alvos, DTOs estritos, limites
  e unicidade uma vez, antes de qualquer tentativa HTTP. Listas do chamador são
  capturadas; retries reutilizam os mesmos bytes imutáveis já validados (#950).
- **Adicionado (0.7.1)** `ToolboxTextNormalizeClient` para o contrato publicado
  `document.text.normalize@1`, modelos estritos de alvo/resultado gerados,
  lotes imutáveis (256 alvos / 1 MiB UTF-8 serializado), vetores de fingerprint
  compartilhados com o provider e validação de proveniência/contagem/ordem/flags.
  `toolbox.text_normalization` exporta DTOs e funções do protocolo; a configuração
  de provider continua explícita. Sem fallback local de normalização (#929).

- **Alterado** `ToolboxUnavailable` agora escolhe uma mensagem adequada às suas
  causas em vez de sempre alegar indisponibilidade. Quando ao menos uma causa
  não é exclusivamente timeout ou indisponibilidade (por exemplo, uma
  `ToolboxContractViolation`, o `ToolboxError` puro de um HTTP 500 não mapeado,
  ou uma recusa de capacidade/catálogo), a mensagem é
  `No Toolbox provider completed the request (...)`. A redação é genérica entre
  capacidades e não afirma que o provider executou a requisição; as causas
  tipadas mantêm essa distinção. `causes` continua listando todas as falhas e
  sua ordem, e a redação padrão para causas de timeout/rede não muda (#700).
- **Documentação** `extract_dual_fused` agora declara que todo `ToolboxError`
  degrada, incluindo uma violação de contrato, e que o extrator do core
  classifica uma violação de contrato do mesmo jeito no modo dual, enquanto
  suas recusas permanentes do documento ainda derrubam o job pelo primário
  (#699).
- **Alterado** `DualFusionUnavailable` agora monta a mensagem padrão a partir de
  `failures`, acrescentando `provedor: ExceptionType` para cada entrada (por
  exemplo `No provider available for extraction (docling:
  ToolboxContractViolation; mineru: ToolboxProviderUnavailable)`). O prefixo
  `No provider available for extraction` é mantido, então quem o compara
  continua funcionando, e um `message` explícito continua valendo. Um provedor
  que respondeu fora do envelope deixa de ser descrito erroneamente como
  indisponível, embora o prefixo mantido ainda o diga -- o parêntese nomeia o
  tipo real da falha (#672).

## 0.7.0 (2026-11-24)

- **Adicionado** `plan_downscale` em `acessilia_sdk.toolbox.clients.pdf`: a
  decisão pura que `downscale_image` toma antes de tocar a Toolbox. Ela valida
  `scale`, lê as dimensões do cabeçalho PNG/JPEG e devolve o `max_side` do
  render com o sufixo do arquivo, ou `None` quando a imagem não encolheria.
  `downscale_image` passa a usá-la, e o payload de visão do Core pula imagens
  não reduzíveis pela mesma regra, em vez de repeti-la (#636).

## 0.6.0 (2026-11-22)

- **Adicionado** `resolve_findings` em `acessilia_sdk.i18n.translation`:
  formata findings estruturados `(msgid, kwargs)` por um lookup de locale
  fornecido pelo chamador, para localizar resultados de validação sem
  reconstruir argumentos a partir de strings formatadas (#656).

## 0.5.0 (2026-11-22)

- **Adicionado** `client_timeout_keys()` em `acessilia_sdk.toolbox.clients`: o
  `timeout_key` de cada cliente exportado que tem timeout próprio, para quem
  monta um `ToolboxClientConfig` a partir das suas configurações (#656).

## 0.4.0 (2026-11-22)

- **Adicionado** `acessilia_sdk.i18n.translation` com `compile_catalog`,
  `catalog_for`, `gettext` e `ngettext`: compilação de `.po` em memória,
  fallback para o locale default/identidade em inglês e lookup gettext/plural.
  O dono fornece o diretório de catálogos e a política de locale (#712).
- **Adicionado** `acessilia_sdk.i18n.context` com o override de locale por
  tarefa (`request_locale`, `set_request_locale`, `reset_request_locale`); o
  core mantém a política do locale do servidor e compõe os dois (#712).
- **Adicionado** `acessilia_sdk.i18n.negotiation` com expansão de candidatos,
  dicas do shell e negociação via Babel (`negotiate_locale`,
  `negotiate_server_locale`); quem chama fornece os locales disponíveis e o
  default, então o SDK não impõe política de aplicação (#712). O SDK agora
  depende de Babel para essa infraestrutura genérica.
- **Adicionado** `acessilia_sdk.i18n` com `parse_locales` e `normalize_locale`,
  o parser e o normalizador genéricos de listas de locales compartilhados pelo
  core e pelo serviço. O core mantém seus catálogos e políticas; o restante da
  infraestrutura mudou no mesmo release (#712).
- **Corrigido** `extract_dual_fused` rejeita uma resposta de
  `document.structure.extract` cujo `status` não seja `succeeded`, mesmo que
  traga um objeto `document`; ela é registrada como
  `ToolboxContractViolation`, sem `Step`, alinhada ao contrato do transporte
  (#698).
- **Corrigido** `acessilia_sdk.runtime.run_sync` também fecha a corrotina quando
  `asyncio.run` falha antes de um event loop assumir a posse -- por exemplo uma
  política de event loop personalizada cujo `new_event_loop` levanta erro, ou
  esgotamento de recursos -- para que o caminho sem loop não a deixe vazar
  para um `RuntimeWarning: coroutine ... was never awaited` posterior (#668).
  A docstring agora cobre os dois caminhos.
- **Corrigido** `extract_dual_fused` trata uma resposta de
  `document.structure.extract` fora do envelope (não é um objeto JSON, ou não
  traz o objeto `document`) como `ToolboxContractViolation` registrada em
  `failures`, sem emitir um `Step`, em vez de um passo bem-sucedido com um
  payload inválido; no caminho de artefato, a violação não dispara nova
  tentativa de upload. Assim, `DualFusionUnavailable` deixa de ser levantada com
  `failures` vazio (#635).
- **Corrigido** `acessilia_sdk.runtime.run_sync` agora fecha a corrotina quando
  o preparo do worker falha -- cópia do contexto, criação do executor ou envio
  do trabalho -- em vez de deixá-la sem `await` e emitir depois
  `RuntimeWarning: coroutine ... was never awaited` (#634). A docstring agora
  documenta que, dentro de um event loop em execução, a chamada bloqueia esse
  loop até a worker thread terminar.
- **Alterado** `acessilia_sdk.runtime.run_sync` agora copia o contexto
  `contextvars` do chamador para a worker thread quando chamado dentro de um
  event loop em execução, propagando `operation_context` e variáveis de escopo
  de requisição através da fronteira síncrono/assíncrono (#612).
- **Adicionados** `check_renderable` e `downscale_image` em
  `acessilia_sdk.toolbox.clients.pdf` (#612): pré-validação de tipos de mídia
  contra `RENDER_MEDIA_TYPES` e redução de escala de PNG/JPEG compondo
  `docstruct.imaging.image_dimensions` com `ToolboxPdfClient.render`.
- **Adicionado** `acessilia_sdk.operations.fusion` (`extract_dual_fused`,
  `DualFusionResult`, `DualFusionUnavailable`, ADR-0017, #612): extração
  paralela com dois provedores em `document.structure.extract` (reutilizando
  `artifact_id` com fallback para upload em `ToolboxArtifactNotFound`) composta
  com `docstruct.fusion.payload.fuse_extraction_payloads`; quando os dois
  provedores falham com `ToolboxError`, levanta `DualFusionUnavailable`
  (subclasse de `ToolboxProviderUnavailable`) preservando `failures` e
  `artifact_fallbacks`. Piso da dependência `acessilia-docstruct` ajustado para
  `>=0.5.8,<0.6`.

- **Adicionado** o subcomando `judge` em `python -m acessilia_sdk` e o auxiliar
  `judge_document` em `acessilia_sdk.cli` (ADR-0017, #614): renderiza uma
  página com `page_judgement`, envia duas transcrições candidatas (em texto
  direto ou a partir de arquivos UTF-8) para `document.adjudicate.page`, grava
  opcionalmente o PNG renderizado (`--page-output`) e imprime o julgamento e a
  proveniência dos passos em JSON sem aplicar um limiar de decisão.

- **Corrigido** um `502` que a Toolbox responde com
  `code: "provider_execution_failed"` (o provider foi alcançado e falhou no
  documento) levantando `ToolboxProviderUnavailable`. Agora ele levanta um
  `ToolboxError` simples, como um `500`, e por isso não é repetido nem enviado a
  outro endpoint. Um `502` sem esse código, de um gateway que não alcança a
  Toolbox, continua levantando `ToolboxProviderUnavailable` (#608).

- **Adicionado** o juiz de página, a segunda operação do SDK (ADR-0017, #470
  fase 4): `acessilia_sdk.operations.page_judge`. O `render_judge_page`
  renderiza uma página inteira para o juiz (`pdf.render`, 144 dpi, lado maior
  de 1600 px); o `judge_page` pergunta ao `document.adjudicate.page` qual de
  duas transcrições a página contém e lê `pB` (como o
  `page_judgement_probability` lê), `pB_ab`, `pA_ba` e `model`; o
  `page_judgement` roda os dois e repassa aos passos `dpi`, `max_side`,
  `prompt` e `use_remote_cache`. Uma resposta sem `pB` válido é um julgamento
  cujo `p_b` é `None`. Os erros tipados são levantados sem alteração.

- **Adicionado** registros REST e leitores de arrays de datasets gerados, com métodos tipados adicionais que preservam paginação, nulls, caminhos de artefatos e compatibilidade da sincronização bruta (#213).

- **Corrigido** os leitores tipados de estrutura e layout MinerU agora executam
  a validação canônica do docstruct após validar o payload. IDs de elementos
  duplicados, referências a pais ou páginas inexistentes e outros problemas
  canônicos geram `ToolboxContractViolation` (#585).

- **Adicionado** leitores tipados de layout e estrutura que reutilizam documentos e geometria canônicos do docstruct, preservam metadados do produtor e validam as duas variantes publicadas de layout (#213).

- **Corrigido** `ToolboxMathClient.recognize_result` agora informa envelopes ou
  documentos inválidos como `ToolboxContractViolation` e preserva os campos de
  extensão de registros completos de expressões individuais. Listas legadas de
  fórmulas mantêm a normalização existente (#583).
- **Corrigido** a serialização de resultados gerados converte recursivamente
  extensões que contêm modelos, incluindo arrays e mapas aninhados, em valores
  compatíveis com JSON (#583).

- **Adicionado** bindings gerados para nove documentos execute selecionados da Toolbox, acessores tipados adicionais e metadados de renderização, com validação limitada aos schemas e sem novas dependências de execução (#213).


- **Adicionado** identificadores de operação e cancelamento (ADR-0019):
  `operation_context` e `operation_attempt` anexam `task_id`, um
  `operation_id` estável e um `attempt_id` novo aos cabeçalhos de capacidade e
  artefato da Toolbox, sem ler configuração. `ToolboxOperationClient.cancel`
  pede a todos os endpoints configurados que parem uma operação, com um único
  timeout curto, e devolve `OperationCancelResult` (`cancel_requested`,
  `cancelled`, `finished`, `failed` ou `not_found`) em vez de levantar;
  `not_found` só quando todos os endpoints responderam 404, e um endpoint
  inconclusivo torna o resultado `failed`. Um cancelamento que falha fica para
  o chamador registrar (#409).
- **Adicionado** `convert_formula` e `verbalize_formula` em
  `acessilia_sdk.operations.formula`, um passo por capacidade (`math.convert`,
  nas duas direções, e `math.verbalize`), cada um devolvendo um `FormulaText`
  (o texto, `""` quando a resposta não traz nenhum, e o `Step` dele). O
  `speak_formula` passa a rodar os dois; o resultado dele não muda para
  respostas dentro do contrato. Quem trata
  as duas capacidades separadamente, como o core, chama os passos (fase 3 da
  #470).
- **Alterado** uma resposta do `math.convert` ou do `math.verbalize` fora do
  contrato (sem objeto `document`, ou com um valor que não é texto, `null`
  incluído) levanta `ToolboxContractViolation` nesses passos e no
  `speak_formula`, em vez de passar por uma fórmula sem esse texto. Uma
  resposta cujo documento não traz a chave continua sendo `""`. O
  `convert_formula` recusa uma `direction` diferente de `latex-to-mathml` e
  `mathml-to-latex` com `ValueError`.

- **Adicionado** `acessilia_sdk.operations.formula`, a primeira operação do SDK
  (ADR-0017, fase 3 da #470): `crop_formula_region` renderiza a caixa de uma
  fórmula a 200 dpi com o `pdf.render` (uma caixa inutilizável, ou um recorte
  mais fino que 4 unidades, não gera recorte, e nunca vira a página inteira);
  `recognize_formula` envia o recorte ao `math.recognize` e ordena os
  candidatos de LaTeX; `speak_formula` converte o LaTeX em MathML e o
  verbaliza; `formula_chain` roda os três para uma fórmula. Cada passo informa
  a capacidade, o provider e os parâmetros, e levanta os erros tipados sem
  alteração. A linha de comando ganha o `formula`, que roda a cadeia e imprime
  cada passo em JSON.
- **Alterado** o SDK passa a depender do `acessilia-docstruct` (`>=0.5,<0.6`),
  pelo `best_effort_clip` e pelo `ranked_latex_candidates`. O docstruct não está
  num índice de pacotes: instale `./libs/docstruct`, ou o wheel de release dele,
  antes do SDK. Dentro do repositório, o uv o resolve pelo caminho.

- **Alterado** `ToolboxEndpoint` agora recusa, na construção, um `base_url` cuja
  porta não é numérica ou está fora de 0–65535, e qualquer URL que o `httpx`
  não consiga interpretar, com `ValueError`. Um `TOOLBOX_BASE_URL` mal
  configurado passa a ser reportado pelo gate de disponibilidade como Toolbox
  indisponível, em vez de surgir depois como `httpx.InvalidURL`; a checagem de
  porta própria da linha de comando saiu, porque `parse_endpoints` já a cobre
  (#438).
- **Documentada** a API pública: o que cada módulo lista em `__all__`
  (ADR-0018). Um nome fora dele é interno e pode mudar em qualquer release. A
  tabela do README a resume, agora incluindo o `ToolboxPdfValidateClient`, e o
  `tests/test_public_api.py` a confere contra o `__all__`. Nenhum código mudou.
- **Adicionado** `page_judgement_probability(document)` em
  `acessilia_sdk.toolbox.clients.adjudicate`: o `pB` de uma resposta do
  `document.adjudicate.page` como float em [0, 1], ou `None` quando ausente,
  não numérico, NaN ou fora do intervalo. A leitura do core veio para cá
  (#402).
- **Adicionado** `RENDER_MEDIA_TYPES` em `acessilia_sdk.toolbox.clients.pdf`: as
  entradas que o `pdf.render@2` abre (PDF, PNG, JPEG), para quem chama conferir
  antes de enviar um arquivo. O próprio `render` não confere, como antes (#402).
- **Adicionado** `ToolboxPdfClient.text_spans_by_page(file_path, artifact_id, *, pages,
  use_remote_cache)`: a página `text-spans@1` de cada página pedida, por número
  de página. Pede cada página uma vez, em ordem, em chamadas de no máximo
  `TEXT_SPANS_MAX_PAGES` páginas, e não faz chamada sem páginas; cada resposta é
  conferida como `text_spans` confere. Os lotes do core vieram para cá (#402).

## 0.3.0 (2026-11-11)

- **Adicionados** `run` e `upload` à linha de comando. `run CAPACIDADE` chama
  qualquer capacidade `execute` do registro por
  `POST /v1/capabilities/{id}:execute`, com o provider e a versão de contrato
  do registro (a menos que `--provider` diga outro), uma entrada dada por
  `--file` ou `--artifact`, e `--language`, `--parameters` (um objeto JSON) e
  `--no-cache` opcionais; imprime o envelope da resposta. `upload ARQUIVO`
  armazena um arquivo e imprime seu id de artefato. `dataset list | describe
  | splits | items | item | artifact | sample | sync` alcançam as oito rotas
  `dataset.*` pelo `ToolboxDatasetClient`, então toda capacidade `rest` do
  registro tem um comando; `run` recusa uma capacidade `rest` antes de
  qualquer requisição e indica esse comando, e recusa uma capacidade fora do
  registro. Todo comando informa na saída de erro cada endpoint do qual faz
  failover (#402).
- **Alterado** `--timeout` sem valor: `catalog` mantém seus 10 s; `run`,
  `upload` e `download` usam o padrão dos clientes, porque uma capacidade pode
  rodar por minutos. Antes desta versão, `download` também usava 10 s.
- **Adicionada** uma linha de comando, `python -m acessilia_sdk`
  (`acessilia_sdk.cli`): `catalog` imprime o catálogo do primeiro endpoint em
  JSON, e `download` baixa um artefato armazenado, conferido contra o digest e
  gravado de forma atômica, tentando os endpoints em ordem. A configuração vem
  só de argumentos (`--endpoint`, `--api-key-file`, `--timeout`); código de
  saída 1 para falha da Toolbox ou do sistema de arquivos, 2 para argumentos
  inválidos (#402).
- **Adicionado** `recognized_formulas(document)` (`acessilia_sdk.toolbox.clients.math`):
  as fórmulas de um documento do `math.recognize@1` como uma lista, qualquer
  que seja o formato da resposta do provider (`artifact/latex@1` dos modelos de
  chip, uma lista `formulas` do `docling-math`). Veio sem mudança do
  `toolbox_math_tools` do core, que continua decidindo o que fazer com o
  resultado (#402).
- **Adicionados** `artifact_endpoint_urls(*clients)` e `one_artifact_endpoint(*clients)`
  (`acessilia_sdk.toolbox.artifacts`): as URLs que um conjunto de clientes pode
  usar, e se um id de artefato pode ser compartilhado entre eles (no máximo uma
  URL; ADR-0006, ADR-0013). Eram helpers privados do extrator do core, que
  continua decidindo entre enviar por upload ou mandar o arquivo (#402).
- **Adicionado** `ToolboxDatasetClient.list_all_items(dataset_id, split, *,
  revision, limit, page_size)`: todos os itens de um split, ou os primeiros
  `limit`, lidos página a página num só cliente (`MAX_PAGE_SIZE = 1000`, o
  limite da Toolbox); uma página que falha levanta seu erro tipado, em vez de
  devolver uma lista parcial. O harness de benchmark pagina com ele (#402).
- **Adicionado** `read_catalog` aceita um `api_key` opcional, usado quando o
  endpoint não tem chave própria, como fazem os clientes de capacidade. O gate
  de disponibilidade do core passa a chave dos seus clientes com o endpoint
  primário deles (#402).
- **Adicionado** `read_catalog(endpoint, *, timeout_seconds)`
  (`acessilia_sdk.toolbox.catalog`): lê o catálogo de um endpoint num cliente
  HTTP de vida curta, com o timeout por requisição do chamador e sem retries.
  O gate de disponibilidade do core passa a usá-lo, em vez de montar o próprio
  cliente (#402).
- **Adicionados** `ArtifactReference` (`acessilia_sdk.toolbox.reference`), o
  `artifact/reference@1` publicado, gerado a partir do schema da Toolbox; o
  `parse_reference`, que também confere `digest == artifact_id`; e o
  `ToolboxArtifactClient.upload_reference`. `upload()` e `ArtifactRef.parse`
  não mudam (#185).
- **Alterado** O `output_schema` e o `idempotent` do registro são gerados a
  partir do contrato publicado pela Toolbox, pelo
  `scripts/generate_sdk_bindings.py` do core (#213); os ids permitidos,
  versões, transportes, chaves de provider e rótulos continuam escritos à mão
  em `_selected(...)`. O `TOOLBOX_CAPABILITIES` não muda, campo a campo.
- **Alterado** Retries e failover valem só para capacidades que o registro
  marca como `idempotent` (ADR-0006, #406). Após um timeout ou uma instância
  indisponível, uma chamada a `dataset.sample` tem uma tentativa no primeiro
  endpoint e levanta o erro dessa tentativa; antes ela era reenviada, ao mesmo
  e a outro endpoint. As capacidades idempotentes mantêm retries, backoff e
  failover.
- **Alterado** `ToolboxCapability` tem um campo nomeado obrigatório `idempotent`,
  o `execution.idempotent` do manifesto na `contract_version`. Toda entrada do
  registro o define; só `dataset.sample` é `False` (#406). Quem monta o próprio
  `ToolboxCapability` precisa passá-lo.

## 0.2.0 (2026-11-09)

- **Adicionados** `ToolboxClientConfig` e `make_client` (`acessilia_sdk.toolbox.config`,
  também exportados por `acessilia_sdk.toolbox`). Quem chama monta toda a
  configuração do cliente como valores explícitos e recebe um cliente
  configurado, sem instalar o core. O `make_toolbox_client` do core passa a
  delegar a eles; os clientes que ele monta não mudam (#402, passo 1).
- **Adicionado** um teste que falha se algum módulo do SDK ler o ambiente do
  processo (`os.environ`, `os.getenv`, sob qualquer nome com que `os` seja
  importado), como pede a ADR-0002.
- `acessilia_sdk.__version__` informa 0.2.0, e um teste o mantém igual à
  versão do `pyproject.toml`.

## 0.1.0

A primeira versão, anterior a este histórico: o registro de capacidades, o
transporte, os clientes por capacidade, endpoints e failover, artefatos, o
catálogo, os helpers do gateway VLM e o `run_sync`.
