# Matriz de capacidades Toolbox × core

> Você também pode ler esta documentação em **inglês**: [English](toolbox_capability_matrix.md)

Esta é a fonte de verdade única para o contrato entre o core
(`A11yDevs/acessilia`) e o gateway de capacidades (`A11yDevs/acessilia-toolbox`).
Ela é verificada mecanicamente por `scripts/check_capability_contract.py` e por
`tests/test_toolbox_contract_drift.py`.

## Por que isto existe

O core alcança a Toolbox fixando em código ids de capacidade e de provider que são
declarados em outro repositório. Nada verificava se os dois lados continuavam de
acordo, então renomear uma capacidade no lado da Toolbox produzia um cliente que só
podia falhar em tempo de execução — a falha aparecia como `ToolboxCapabilityError` em
um documento de usuário, não como build quebrado.

A matriz abaixo é o *contrato*. A Toolbox publica o lado dela como
`contract/toolbox-contract.json`, no repositório e em cada release; a CI confere
o registro do SDK contra o arquivo publicado na branch correspondente da
Toolbox. O verificador também roda contra uma Toolbox em execução (`--url`) ou
contra `tests/fixtures/toolbox-contract.json`, uma cópia do arquivo publicado
atualizada com `scripts/capture_toolbox_contract.py --ref <immutable-toolbox-sha>`,
substituindo o marcador pelo SHA de 40 caracteres do commit revisado. Capturas de
uma Toolbox em execução usam `--out` explícito fora de `tests/fixtures` e nunca
substituem as entradas da geração.

## Pontos de acionamento exigidos por capacidade

Uma capacidade só é *acionável* no core quando os quatro elos existem. A falta
de um elo identifica uma lacuna de integração; não prova que a capacidade seja
morta. Para capacidades Dr.DocBench, investigue especialmente o caminho
evidência → obrigação → `problem.pddl` → método → handler → efeito verificável,
sem descartar a capacidade por falta de acionamento atual.

| Elo | Artefato | Local |
|---|---|---|
| Entrada no registro | `ToolboxCapability` (id, versão, configuração de provider, schema de saída) | `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py` |
| Cliente | subclasse de `ToolboxCapabilityClient` chamando o id registrado, criada no core com `make_toolbox_client` | `libs/sdk/src/acessilia_sdk/toolbox/clients/*.py` |
| Default de provider | `PROVIDER_DEFAULTS`, lido por `TOOLBOX_*_PROVIDER` no `Settings` | `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py` |
| Manifest | `capabilities/*.yaml` | `acessilia-toolbox` |
| Registro do provider | entrada em `providers-config.yaml` com adapter | `acessilia-toolbox` |

Para o trabalho guiado por planejamento há dois elos adicionais: a entrada de
obrigação/método em `DEFAULT_METHOD_COSTS` (`libs/core/src/acessilia_core/manifest/builder.py`),
um handler em
`METHOD_HANDLERS` (`libs/core/src/acessilia_core/pipeline/handlers/registry.py`) e uma evidência real que faça o
compilador emitir os fatos necessários em `problem.pddl`.

## Matriz

Legenda de **Caminho de chamada**: como o core alcança a capacidade.

| Capacidade | Cliente | Default de provider no core | Provider na Toolbox | Caminho de chamada |
|---|---|---|---|---|
| `document.structure.extract` | `acessilia_sdk/toolbox/clients/structure.py` | `TOOLBOX_PROVIDER=docling` | `docling`, `mineru`; a Toolbox também tem `nougat` e `teleocr`, que o Core recusa antes do primeiro plano | `ToolboxManifestExtractor` → extração do PDDL; com `FUSION_MODE=dual`, também compara o provider secundário e repassa evidências por página ao builder do manifesto |
| `document.layout.analyze` | `acessilia_sdk/toolbox/clients/layout.py` | `TOOLBOX_LAYOUT_PROVIDER=docling-layout` | `docling-layout`, `mineru-layout` | sem chamador no core desde a remoção do pipeline legacy; o cliente do SDK e os testes E2E dele permanecem |
| `document.ocr` | `acessilia_sdk/toolbox/clients/ocr.py` | `TOOLBOX_OCR_PROVIDER=docling-ocr` | `docling-ocr`, `mineru-ocr` | nenhum chamador no core; o cliente do SDK continua, com seus testes unitários e E2E, disponível para scripts |
| `math.recognize` | `acessilia_sdk/toolbox/clients/math.py` | versão 2: `TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER=pp-formulanet` | versão 2: `rapid-latex-ocr`, `pp-formulanet`; versão 1: `pp-formulanet`, `docling-math`, `rapid-latex-ocr` | a versão 2 é a que o core chama (#1131): `toolbox_math_tools.py` → `_enrich_formula_latex`, no passo `formula-recognizer` do plano (recortes de fórmula que o extrator deixou sem LaTeX). O modelo de visão é o fallback quando a imagem é recusada, a capacidade está indisponível ou nenhum candidato concorda com a camada de texto; um `legitimate_absence` explícito não tem fallback. Um job do [piloto de compromisso](logical-commitment-pilot.pt-br.md) não tem fallback nenhum: é recusado antes de reservar qualquer chamada quando a Toolbox não atende o provider selecionado na versão 2. A versão 1 e `TOOLBOX_MATH_RECOGNIZE_PROVIDER` (`pp-formulanet`) continuam só para quem pede a versão 1 diretamente |
| `math.convert` | `acessilia_sdk/toolbox/clients/math.py` | `TOOLBOX_MATH_PROVIDER=math-speech` | `math-speech` | versão 2 (`bare_latex` e `named_operators` absorvidos em `latex-to-mathml`, #1112): `toolbox_math_tools.py` → builder canônico (MathML das fórmulas), handler `mathml` do PDDL e piloto causal |
| `math.verbalize` | `acessilia_sdk/toolbox/clients/math.py` | `TOOLBOX_MATH_PROVIDER=math-speech` | `math-speech` | versão 2 (`bare_latex` e `named_operators` incluindo fala pt-BR absorvidos, #1112): `toolbox_math_tools.py` → builder canônico (texto alternativo das fórmulas), handler `latex-verbalizer` do PDDL e piloto causal |
| `document.math.mark_inline` | `acessilia_sdk/toolbox/clients/inline_math.py` | `TOOLBOX_INLINE_MATH_PROVIDER=docstruct-math` | `docstruct-math` | contrato 1 (#1132, C-09): a detecção e o encaixe da matemática inline da prosa e das células de tabela, antes rodados no Core com `docstruct`. `manifest/toolbox_inline_math.py` projeta a requisição fechada (o PDF por referência do envelope de execução, `pages`, `policy`, `elements` com posições TOPLEFT e impressões digitais calculadas pelo Core, `overlay_candidates`) e verifica a resposta (versões do binding, `span_source_digest`, impressões digitais por item, totais); `pipeline/enrichment/inline_math.py` mantém a descoberta de alvos, a política, as marcas obsoletas e a adoção atômica, e uma resposta `spans_unavailable` ou a ausência da capacidade no catálogo/vinculo é a degradação documentada, enquanto uma indisponibilidade, um timeout ou um artefato de origem ausente propagam para a política de falha do executor (erros de contrato, de autoridade e de cancelamento falham o método). Um documento acima dos limites da requisição (200 páginas, 2000 elementos, 2000 overlays) é enviado em várias requisições, cada uma com os overlays das suas próprias páginas. `inline-math-marker` e `table-enrichment` a declaram como chamada opcional |
| `pdf.split` | `acessilia_sdk/toolbox/clients/pdf.py` | `TOOLBOX_PDF_PROVIDER=pymupdf-pdf` | `pymupdf-pdf` | sem chamador no core; o motor PDDL lê as páginas por `pdf.render` |
| `pdf.render` | `acessilia_sdk/toolbox/clients/pdf.py` | `TOOLBOX_PDF_PROVIDER=pymupdf-pdf` | `pymupdf-pdf` | versão 2 (clip, `max_side`, PNG/JPEG, PNG por referência): métodos PDDL `vision-page-inspection`, `pymupdf-region` (recorte de região) e `vlm-pairwise-judge` (página com tamanho limitado), e o enriquecimento de imagens anterior ao plano; sem renderização local no orquestrador |
| `media.inspect` | `acessilia_sdk/toolbox/clients/media_inspect.py` | `TOOLBOX_MEDIA_INSPECT_PROVIDER=pure-media-inspect` | `pure-media-inspect` | `libs/core/src/acessilia_core/toolbox/media_inspect.py` (só na Toolbox; sem fallback local, ADR-0003), pulado quando `TOOLBOX_MEDIA_INSPECT_ENABLED=false` |
| `document.export.pdf_ua` | `acessilia_sdk/toolbox/clients/pdf_ua.py` | `TOOLBOX_PDF_UA_PROVIDER=pandoc-pdf-ua` | `pandoc-pdf-ua` (sidecar `pdf-ua-render`) | `libs/core/src/acessilia_core/export/canonical_export.py`: recebe o documento canônico na `@2` (só na Toolbox, PDF baixado e verificado de `/v1/artifacts`; sem fallback local, ADR-0003), pulado quando `TOOLBOX_PDF_UA_ENABLED=false` |
| `pdf.validate.pdf_ua` | `acessilia_sdk/toolbox/clients/pdf_validate.py` | `TOOLBOX_PDF_VALIDATE_PROVIDER=verapdf` | `verapdf` (sidecar `verapdf-validate`) | `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py`: o worker audita o PDF/UA exportado (PDF/UA-1), resume no e-mail de resultado e empacota o relatório; uma falha não derruba o job; pulado quando `TOOLBOX_PDF_VALIDATE_ENABLED=false`. Todo deploy precisa rodar o `verapdf-validate`: sem ele, a página do job, todo e-mail de resultado e o Telegram dizem que o PDF/UA foi entregue sem a auditoria |
| `document.export.docx` | `acessilia_sdk/toolbox/clients/docx.py` | `TOOLBOX_DOCX_PROVIDER=pandoc-docx` | `pandoc-docx` (rota `/render/docx` do sidecar `pdf-ua-render`) | `libs/core/src/acessilia_core/export/canonical_export.py`: recebe o documento canônico na `@2` (só na Toolbox, DOCX baixado e verificado de `/v1/artifacts`; sem fallback local, ADR-0003), pulado quando `TOOLBOX_DOCX_ENABLED=false` |
| `document.canonical.prepare` | `acessilia_sdk/toolbox/clients/canonical_prepare.py` | `TOOLBOX_CANONICAL_PREPARE_PROVIDER=docstruct-canonical` | `docstruct-canonical` | `libs/core/src/acessilia_core/pipeline/assembly.py`: as páginas e o documento canônico, em todo job. Só na Toolbox; sem fallback local (ADR-0003). Uma falha dela falha o job, por isso o `/ready` exige o provider. O Core aceita só as versões em `SUPPORTED_ASSEMBLY_VERSIONS` (provider 1.0.0, composição `canonical-prepare/1.0.0` com Docstruct 0.6.4, 0.6.5 ou 0.6.6, e `canonical-prepare/1.1.0` com 0.6.6, 0.6.7 ou 0.6.8) |
| `document.export.canonical` | `acessilia_sdk/toolbox/clients/canonical_export.py` | `TOOLBOX_CANONICAL_EXPORT_PROVIDER=docstruct-export` | `docstruct-export` | `libs/core/src/acessilia_core/export/canonical_export.py`: TXT e HTML, sempre exportados. Só na Toolbox, com o arquivo baixado e verificado de `/v1/artifacts`; sem fallback local (ADR-0003). A falha dela falha o job, exceto um HTML grande demais para a requisição, que fica de fora com um aviso, por isso o `/ready` exige o provider. O Core aceita só as versões em `SUPPORTED_EXPORT_VERSIONS` (provider 1.0.0, composição `canonical-export/1.1.0`, Docstruct 0.6.4, 0.6.5, 0.6.6, 0.6.7 ou 0.6.8) |
| `artifact.store` / `artifact.retrieve` | `acessilia_sdk/toolbox/clients/artifact.py` (REST `/v1/artifacts`) | — | `minio`, `filesystem` | upload antes da extração |
| `dataset.*` (8 capacidades) | `acessilia_sdk/toolbox/clients/dataset.py` (REST `/v1/datasets`) | — | `dataset-github`, `dataset-huggingface` | `scripts/bench/toolbox.py` (harness de benchmark, Dr.DocBench) |
| `document.ocr.page` | `acessilia_sdk/toolbox/clients/page_ocr.py` | `TOOLBOX_PAGE_OCR_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | publicada; nenhum método PDDL a chama ainda |
| `document.adjudicate.page` | `acessilia_sdk/toolbox/clients/adjudicate.py` | `TOOLBOX_ADJUDICATE_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | `vlm-pairwise-judge` em `adjudicate-page`; limiares a revalidar no modelo 8B |
| `document.adjudicate.region` | `acessilia_sdk/toolbox/clients/adjudicate.py` | `TOOLBOX_ADJUDICATE_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | publicada; nenhum método PDDL a chama ainda (o `rescue-omitted` restaura os blocos do provider primário de forma determinística, #236) |
| `table.recognize` | `acessilia_sdk/toolbox/clients/table.py` | `TOOLBOX_TABLE_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | publicada; nenhum método PDDL a chama (o `table-specialist`, sem handler, foi retirado, #1138) |
| `image.page.orient` | `acessilia_sdk/toolbox/clients/orientation.py` | `TOOLBOX_ORIENTATION_PROVIDER=rapidocr-orient` | `rapidocr-orient` | contrato válido; falta gatilho PDDL e validação do efeito em produção |
| `document.text.normalize` | `acessilia_sdk/toolbox/clients/text_normalization.py` | `TOOLBOX_TEXT_NORMALIZE_PROVIDER=docstruct-text` | `docstruct-text` | `norm-fix`: contrato 1, lotes delimitados e aceite atômico por obrigação; sem fallback local (#929) |
| `document.text.repair_unicode` | `acessilia_sdk/toolbox/clients/unicode_repair.py` | `TOOLBOX_UNICODE_REPAIR_PROVIDER=docstruct-text` | `docstruct-text` | `unicode-repair`: contrato 1, uma chamada em lote delimitado por obrigação (`mode="repair"`, busca de hospedeiro da sobreposição de negação sobre o manifesto inteiro), mais uma chamada `mode="detect"` que o builder/rescue fazem para alimentar o detector com o `document_evidence` em nível de lote; sem fallback local em docstruct (#1118). Dicionário de requisição/resposta bruto (sem modelo tipado gerado: elementos/sobreposições/resultados aninhados, como `document.fusion.candidate`) |
| `document.structure.arrange` | `acessilia_sdk/toolbox/clients/structure_arrange.py` | `TOOLBOX_STRUCTURE_ARRANGE_PROVIDER=docstruct-arrange` | `docstruct-arrange` | contrato 1, uma chamada registrada no journal entre a extração e as obrigações (`manifest/toolbox_structure_arrange.py`): roteamento de páginas, identidades utilizáveis, números de equação, ordem de leitura, slides e as lacunas de título do documento final. O Core confere os digests, as referências e os fatos antes de adotar a resposta, e não tem fallback local: uma falha encerra o job com o nome desta capacidade (#804, [fatos do bootstrap](architecture/bootstrap-facts-f1a.md)). Requisição/resposta em dicionário bruto |
| `document.structure.repair` | `acessilia_sdk/toolbox/clients/structure_repair.py` | `TOOLBOX_STRUCTURE_REPAIR_PROVIDER=docstruct-structure` | `docstruct-structure` | contrato 1, uma capacidade pela `D-F2-1` Opção A cobrindo seis operações puras (`repair_headings`, `extract_line_numbers`, `chunk_verse`, `join_tail`, `xycut_order`, `detect_heading_gaps`). A detecção (`dry_run=True`) alimenta os quatro detectores de layout do manifesto por `manifest/toolbox_layout_detection.py`; os handlers de método `deterministic-heading-repair`, `line-number-extractor`, `verse-chunker`, `tailjoin`/`tailjoin-positioned` e `xycut-order` aplicam a resposta com `dry_run=False` e mantêm toda mutação do manifesto, identidade, proveniência e mensagem. Os métodos são declarados no gate de disponibilidade, então uma Toolbox sem a capacidade os exclui do plano; sem fallback local em docstruct (#1119). `detect_heading_gaps` alimenta as necessidades de lacuna de título do manifesto por `manifest/heading_gaps.py` quando um elemento é restaurado depois da construção do manifesto (o próprio manifesto usa os fatos da `document.structure.arrange@1`, #804) (`D-F2-1` Opção A), então não resta cálculo local de lacuna de título. Requisição/resposta em dicionário bruto (sem modelo tipado gerado: união discriminada por operação) |
| `document.fusion.candidate` | `acessilia_sdk/toolbox/clients/fusion_candidate.py` | `TOOLBOX_FUSION_CANDIDATE_PROVIDER=docstruct-fusion` | `docstruct-fusion` | O único produtor da fusão entre dois provedores (`FUSION_MODE=dual`, #804): o `ToolboxManifestExtractor` pede o candidato, verifica e registra como evidência, sem nunca adotá-lo (MG-02); o `dual-provider-fusion` (`pipeline/handlers/fusion.py`) adota depois o candidato registrado, ou pede um quando nenhum foi registrado. Não há reserva local: capacidade ausente, falha, cancelamento ou resposta fora do contrato é erro tipado (MG-07). `FUSION_CANDIDATE_TOOLBOX_ENABLED` não tem mais efeito |
| `document.fusion.compare` | `acessilia_sdk/toolbox/clients/fusion_compare.py` | `TOOLBOX_FUSION_COMPARE_PROVIDER=docstruct-fusion` | `docstruct-fusion` | contrato 1, uma capacidade pela `D-F2-3` cobrindo quatro operações puras (`skeleton_order`, `table_select`, `rescue_omitted`, `judge_prefilter`). `pipeline/toolbox_fusion_compare.py` monta uma requisição por lote de páginas inteiras (12 MiB, 2.000 páginas, 2.000 elementos por lado), verifica o envelope, o digest/versões do binding e cada id, índice, permutação e âncora, e entrega a resposta tipada aos handlers de método `skeleton-order`, `table-smart-fusion`, `rescue-omitted` e `vlm-pairwise-judge`, que mantêm toda mutação do manifesto, id gerado, splice, renumeração, necessidade derivada e mensagem (a capacidade nunca adota). Os quatro métodos são declarados no gate de disponibilidade, então uma Toolbox sem a capacidade os exclui do plano e a obrigação escala para revisão ou é replanejada; nenhuma comparação local em docstruct a substitui, e uma chamada recusada nunca vira recomendação vazia nem confirmação. Cada chamada é correlacionada no journal operacional (`history.db`) e seu estado aplicado é uma linha durável por decisão atômica em `attempt_capability_records`, escrita pelo helper compartilhado depois que o método termina e removida junto com o registro do job (#1130). Um timeout de espera ou uma recuperação pendente deixa a linha do journal não resolvida e não grava decisão durável; um retry dividido pelo transporte (413) mantém um registro para a unidade inteira. Requisição/resposta em dicionário bruto (sem modelo tipado gerado: união discriminada por operação) |
| `document.visual.context` | `acessilia_sdk/toolbox/clients/visual_context.py` | `TOOLBOX_VISUAL_CONTEXT_PROVIDER=docstruct-visual` | `docstruct-visual` | contrato 1, três operações puras: `check_formula_reading` (o número da equação de uma fórmula lida pelo modelo de visão, separado, e a concordância dela com a camada de texto; `pipeline/enrichment/formula_check.py`, #1305), `analyze_ownership` (o papel semântico de cada elemento não-imagem e o texto bruto ao redor e dentro de cada imagem) e `deduplicate_description` (frases que só re-transcrevem o texto adjacente removidas, `collapse_repetition=false`; só uma resposta de visão aproveitada envia `true`, por `agents/salvage.py`, #1305). `manifest/visual_context_wire.py` projeta a requisição fechada (elementos com seus flags e caixa de proveniência, todas as páginas) e verifica a resposta; `manifest/toolbox_visual_context.py` a envia em lotes por fronteira de página dentro dos limites publicados (2.000 páginas, 20.000 elementos, 8 MiB) e registra cada decisão. `pipeline/enrichment/pictures.py` adota atomicamente: os metadados de posse, o contexto limpo de uma imagem de slide ou injetada e toda política de falha ficam no Core; o método `picture-description` declara a capacidade como requisito, então uma Toolbox sem ela exclui o método e a obrigação escala para revisão. Cada chamada é correlacionada no journal operacional e seu estado aplicado é uma linha durável em `attempt_capability_records`; uma falha transitória deixa um marcador sem conteúdo que mantém a execução fora do cache (#1135) |
| `document.table.normalize` | `acessilia_sdk/toolbox/clients/table_normalize.py` | `TOOLBOX_TABLE_NORMALIZE_PROVIDER=docstruct-tables` | `docstruct-tables` | contrato 1, quatro operações puras (`assess_garble`, `backfill_from_text`, `normalize_structured`, `compare_reread`), todas consumidas pelo Core desde o C-10. `manifest/table_normalize_wire.py` projeta as tabelas no schema fechado publicado e `manifest/toolbox_table_normalize.py` registra cada resposta: `assess_garble` decide quais tabelas estruturadas são lidas de novo (uma vez por execução do método), `backfill_from_text` preenche uma tabela a partir do próprio texto antes de qualquer crop, `normalize_structured` normaliza tanto uma leitura do modelo (`structured_rows`) quanto o AST do `pandoc-table` (`verify_linearizable=true`, lendo `linearizable` **e** `error_reason`, de modo que uma tabela acima dos limites publicados é recusada como limite e nunca como "não linearizável"), e `compare_reread` mede uma nova leitura contra a tabela mal lida, enquanto o Core mantém os limiares e a precedência. `table-enrichment` e `pandoc-table` declaram a capacidade como requisito (#1135) |
| `audio.synthesize` | `acessilia_sdk/toolbox/clients/audio.py` | `TOOLBOX_AUDIO_PROVIDER=piper-tts` | `piper-tts`, `edge-tts` | `libs/core/src/acessilia_core/export/exporters/audio_exporter.py` (só na Toolbox, MP3 baixado e verificado de `/v1/artifacts`; sem fallback local, ADR-0003/#643) |
| `accessibility.mark` | **ausente** | — | `pure-accessibility` | pendente: cliente e obrigação/método/handler acionados por evidência |
| `chem.convert` | **ausente** | — | `pure-chem` | pendente: cliente e obrigação/método/handler acionados por evidência |
| `chem.recognize` | **ausente** | — | `docling-chem` | pendente: cliente e obrigação/método/handler acionados por evidência |
| `code.normalize` | **ausente** | — | `pure-code` | não planejado: o construtor do payload normaliza todo bloco de código, e o `pandoc-code` aposentado era redundante (#993); o `code.normalize@1` usa outro algoritmo |
| `text.postprocess` | **ausente** | — | `pure-text` | pendente: cliente e obrigação/método/handler acionados por evidência |
| `music.omr` | **ausente** | — | `homr`, `audiveris` | pendente: cliente e obrigação/método/handler acionados por evidência |
| `document.text.guard_repetition` | **ausente** | — | `docstruct-repetition` | pendente: rastreado separadamente (#992), fora do escopo de #1117/C-01 |
| `cache.get` / `cache.put` | — (interno) | — | `valkey` | cache interno da Toolbox; não é capacidade pública |

## Deriva confirmada (no momento da revisão)

Medida contra a Toolbox de homologação em execução com
`python scripts/check_capability_contract.py --snapshot tests/fixtures/toolbox-contract.json`:

1. A REST genérica publicada expõe
   `POST /v1/capabilities/{capability_id}:execute`; os schemas específicos ficam
   disponíveis em `GET /v1/capabilities/{capability_id}`. OpenAPI ao vivo:
   `https://www.acessilia3.inf.ufg.br/toolbox/v1/openapi.json` (UI:
   `/toolbox/v1/docs`). Ela não define rotas específicas por capacidade.
2. Resolvido pelo acessilia-toolbox#50: `document.ocr.page`,
   `document.adjudicate.page` e `document.adjudicate.region` são publicadas pelo
   provider `qwen3-vl-8b`, e os defaults do SDK apontam para ele (antes citavam
   `qwen3-vl-page` e `qwen3-vl-judge`, do perfil de 32B dos experimentos).
3. O `KNOWN_DRIFT` está vazio contra o catálogo do develop da Toolbox; a
   homologação ainda roda uma imagem anterior ao #50 até ser reimplantada.
4. Sete capacidades não têm nenhum cliente no core (ver a matriz).

A deriva de contrato de orientação foi resolvida: o cliente postava em
`document.orientation.detect` com provider `rapidocr-orientation`, nenhum dos dois
conhecido pela Toolbox, enquanto a Toolbox expõe `image.page.orient` implementada
por `rapidocr-orient`. O cliente e o default agora batem com o catálogo. O cliente
continua sem gatilho PDDL de produção; isso é uma lacuna de modelagem/integração,
não motivo para aposentar uma capacidade Dr.DocBench.

A deriva conhecida está fixada em `tests/test_toolbox_contract_drift.py`; qualquer
deriva *nova* quebra a suíte, e corrigir um achado exige removê-lo da lista fixada.

## Acionabilidade do PDDL (medida contra a Toolbox real)

### Estado antes da correção

Rodar o pipeline PDDL localmente contra a Toolbox de homologação com
`PDDL_EXECUTE_DRY_RUN=false` falhava na primeira obrigação:

```
obligations: 7  kinds: {preserve-code-semantics: 6, describe-image: 1}
plan steps: 9
  1 execute-obligation describe-image vision-description cost=20
REAL execution status: failed   failed_step: 1   replan_required: False
  step 1 vision-description status=failed msg='RuntimeError: No handler registered for vision-description'
```

`PddlAccessibilityOrchestrator._build_executor` registrava 3 handlers reais
(`mathml`, `latex-verbalizer`, `dual-provider-fusion`) mais um fallback no-op para
8 nomes, ou seja, 11 dos 24 métodos de `DEFAULT_METHOD_COSTS` estavam registrados e
20 não estavam. O conjunto admissível é um pouco menor que a tabela de custos: as
tabelas de obrigação (`OBLIGATION_BY_TYPE` e `V23_OBLIGATION_BY_KIND`) admitem 23
métodos, dos quais 19 não tinham handler. Todo passo de plano cujo método fosse um
desses levantava exceção em tempo de execução, sem retentativa nem degradação.

Pior: o fallback no-op retornava `success=True, validated=True` com a mensagem
*"Handler padrão (sem operação real)"*. Oito nomes de método, portanto, marcavam
obrigações como **satisfeitas** sem fazer absolutamente nada — uma mentira silenciosa
que fazia a suíte passar na `develop`.

`replan_required` permanecia `False` por um motivo diferente de "alternativas
esgotadas": o `Executor` levanta `EXE_NO_HANDLER_REGISTERED` quando `handler is None`,
e esse raise fica *fora* do `try/except` que calcula `alternatives` e liga a flag. A
flag nunca era avaliada para um método não registrado.

Além disso, `execute()` só invocava o executor dentro de `if self.execute_dry_run:`,
então `PDDL_EXECUTE_DRY_RUN=false` produzia **execução nenhuma** e
`execution_report=None`. O default de dry-run era o que mantinha o pipeline parecendo
saudável; desligá-lo pulava a execução em vez de expor a lacuna.

### Estado depois da correção

> Retrato histórico dessa correção. Os métodos locais atuais estão em
> `LOCAL_METHODS`, em `planning/toolbox_gate.py`; o `latex-normalizer` foi
> aposentado no core 0.3.37 (#804), o `rep-guard` no core 0.3.39 (#986) e o
> `pandoc-code` no core 0.3.42 (#993).

- **Todo método admissível está contabilizado.** Cada um resolve para um handler
  registrado ou é reportado ao planejador como indisponível;
  `libs/core/tests/test_pddl_actionability.py` falha para qualquer método que não seja nenhum
  dos dois.
- **19 handlers registrados** (antes: 3 reais + 8 no-op): os 3 com modelo,
  `single-provider` como fallback executável e 14 handlers determinísticos
  cobrindo `vision-description`, `pandoc-table`,
  `pandoc-code`, `pymupdf-region`, `latex-normalizer`, `norm-fix`,
  `unicode-repair`, `rep-guard`,
  `line-number-extractor`, `verse-chunker`, `tailjoin`, `tailjoin-positioned`,
  `xycut-order` e `deterministic-heading-repair`; `human-review` é o handler
  explícito de escalonamento terminal.
  `single-provider` é selecionado pelo replanejamento após a rejeição de uma
  fusão dual; o teste de regressão verifica a execução e o artefato produzido.
- **O no-op silencioso foi eliminado.** Um handler que declara sucesso precisa
  marcar `validated=True` sobre trabalho real.
- **`human-review` tem semântica própria.** É o escalonamento terminal que toda
  obrigação lista por último. Ele reporta `success=False` com mensagem explícita de
  escalonamento, em vez de marcar como satisfeita uma obrigação que nenhum método
  automático cumpriu.
- **O planejador sabe o que está indisponível.** `_unavailable_methods(manifest)`
  restringe o conjunto aos métodos que o manifesto realmente declara (o compilador
  rejeita nomes desconhecidos), então `_validate_methods` falha cedo, em tempo de
  plano, em vez de deixar um passo inexequível chegar ao executor.
- **`PDDL_EXECUTE_DRY_RUN` agora escolhe o modo, não se a execução acontece.**
- **`replan-required` deixou de ser terminal.** `execute()` replaneja até
  `PDDL_MAX_REPLANS` vezes (padrão 2), reutilizando o estado `(tried ?o ?m)` que o
  executor registrou, de modo que um método que falhou passa para o próximo
  admissível. Esses são os replanejamentos depois de um passo falho. Os
  replanejamentos depois de uma execução que mudou as obrigações sem falhar
  (#832) têm um limite próprio, `PDDL_MAX_DISCOVERY_REPLANS` (padrão 3).

### P2: obrigações v2.3 baseadas em evidências

O builder do manifesto agora deriva obrigações v2.3 de evidências determinísticas:
mudanças reais de normalização de texto/fórmula, reordenação de leitura, junções
elegíveis de cauda, fragmentação de verso e extração de números marginais. As
obrigações de fusão entre providers só são emitidas quando a extração carrega
evidências de fusão por página; divergência de texto, blocos descartados, decisões
de fonte de tabela e cortes de repetição não são inferidos a partir de um manifesto
de provider único. As obrigações já fornecidas pela Toolbox são preservadas, e as
novas são deduplicadas por tipo e alvo.

O pipeline de fusão agora exporta contadores de decisão por página e a contagem de
cortes por repetição, sem copiar o texto dos providers para o manifesto. Essas
evidências permitem distinguir um problema observado de uma capacidade que apenas
existe no catálogo PDDL. Sete métodos ainda não têm handler executável e continuam
fora dos planos até os dados candidatos ou contratos REST necessários estarem
disponíveis. Isso é uma pendência de integração, não uma decisão de descartar as
capacidades Dr.DocBench. A especificação REST própria para OCR de página e
adjudicação está pendente do responsável pelos serviços.

### Evidência ao vivo

Contra a Toolbox de homologação, `001.pdf`, `PDDL_EXECUTE_DRY_RUN=false`:

```
plan steps: 9
status: completed
  [0] start-job                          -> succeeded
  [1] execute-obligation vision-description -> succeeded
      "Descrição validada para 1 imagem(ns)"
```

Antes da correção a mesma entrada produzia `failed` com
`RuntimeError: No handler registered for vision-description`.

### Gate de disponibilidade do planejador

Métodos indisponíveis continuam na lista admissível do manifesto para manter a
rastreabilidade, mas o compilador não emite `(available <método>)` para eles. A
ação PDDL `execute-obligation` exige `(available ?m)`, então o Fast Downward não
pode selecioná-los. O planejador interno aplica a mesma projeção diretamente, e
o runtime valida planos externos contra ela antes da execução.
`tests/test_pddl_planning.py::test_fast_downward_respects_unavailable_methods`
regrede tanto os fatos de disponibilidade compilados quanto a rejeição de um
plano externo inválido.

## Vereditos

Os vereditos por capacidade (integrar / manter opt-in / aposentar) e sua
justificativa são rastreados em `docs/toolbox_capability_verdicts.md`.
