# C-10 fase 2 (Core): especificação de implementação (#1135)

**Status: decisões D1–D8, incluindo D5.1, ratificadas pelo mantenedor em 2026-12-10; posse do helper (D9) e regra de retentativa (D10) registradas na mesma data (§16).** O restante é especificação técnica do Architect, não submetida item a item ao mantenedor. Papel: Architect, trabalho de design somente leitura. Nada foi implementado, publicado no GitHub ou alterado em ADR, AEP ou Project. Data: 2026-12-10.

## 0. Resumo

- A fase migra **8 call sites de computação docstruct em 4 arquivos** (`pictures.py`, `enrichment/tables.py`, `output_schemas.py`, `content.py`) para 6 operações de `document.visual.context@1` e `document.table.normalize@1`.
- **Pode começar antes do C-09?** Sim, com um único responsável declarado por `pipeline/handlers/tables.py` (§10). **Não pode ser mergeada antes do merge da PR Toolbox #292.**
- **Depende do helper de observabilidade que o C-05 entrega:** o C-10 o consome, não cria outro e fica bloqueado nele se o C-05 não tiver sido mergeado (D9).
- Os **8 itens (D1–D8) foram decididos em 2026-12-10** (§16), com a posse do helper (D9) e a regra de retentativa (D10, §8.2.1). *2026-12-10:* o registro durável de D1 vai para a tabela `attempt_capability_records` em `history.db`, filha de `job_attempts`, autorizada pelo mantenedor (§9; ruling `core-observability-durable-location-ruling.md`); o checkpoint não serve.

## 1. Base de evidência

### 1.1 Lido diretamente nesta análise
- Core `develop` `9d91f3b0` (sem commits novos na consulta). Caminhos abaixo são relativos a `libs/core/src/acessilia_core/`, salvo indicação.
- Toolbox PR #292: **aberta, não mergeada**, HEAD `755a9979`, merge-base `8c452c27`, `develop` `6cdaeef`. Li schemas, `operations/{visual_context,table_normalize,docstruct_envelope}.py`, o provider e o delta `012edaed..755a9979` (manifest, docs e script de medição; sem código de operação).
- Issues #1135, #1132 (abertas) e #1082 (**fechada**).
- Contrato `core-1135-c10-oracle-and-toolbox-contract.md`, aditivo C-06/C-10/C-11 §§3–6, design F2/F3 §2.8, spec C-05 fase 2 §13.

### 1.2 Registros anteriores, não reverificados
- Parecer do Reviewer ("sem bloqueadores técnicos") refere-se a `012edaed`, não a `755a9979`. Não encontrei parecer Architect da #292.
- A ratificação, em 2026-12-10, da leitura do limite de 30 s (A7) e da grade `linhas × colunas` consta dos docs da própria PR (commit `755a9979`). Não a confirmei por outra fonte.

### 1.3 Não verificado
- Não executei testes. A paridade capability × cálculo local é inferida da leitura (Core usa docstruct 0.6.2, Toolbox fixa 0.6.0; os módulos `visual_text`, `tables`, `placeholders` e `geometry` são idênticos entre as duas versões).

## 2. Escopo

### 2.1 Dentro
1. Bindings SDK, clientes, settings e identidade de execução para as duas capabilities.
2. Dois seams no Core: `manifest/toolbox_visual_context.py` e `manifest/toolbox_table_normalize.py` (precedente: `manifest/toolbox_structure_repair.py`).
3. Os 8 call sites da §5 e a remoção de `DataOutput.table_ast()`.
4. Requisitos no gate, allowlist, inventário de imports (`docs/architecture/docstruct-import-inventory.md` e `.pt-br.md`), testes.

### 2.2 Fora

| Item | Motivo |
|---|---|
| Prompts, schemas, budgets e chamadas VLM (`VisionAgent`, `DataAgent`) | D-F3-4 opção A |
| `agents/vision_agent.py:60,852` (`collapse` do salvage) | OQ-4: fica local |
| `pipeline/enrichment/pictures.py:402,406` (`is_mostly_visual`, `is_placeholder_visual`) | OQ-5: descoberta de alvos |
| `pipeline/handlers/content.py:28,64` (`has_meaningful_text`) | OQ-5 |
| `pictures.py:84,92` (`is_document_artifact`, `is_scene_artifact`) | Derivam os `media_facts` enviados à capability (D6) |
| `pipeline/payload.py` (dedup de página, logo, resíduo, ownership recalculado) | Não é call site do #1135 (D6) |
| `pipeline/elements.py` (`_element_bbox`, `_table_element_has_structured_content`, `normalize_strict_table_ast`) | Não é call site do #1135 (D6) |
| `docstruct.fusion.similarity` e `noise` | **C-10 não os toca.** Importadores: `slides.py`, `rescue.py`, `secondary.py`, `payload.py` |
| `_TABLE_REREAD_MIN_SHARED = 0.5`, `_TABLE_REREAD_ATTEMPTS = 3` | Política do Core |
| C-09 (`_mark_table_inline_math`), C-11, #982 | Entregas próprias |

## 3. Pré-condições

1. PR #292 mergeada e as duas capabilities presentes no catálogo de implantação. Os fixtures de contrato do Core dependem disso.
2. Se o HEAD mergeado mudar schema ou operação em relação a `755a9979`, revalidar §5 e §15.
3. #1082 (cancelamento), declarado pré-requisito no #1132, está fechado.
4. Somente para a PR de tabelas (D8): a medição da §5.3.1 concluída e aceita. Sem ela a PR de tabelas não avança; se a medição terminar em `BYTES_NAO_GOVERNAM` sem dimensão governante definida, a PR de tabelas continua bloqueada, porque questão não resolvida não é aprovação. Se o pior caso de trabalho total do lote não satisfizer a regra de aceitação (§5.3.1), a PR de tabelas continua bloqueada até existir o teto de lote na capability, em nova versão (D12).

## 4. Plumbing

| Local | Mudança |
|---|---|
| `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py` | `PROVIDER_DEFAULTS`: `toolbox_visual_context_provider = docstruct-visual`, `toolbox_table_normalize_provider = docstruct-tables`; regenerar `_BINDINGS` com `scripts/generate_sdk_bindings.py` |
| `libs/sdk/src/acessilia_sdk/toolbox/clients/{visual_context,table_normalize}.py` | Novos; `_execute(CAPABILITY, upload=(nome, bytes, "application/json"), no_cache=...)`, como `structure_repair.py`. O resultado chega em `document` |
| `backend/config/settings.py` | As duas chaves de provider |
| `run_identity.py` (`PROCESSING_PROVIDERS`) | Incluir os dois providers (identidade de cache) |
| `tests/fixtures/toolbox-contract.json`, `libs/core/tests/fixtures/toolbox-contract.json`, `tests/fixtures/toolbox-snapshot.json` | Atualizar a partir do catálogo publicado |
| `planning/toolbox_gate.py` | §5.9 |

### 4.1 Regras comuns aos dois seams
- Requisição: `contract`, `operation` e campos do schema; `contract` é `visual-context@1` ou `table-normalize@1`.
- Validar `document.binding` (`request_fingerprint`, `input_digest`, `versions{composition,provider,docstruct}`): `input_digest == "sha256:" + sha256(canonical_json(request sem contract e operation))`; `composition` esperada (`visual-context/1.0.0`, `table-normalize/1.0.0`). Divergência ⇒ `ToolboxProviderOutputInvalid`.
- Em lotes, `versions` deve ser igual em todos; divergência ⇒ `ToolboxProviderOutputInvalid`.
- Validar que os ids devolvidos são exatamente os enviados (sem faltas, sobras ou duplicatas).
- Ordem: lotes e itens seguem a ordem de `manifest.elements`; o fold nunca depende de ordem de conclusão.
- Sem fallback para cálculo local em nenhum erro.
- `no_cache = not toolbox.use_remote_cache`.

## 5. Call sites

| # | Local atual | Hoje | Passa a chamar |
|---|---|---|---|
| S1 | `pipeline/enrichment/pictures.py:552-554` | `analyze_visual_text_ownership(elements, page_boxes, standalone_image)` | `analyze_ownership` → `ownership[]` |
| S2 | `pictures.py:575` | `collect_picture_context` por imagem | mesma resposta de S1 → `picture_contexts[]` |
| S3 | `pictures.py:495` | `deduplicate_picture_description(description, surrounding)` | `deduplicate_description` |
| S4 | `pipeline/enrichment/tables.py:232-235` | `table_garble_reason(raw_rows(ast))` | `assess_garble` |
| S5 | `enrichment/tables.py:476-495` | garble, largura e razões de palavras da releitura | `compare_reread` |
| S6 | `enrichment/tables.py:509,512` | `rows_from_visual_table_text` + `table_ast_from_rows` | `backfill_from_text` |
| S7 | `enrichment/tables.py:384,403` (definição: `agents/output_schemas.py:11,273`) | `DataOutput.table_ast()` + `table_ast_column_count` | `normalize_structured` (`structured_rows`) |
| S8 | `pipeline/handlers/content.py:30,114` | `linearize_table_for_text` só para validar | `normalize_structured` (`table_ast`, `verify_linearizable=true`) |

Consumidores indiretos: `handlers/tables.py:132` (`_tables_to_read`) e `planning/toolbox_gate.py:301-307` (`tables_for_enrichment`).

### 5.1 S1/S2: ownership e contexto

**Chamadores atuais:** `_prepare_pictures` (`pictures.py:366-374`, chamado em `pipeline/orchestrator.py:683`, antes do gate e do planejamento) e `_enrich_picture_descriptions` (`:317` antes e `:359` depois das descrições). As duas funções passam a ser assíncronas no trecho de anotação; o cliente síncrono não pode bloquear o loop.

**Requisição:**
- `media_facts` = `{document_artifact, scene_artifact, artifact_nature}` de `MediaFacts`.
- `pages` = todas as páginas do manifesto (`page_number`, `width`, `height`).
- `elements` = todos os elementos, na ordem do manifesto: `id`, `type`, `raw_label`, `text`, `page_number`, `bbox`, `metadata_flags`.
- `bbox` = primeira proveniência com bbox (regra de `_element_bbox`, `pipeline/elements.py:63`), com o `page_number` **da proveniência**; `null` se não houver.
- `metadata_flags`: derivar de `metadata` exatamente nos campos `injected_picture`, `has_slide_role` (presença de `slide_role`), `enumerated`, `furniture` (`content_layer == "furniture"`), `artifact_nature`, `inspection_artifact_nature` (`media_inspection.artifact_nature`). O mapeamento inverso está em `operations/visual_context.py:285` (`_docstruct_element`); o teste de paridade o fixa.
- Chamar mesmo sem imagens: legendas recebem `role="caption"` gravado.

**Preservação:**
- O carimbo `metadata.setdefault("artifact_nature", nature)` em imagens (`pictures.py:541-545`) **permanece no Core**, antes da chamada. A capability só o aplica em memória.
- `visual_text_ownership` = `{role, confidence, reason}` mais `owner_id` somente se `owner_picture_id` não for nulo; gravar só se `role != "document_text"`, senão remover a chave (`:558-563`).
- Contexto: `_set_or_clear` de `scene_text`; `surrounding_text` é limpo para `slide_visual` e `injected_picture` (`:576-584`). Essa regra continua no Core.
- A decisão de aplicar é atômica: só mutar o manifesto depois de todos os lotes validados.

**Lotes:** limites publicados de 2.000 páginas, 20.000 elementos e 8 MiB por requisição. Dividir **somente em fronteira de página** (`page_number` nulo pertence à página 1). Ownership e contexto são calculados por página no docstruct, portanto a divisão não muda o resultado. Uma página isolada acima do limite ⇒ degradação explícita (§8).

### 5.2 S3: deduplicação no fold

- `_fold_picture_description` (`pictures.py:456`) continua **síncrona e sem await**; o comentário em `:337-341` depende disso para os folds não se intercalarem.
- A chamada é feita em `_PictureEnrichment._describe`, entre `describe_region` (`:255`) e o fold (`:279`). O fold recebe o texto já resolvido como parâmetro.
- Chamar somente se `kind != "formula"` **e** `surrounding_text` não vazio (igual a `:493-497`).
- Requisição: `description` = `vision_output.description`; `scene_text` e `surrounding_text` = metadados do elemento; `mentioned_elements` = os do modelo; `described=true`; `classified_as_logo` = `vision_output.institutional_logo`; **`collapse_repetition=false`**.
- Usar só `result.text`. `is_confirmed_logo`, `scene_text_residue` e `deduplicated` não ganham consumidor em C-10.
- Paridade de espaços: o docstruct já faz `strip` da descrição e `VisionOutput` usa `str_strip_whitespace`, portanto o `strip` da capability não muda o texto.
- Limite novo: `description` ≤ 100.000 caracteres (o Core não impõe teto). Acima disso, degradação (§8), sem truncar.

### 5.3 S4: avaliação de garble

- Dividir `_tables_to_read` em (a) `assess_tables(...)`, remoto, que devolve `{id: garble_reason}` e os ids não avaliados; (b) função pura que seleciona as tabelas a partir desse mapa e de `targets`.
- Enviar só tabelas com `_table_element_has_structured_content` verdadeiro e só quando `visual_review`. `placeholder_text` = `"Tabela detectada"` (`_TABLE_PLACEHOLDER_TEXT`).
- Avaliar **uma vez por execução do método**: o handler avalia e passa o resultado a `_enrich_table_structures` (hoje `_tables_to_read` roda em `handlers/tables.py:132`, de novo em `enrichment/tables.py:174` e no gate).
- Lotes de até 500 tabelas. Uma tabela com mais de 100.000 células de grade rejeita o lote inteiro (`limit_exceeded`): nesse caso, reenviar o lote **uma tabela por chamada** para isolar a ofensora.
- **Lotes limitados também por tamanho** (revisão da PR 292, `acp-292-review.md` §4, item 6): além das 500 tabelas, o Core impõe um teto em bytes da requisição serializada, não maior que os 8 MiB publicados, com partição determinística. Tabela que sozinha passe do teto do Core vai em chamada própria; acima de 8 MiB não é enviada. Razão: `provider_timeout` é classificado como transitório (§8.2.1), mas o mesmo lote pode estourar os 30 s em toda execução (inferência da revisão); pela RC-1 (§8.2.2) o documento nunca ficaria cacheável, e cada nova execução repetiria também as chamadas pagas. O teto reduz o risco, não o elimina. **O valor não está fixado:** a revisão não dá número e eu não medi; ele sai da medição da §5.3.1.

#### 5.3.1 Tarefa pré-implementação: medir o teto de tamanho do lote

Nenhum valor está fixado. A tarefa precede a PR de tabelas (§3) e entrega o teto em bytes, a conclusão de que o limite publicado de 8 MiB basta, ou o resultado `BYTES_NAO_GOVERNAM`.

**Onde.** Operação `assess_garble` da Toolbox no HEAD mergeado, com o docstruct pinado, em host representativo da implantação. Não vira asserção de tempo na CI. É execução pesada e exige autorização.

**Medir, por chamada:**
- tempo de parede dentro da operação e visto pelo Core através do SDK, com pelo menos 10 repetições por entrada (mediana e máximo);
- bytes da requisição como o SDK a serializa;
- número de tabelas, células de grade, bytes de `text` e bytes de `table_ast`, para identificar qual deles explica o tempo;
- um lote por vez e todos os slots de execução ocupados (4 por padrão, segundo a revisão).

**Entradas.**
1. Reais: tabelas produzidas pelo backend de extração da implantação para `tests/fixtures/tutorials/java-oo-369pgs.pdf`, `tests/fixtures/tutorials/java-oo-tables-pg26.pdf` e `tests/fixtures/presentations/grandezas-e-medidas-42pgs.pdf`, mais o caso `tests/differential/cases/tables/case.json` (Core `9d91f3b0`). Não abri os PDFs e não sei quantas tabelas têm: registrar a distribuição de tamanhos.
2. Sintéticas nos limites, geradas por script versionado: (a) 500 tabelas no tamanho mediano e no p95 das reais; (b) tabelas densas perto de 100.000 células; (c) poucos bytes e grade grande por `rowspan`/`colspan`, até 500 tabelas; (d) `text` delimitado longo, até o limite de 1.000.000 de caracteres por tabela; (e) requisições perto de 8 MiB, com muitas tabelas e com uma só; (f) **trabalho total do lote** (D12): 500 tabelas, cada uma perto do teto por tabela, em variantes de grade (100.000 células) e de linhas (10.000). Dentro dos 8 MiB, a variante de grade só é construível com spans, porque tabelas densas não cabem.

**Aceitação:**
- **Metodologia aceita pelo mantenedor em 2026-12-10** (registro a partir do despacho do coordenador): a amostra mais lenta medida, multiplicada pela maior razão `máximo/mediana` observada sob carga cheia de slots, fica abaixo dos 30 s de orçamento, na mesma forma conservadora já ratificada para a calibração do colapso e com a variabilidade que o host mostrou, não um fator presumido; é critério desta tarefa, não promessa pública.
- No teto escolhido, todas as formas de entrada são medidas, não extrapoladas. Vale também para a tabela que vai sozinha acima do teto, até 8 MiB.
- O relatório informa quantos lotes cada documento real gera e quantas tabelas passam do teto sozinhas.
- Se todas as formas passam com 8 MiB, o teto é o limite publicado, sem valor menor.
- **Pior caso do lote, entrada (f) (D12):** se não satisfaz a regra, um teto de lote na capability passa a ser obrigatório, com nova versão da capability antes de a PR de tabelas avançar. Se satisfaz, o relatório registra que o teto de lote é desnecessário e por quê (os tetos por tabela e o limite de 500 tabelas contêm o lote dentro da regra), com as amostras medidas.
- Se nenhum teto em bytes satisfaz a regra (hipótese plausível em (c), em que poucos bytes geram grade grande), não se escolhe número: a questão volta ao mantenedor.
- **Resultado nomeado `BYTES_NAO_GOVERNAM`:** nesse caso a dimensão relevante passa a ser grade, linhas ou número de elementos, e o relatório declara `dimensão governada pelo teto: bytes | grade | linhas | elementos | não resolvida`, afirmação testável porque toda entrada medida dentro do teto na dimensão declarada tem de satisfazer a regra, e a rejeição dos bytes vem com a entrada medida que a viola.
- Se a dimensão governante for grade, linhas ou elementos (D11), a regra de aceitação é demonstrada dentro da capability, com as mesmas margens e um teste de fronteira na dimensão declarada, nos testes da capability na Toolbox (`tests/unit/test_table_normalize.py`): no teto a entrada é aceita; uma unidade acima é rejeitada com o erro e o motivo documentados.
- A constante que aplica o teto (no Core se a dimensão for bytes, na Toolbox nos demais casos) e a PR de tabelas referenciam o relatório, com host, versões, comandos e amostras.

### 5.4 Projeção do `table_ast` no schema fechado (S4, S5, S8)

O `TableAst` publicado não aceita propriedades extras nem `null` em opcionais. Um serializador único no seam:
- mantém `caption`, `header`, `body`, `footer`, `metadata.warnings` (strings);
- descarta linhas e células que não sejam objeto, como faz `raw_rows_from_table_ast`;
- célula: `text = str(cell.get("text", ""))`; `header` só se bool; `scope` só se permitido; `rowspan`/`colspan` só se inteiro ≥ 1; `metadata` só `column_index`; omite o resto;
- AST que ainda viole o schema ou os limites simples ⇒ tabela inutilizável com motivo registrado, sem chamada.
- **Contagem de grade** (corrige o item 5 da §4 da revisão da PR 292): o Core hoje consegue contar a grade, porque já chama `table_ast_column_count` (`libs/docstruct/src/docstruct/tables/ast.py:442`, com os spans de linha a partir de `:427`) em `pipeline/enrichment/tables.py:403`; depois desta migração não contará, porque a §7 remove essa importação, e é essa a razão de não haver pré-checagem de grade no estado-alvo (D11). O Core pré-verifica apenas comprimentos e contagens simples (linhas, células por linha, texto, bytes); o limite de grade é decidido pela resposta (`limit_exceeded` ou `table_limits_exceeded`).

**Risco de paridade (não verificado):** em S8, descartar uma linha ou célula malformada pode tornar linearizável um AST que hoje levanta `AttributeError` e é rejeitado. O Developer deve escrever um teste tabelado de variantes malformadas comparando o resultado local atual com projeção + capability. Em S8, se a projeção precisar descartar ou converter algo que muda o resultado, tratar como não linearizável.

### 5.5 S5: comparação da releitura

- `_table_reread_disqualified` passa a receber o resultado de `compare_reread{id, misread_ast, candidate_rows}` e aplica a política **na mesma precedência** (`enrichment/tables.py:476-496`):

| Ordem | Condição | Mensagem (inalterada) |
|---|---|---|
| 1 | `candidate_garble_reason` | `the new reading is misread too: {reason}` |
| 2 | `candidate_columns < misread_columns` | `the new reading has {w} column(s), the table {m}` |
| 3 | `not candidate_has_text` | `the new reading has no text` |
| 4 | `shared_word_ratio < 0.5` | `only {:.0%} of its words are in the table it would replace` |
| 5 | `kept_word_ratio < 0.5` | `it keeps only {:.0%} of the words of the table it would replace` |

- `candidate_has_text` deve equivaler ao conjunto `words` não vazio (`\w{2,}`); fixar por teste. As razões chegam truncadas em 6 casas; a comparação com 0,5 não muda, e o `.0%` só difere em bordas desprezíveis.
- A chamada fica em `_read_table` (`:321`), que já é assíncrona. Candidata acima do limite de grade (400) ⇒ leitura desqualificada com motivo explícito; conta como tentativa.
- A regex `_TABLE_WORD` sai do Core se não houver outro uso.

### 5.6 S6: backfill a partir do texto

- Enviar `text = (element.text or "").strip()`; texto vazio não gera chamada.
- `backfilled=false` ⇒ segue para o crop, como hoje.
- `backfilled=true` ⇒ gravar `table_ast`, `table_row_count`, `table_column_count`, `table_has_header` **do resultado**, `table_linearization_hint="text-heuristic"`, `text=""`, `invalidate_derived_results` (`:526-540`). A PR calcula os três valores com as mesmas expressões do Core.
- `input_fingerprint` deve ser `sha256` do texto enviado; divergência ⇒ `ToolboxProviderOutputInvalid`.
- `table_will_backfill` deixa de existir como cálculo local. #859 é preservado pela ordem em `_read_one` (`:105`): o backfill é consultado antes de qualquer `pdf.render`.

### 5.7 S7: normalização da leitura do modelo

- Chamar em `_read_one`, entre a leitura aceita e `_fold_table_reading` (`:155`); o fold continua síncrono e recebe o `NormalizeResult`.
- Requisição: `structured_rows` = células de `DataOutput.rows` (`text, header, scope, rowspan, colspan`), `caption`, `notes`, `warnings`, `verify_linearizable=false`. É o que `output_schemas.py:271-278` passa hoje.
- Do resultado: `table_ast` e `column_count`. `table_row_count = len(table_output.table_rows())` e `table_has_header` **permanecem locais** (não usam docstruct).
- `valid=false` ou limite excedido (grade, 10.000 linhas, 1.000 células por linha, texto de 100.000) ⇒ leitura não aplicada; motivo explícito (§8). Hoje o Core não tem esses tetos (D7).
- `DataAgent.process_region` não tem cache de região: uma falha aqui repete uma chamada paga na retomada.

### 5.8 S8: validação do `pandoc-table`

- Mantêm-se locais: checagem de conteúdo estruturado (`content.py:106`) e de texto não vazio (`:108-111`).
- Substituir `:114` por uma chamada por tabela (`verify_linearizable=true`), lendo `linearizable` **e** `error_reason`. Ignorar `valid` e `table_ast`. Tabela acima do limite volta com `linearizable=false` e `error_reason="table_limits_exceeded"`; ler só o primeiro campo relataria limite excedido como "não linearizável" (correção da revisão da PR 292, §4, item 4).

| Resposta | Resultado do método |
|---|---|
| `linearizable=true` | validada |
| `linearizable=false` com `table_limits_exceeded` | recusa por **limite excedido**, com mensagem própria, nunca "não linearizável"; rejeição determinística (§8.2.1): marcador `table_capability_failure` com `code="table_limits_exceeded"` e `retryable=false` |
| `linearizable=false` com outro `error_reason` | não linearizável, como hoje |

- Teto simples pré-verificado (§5.4) produz a mesma recusa por limite, sem chamada.
- Continua sendo método de validação: não grava no manifesto.
- Capability indisponível ⇒ `MethodResult(success=False, validated=False)` com mensagem própria, distinta de "sem estrutura".

### 5.9 Gate

| Método | Requisito |
|---|---|
| `picture-description` | `document.visual.context@1` como requisito; deixa de ser puramente "transitional" local |
| `table-enrichment` | `document.table.normalize@1` como requisito; `pdf.render` e VLM seguem opcionais |
| `pandoc-table` | `document.table.normalize@1` como requisito |
| `vision-description` | Sem mudança |

`tables_for_enrichment` não pode fazer chamada remota a partir do gate. Decidido (D3, 2026-12-10): sobreaproximação local. Ler = tabelas sem estrutura mais, com `visual_review`, as estruturadas; cortar = todas as que têm página em mídia renderizável. Muda apenas o que o gate **reporta** como chamada opcional; o comportamento de execução e o #859 não mudam.

## 6. `repetition_collapsed`: consumir, não recalcular

1. O Core envia sempre `collapse_repetition=false`; ligar a flag mudaria o texto hoje produzido.
2. O campo é consumido **apenas como guarda de contrato**: `repetition_collapsed != false` ⇒ `ToolboxProviderOutputInvalid`.
3. O Core não importa `docstruct.fusion.repetition` neste caminho, não compara textos para inferir colapso e não deriva o campo.
4. O oráculo exigido pelo #1135 existe na PR (`tests/fixtures/visual_context/deduplicate_description_oracle.json`, 19 casos). Para o Core interessam os casos com a flag desligada (`O03`, `O04`, `E325a`–`E325c`): copiar requisição e resultado esperado como fixtures de contrato do fake e do teste de paridade, sem recalculá-los.
5. Qualquer uso funcional do campo exige decisão própria.

## 7. Allowlist (`tests/fixtures/docstruct_import_allowlist.json`), por consumidor e módulo

| Módulo | Consumidor | Remover | Permanece |
|---|---|---|---|
| `docstruct.visual_text` | `pipeline/enrichment/pictures.py` | `TextOwnership`, `analyze_visual_text_ownership`, `collect_picture_context`, `deduplicate_picture_description` | `is_document_artifact`, `is_scene_artifact` |
| `docstruct.visual_text` | `payload.py`, `agents/prompt_tools.py` | — | sem mudança |
| `docstruct.placeholders` | `pictures.py`, `content.py`, `payload.py`, builder | — | sem mudança |
| `docstruct.tables.garble` | `enrichment/tables.py` (único) | entrada inteira | — |
| `docstruct.tables.text_rows` | `enrichment/tables.py` (único) | entrada inteira | — |
| `docstruct.tables.ast` | `enrichment/tables.py` | `raw_rows_from_table_ast`, `table_ast_column_count`, `table_ast_from_rows` | — |
| `docstruct.tables.ast` | `handlers/content.py` | `linearize_table_for_text` | `raw_rows_from_table_ast` (checagem de texto) |
| `docstruct.tables.ast` | `detectors/text.py`, `pipeline/elements.py`, `enrichment/inline_math.py`, `handlers/fusion.py`, `table_ast.py` | — | sem mudança |
| `docstruct.tables.structured` | `agents/output_schemas.py` | `table_ast_from_structured_rows` | `pipeline/elements.py` |
| `docstruct.fusion.repetition`, `.similarity`, `.noise` | todos | — | sem mudança |

Rodar `tests/test_architecture_layers.py`; atualizar os dois inventários.

## 8. Falha, cancelamento e degradação

### 8.1 Erros que sempre propagam
`ToolboxAuthorityMismatch`, `Substituted`, `Unconfirmed`, `ToolboxOperationCancelled`, `ToolboxOperationWaitTimeout`, `ToolboxProviderOutputInvalid`. Nunca viram resultado vazio nem degradação.

**Armadilha obrigatória:** `_enrich_picture_descriptions` usa `asyncio.TaskGroup` (`pictures.py:342`), que reembrulha em `ExceptionGroup`. O executor testa por `isinstance`, então um cancelamento viraria falha comum com replanejamento. Capturar o erro comum dentro de cada elemento e desembrulhar o propagável para fora do grupo. O mesmo vale para a passada `_retry_failed`.

### 8.2 Erros comuns (`ToolboxError`/`ValueError`)

| Operação | Comportamento | Registro | Decisão |
|---|---|---|---|
| `analyze_ownership` no bootstrap | Não anota; a execução segue | marcador no manifesto | D2 |
| `analyze_ownership` antes das descrições | Método recusa **antes** de pagar VLM | marcador + `MethodResult(success=False)` | D2 |
| `analyze_ownership` após as descrições | Descrições mantidas; método recusa | marcador + `success=False` | D4 |
| `deduplicate_description` | Mantém a descrição bruta do modelo | marcador no elemento | D4 |
| `assess_garble` | Tabelas sem estrutura seguem sendo lidas; método recusa citando os ids não avaliados | marcador no elemento | D5 |
| `backfill_from_text` | Sem crop e sem chamada ao modelo; tabela preservada | `table_read_failure` (§8.2.1) | D5 |
| `compare_reread` | Mantém a tabela anterior (`_keep_misread_table`) | `table_review` + marcador | D5 |
| `normalize_structured` (leitura) | Não aplica a leitura; tabela anterior preservada | `table_read_failure` (§8.2.1) | D5 |
| `normalize_structured` (pandoc) | Método recusa | marcador + `MethodResult` | — |

- Marcadores: `visual_context_failure` e `table_capability_failure` = `{operation, code, retryable}`. Só código de erro e a classe, sem conteúdo. O marcador em si não entra no payload. Aparece apenas em falha, logo não altera as referências diferenciais.
- `table_read_failure` hoje é `Literal["crop_unavailable","model_failed","admission_rejected"]` (`enrichment/tables.py:423`). Acrescentar `normalization_failed` e `normalization_rejected` (D5.1), ambos refletidos em `handlers/tables._outcome`.
- Um backfill ou uma normalização que dê certo depois remove `table_read_failure` e o marcador do elemento (hoje o caminho de backfill não remove o motivo).
- Falhas da capability **não** alimentam o `ProviderBreaker` (é do provider de modelo).
- Cancelamento na Toolbox é HTTP 409 (`OperationCancelledError`), não 499.

#### 8.2.1 Retentativa (D10)

**Regra.** Falha transitória ou do lado da capability **pode** ser retentada; rejeição determinística da entrada **não pode**. Na dúvida, a falha é tratada como do lado da capability.

| Classe | Erros | `table_read_failure` | `retryable` |
|---|---|---|---|
| Propaga, sem registro de degradação | os da §8.1 e `ToolboxRecoveryRequired` | — | — |
| Transitória ou do lado da capability | `ToolboxTimeout`; `ToolboxProviderUnavailable` (inclui `ToolboxUnavailable`); `ToolboxError` genérico (HTTP 500 e 502 `provider_execution_failed`); `ToolboxCapabilityNotFound`, `ProviderNotFound`, `ProviderNotBound`; autenticação; `ToolboxContractViolation`; qualquer erro não listado | `normalization_failed` | `true` |
| Rejeição determinística da entrada | `ToolboxInvalidInput` (inclui `limit_exceeded`); `ToolboxUploadTooLarge`; `ToolboxUnsupportedMediaType`; `ValueError` local; teto verificado antes do envio; `valid=false` com `error_reason` | `normalization_rejected` | `false` |

A ordem dos `isinstance` importa: `ToolboxInvalidInput` é subclasse de `ToolboxCapabilityError`, e `ToolboxProviderOutputInvalid` é subclasse de `ToolboxContractViolation`.

**Onde "retentar" acontece:**

| Nível | Transitória | Determinística | Evidência no Core |
|---|---|---|---|
| SDK, dentro da chamada | só timeout e indisponibilidade, no mesmo endpoint, para capability idempotente | nunca | `toolbox/endpoints.py:28` (`FAILOVER_ERRORS`); `client.py:419,467`; `transport.py:114-135` |
| Segunda passada da mesma execução | **não** | não | `enrichment/common.py:43` só repete `model_failed` e `admission_rejected`; `enrichment/tables.py:196-205` refaria `_read_one`, com novo crop e `DataAgent` pago, sem cache |
| Replanejamento | **não** repete o método | não | `execution/models.py:30-35` (`MethodFailureKind` só tem `admission_rejected`; indisponibilidade e timeout são falhas comuns); `executor.py:603-633,708-727` e `planning/pddl_processor.py:204-205` excluem o método que falhou; em tabelas a falha por elemento nem reprova o método (`handlers/tables.py:148`) |
| Nova execução | **sim** | repete o mesmo resultado | `pipeline/visual_failures.py:30` (`_RETRYABLE_VISUAL_FAILURES`) → `payload.py:229-248` não marca como cacheável; `backend/service.py:182` não reaproveita |

**Aplicação:**
- `normalization_failed` entra em `_RETRYABLE_VISUAL_FAILURES` e **não** entra em `_RETRIED_VISION_FAILURES`.
- `normalization_rejected` não entra em nenhum dos dois: a execução é cacheável, como já ocorre com respostas que se repetiriam (`visual_failures.py:21-29`). A degradação fica explícita no elemento e na mensagem do método, mas **não é contada** em `pddl_visual_failures`.
- Um marcador com `retryable=true` também impede o cache. Hoje nada faria isso: a dedup que falha deixa a descrição completa, e obrigação aberta com `recovery="human-review"` não bloqueia o cache (`payload.py:240-243`). A checagem fica em `visual_failures.py`, sem mexer na computação de `payload.py`; a forma como aparece em `pddl_visual_failures` é a da RC-1 (§8.2.2).
- Na recusa do `pandoc-table`, o marcador é a única escrita no manifesto (exceção à §5.8).
- Nenhuma falha de capability define `failure_kind`.
- O slot de registro (§9) deve incluir o fingerprint da requisição: em operação identificada, um 400 `invalid_input` também pode ser recusa por conflito de comando (`ports.py:395-410`), que não prova rejeição da entrada.

**Verificação:** um caso por classe. Transitória: execução não cacheável, sem segunda passada e sem repetir o método no replanejamento. Determinística: execução cacheável e nenhuma retentativa.

#### 8.2.2 RC-1: falha transitória não fica no cache (restrição de implementação)

**Requisito.** Uma execução em que alguma chamada de `document.visual.context@1` ou `document.table.normalize@1` falhou por causa transitória ou do lado da capability (§8.2.1) **deve** produzir payload com `cacheable=false` e com essa falha contada em `canonical_metadata.pddl_visual_failures`, qualquer que seja o desfecho do método, do replanejamento ou da resposta do modelo.

**Por que o código atual (`9d91f3b0`) não cumpre isso:**
- `_RETRYABLE_VISUAL_FAILURES` (`pipeline/visual_failures.py:30`) não contém o motivo novo.
- `_visual_failure` e `_visual_failures` (`visual_failures.py:75-125`) não leem `visual_context_failure`, `table_capability_failure` nem marcador de manifesto.
- O ramo `answered` de `_record_unread_table` (`enrichment/tables.py:354-357`) remove `table_read_failure`.

**A implementação deve:**
1. Incluir `normalization_failed`, e não `normalization_rejected`, em `_RETRYABLE_VISUAL_FAILURES`.
2. Fazer `_visual_failures` contar todo marcador com `retryable=true`, de elemento e de manifesto, na categoria `capability`, sem recontar elemento já contado pelo motivo. **Não** usar `pictures` nem `tables` para marcadores: essas categorias geram os avisos de imagem não descrita e de tabela não lida (`payload.py:150-155`), falsos quando o conteúdo foi entregue.
3. Gravar o marcador de manifesto como `Observation` (`manifest/models.py:195-201`), sem conteúdo, e não em `extractor.configuration`.
4. Não deixar o ramo `answered` apagar um motivo de capability registrado na passada atual.
5. Remover motivo e marcador somente quando a mesma operação para o mesmo alvo der certo.

**Como verificar** (no payload final, depois dos replanejamentos, e no cache do serviço):

| Caso | Esperado |
|---|---|
| Fake com falha transitória em cada uma das seis operações | `cacheable=false`; a requisição seguinte não é servida do cache |
| Modelo respondeu e a normalização falhou por causa transitória | `normalization_failed` permanece; `cacheable=false` |
| Dedup com falha transitória | contada em `capability`; nenhum aviso de imagem não descrita |
| Rejeição determinística | a falha, por si, não impede o cache |
| Mesma operação dá certo depois | motivo e marcador removidos |

## 9. Observabilidade

**Atualização de 2026-12-10 (ruling do Architect, `core-observability-durable-location-ruling.md`; a adição da tabela `attempt_capability_records` em `history.db`, gravada pela porta `RunPorts.capability_records`, foi autorizada pelo mantenedor em 2026-12-10, com três condições: `delete_request` apaga as linhas filhas na mesma transação do registro pai do job, com teste de que apagar um job não deixa órfãos; o id da tentativa é indexado (opcionalmente capability e operation); e "sem expiração" significa o tempo de vida do registro do job, não retenção indefinida):** o checkpoint de execução não serve para o registro durável. Mudaram o local e as lacunas desta seção; registro lógico, H1–H4 e vocabulário não mudaram.

Decidido (D1, 2026-12-10), igual ao C-05 fase 2 (§13 e §13.1): opção B, com journal operacional em `history.db` para a operação em voo e registro compacto e durável do estado aplicado na tabela `attempt_capability_records` do mesmo banco, filha de `job_attempts`, correlacionados por `operation_id`, sem usar `extractor.configuration` como log e sem conteúdo bruto. No registro lógico abaixo, `applied` é a coluna `state` e `response_fingerprint` é anulável.

**Registro lógico por decisão:** `{operation_id, capability, operation, scope, input_digest, response_fingerprint?, versions?, target_ids, applied}`, em que `?` marca campo nulável. Nunca `description`, textos, linhas ou AST.

**Requisitos de chave do helper compartilhado** (revisão da PR 292, `acp-292-review.md` §4, itens 1–3). Valem para o helper que o C-05 entrega e para os dois consumidores; o texto é o mesmo nas especificações do C-05 e do C-10.

- **H1 — chave calculada antes da chamada.** Todo registro, inclusive o de operação em voo e o de falha, é identificado por `capability`, `operation`, `scope` e `input_digest`. O `input_digest` é calculado pelo Core sobre a entrada como enviada, na forma que o consumidor definir, exista ou não digest na resposta. Nada da resposta entra na chave.
- **H2 — fingerprint de resposta é adicional.** `binding.request_fingerprint` inclui versões do servidor e só chega no sucesso: é um campo nulável, nunca obrigatório.
- **H3 — o escopo leva o id do elemento ou da tabela.** `deduplicate_description` não carrega id, e duas figuras com entradas idênticas teriam o mesmo digest. Em chamada em lote, o escopo leva a lista ordenada dos ids do lote (em lote por páginas, as páginas e os ids nelas).
- **H4 — `versions` é opaco.** O helper armazena e devolve a estrutura sem interpretá-la nem exigir chaves: fusion compare acrescenta `strategy`, e há capabilities sem `input_digest` no binding. É nulável, porque só há binding no sucesso. Só o consumidor a interpreta.

**Campo de estado: vocabulário canônico (restrição do helper compartilhado).** `applied` usa **somente** os seis valores abaixo; o helper recusa qualquer outro, e nenhuma entrega cria um vocabulário próprio. Detalhe adicional vai no código de razão, nunca no estado.

| Estado | Significado |
|---|---|
| `adopted` | resposta válida cuja recomendação o Core seguiu, com ou sem mutação |
| `rejected` | resposta válida cuja recomendação a política do Core recusou |
| `not_applied` | resposta válida sem recomendação a seguir, ou descartada porque a unidade atômica de que faz parte não foi aplicada |
| `degraded` | sem resultado utilizável; o processamento seguiu sem ele |
| `failed` | sem resultado utilizável; o método recusou ou o erro foi propagado |
| `cancelled` | o cancelamento venceu a transição terminal |

- O estado descreve a resposta da capability, não o conteúdo que ela avaliou: um `compare_reread` que leva a recusar a releitura do modelo é `adopted`.
- Rejeição da entrada pela Toolbox, inclusive `normalization_rejected`, é `degraded` ou `failed`, **nunca** `rejected`.
- Retentabilidade não é estado: fica no marcador (§8.2.1).
- Com desfecho desconhecido (`ToolboxOperationWaitTimeout`, `ToolboxRecoveryRequired`) não se grava estado; a linha do journal fica não resolvida. Os estados de ciclo de vida do journal não mudam.

**Mapeamento do C-10:**

| Situação | Estado |
|---|---|
| `adopted`, `rejected`, `not_applied` (redação anterior) | os mesmos |
| `backfill_from_text` com `backfilled=false` | `not_applied` |
| `normalize_structured` com `linearizable=false` (pandoc), exceto `table_limits_exceeded` | `adopted` |
| lote válido descartado porque outro lote falhou | `not_applied` |
| `analyze_ownership` falha no bootstrap; falha de dedup, backfill, `compare_reread` ou normalização de leitura; `valid=false` na leitura | `degraded` |
| falha que faz o método recusar (`analyze_ownership` no método, `assess_garble`, pandoc); autoridade; `ToolboxProviderOutputInvalid`; `table_limits_exceeded` no pandoc (§5.8) | `failed` |
| `ToolboxOperationCancelled` | `cancelled` |

**Registro:** os dois seams usam o helper compartilhado que o C-05 entrega (D9), sem mecanismo próprio. Precedente no código: `pipeline/handlers/text_normalization.py:137` usa `ports.remote_operation(...)`; ali o slot é determinístico por (escopo, fingerprint da requisição); no helper vale a chave de H1.

**Lacunas verificadas no código atual, que o helper precisa fechar (D1, D9):**
1. `backend/services/operation_journal.py` não tem coluna para `versions`, `input_digest` ou estado aplicado; a tabela nova os guarda, e o journal não muda.
2. As linhas do journal são apagadas quando o job termina sem operações pendentes (`backend/service.py:262-282`, `api/routes/jobs.py:227`) e expiram. A linha nova acompanha o registro do job (`delete_request`), sem expiração própria. *2026-12-10:* "sem expiração" é o tempo de vida do registro do job, não retenção indefinida.
3. `MethodResult` (`execution/models.py:42-49`) não tem campo de evidência estruturada; o helper grava por porta (`RunPorts.capability_records`), sem passar por `MethodResult` nem por artefato em arquivo.
4. O mecanismo ainda não existe em `develop` `9d91f3b0`: o C-05 fase 2 está em implementação e o C-10 fica bloqueado nele até o merge (D9).
5. A anotação do bootstrap não pertence a nenhum método e roda no extrator, que hoje recebe só `operations`: a porta precisa chegar até ele.
6. Escrita antes do checkpoint do passo, best-effort; ausência de linha é desconhecido, nunca `not_applied`. O Core não lê a tabela para decidir.

## 10. Sequenciamento com o C-09

- Arquivo compartilhado: `pipeline/handlers/tables.py`. C-09 muda `_mark_table_inline_math` (chamada em `:96`) e o import em `:43-45`; C-10 muda o entorno de `:132` e a passagem do `garbled` a `_enrich_table_structures` (`:84`). `:96` não muda aqui.
- O #1132 cita `handlers/table_enrichment.py`, que não existe; o arquivo real é `handlers/tables.py` (com `enrichment/inline_math.py`).
- **Pode começar antes do C-09:** sim, sob um único responsável declarado para `handlers/tables.py`, condição admitida pelo #1135 e pelo aditivo §5 regra 3. O caminho de imagens e o `pandoc-table` são independentes.
- **Fatiamento decidido (D8, 2026-12-10):** duas PRs, imagens e `pandoc-table` (PR-I1) separadas de tabelas (PR-I2), em lugar da PR-I única do aditivo. O plumbing vai na PR-I1 (detalhe do Architect). Só a PR-I2 toca o arquivo compartilhado.
- **Dependência do C-05 (D9, 2026-12-10):** o C-05 entrega o helper compartilhado de observabilidade; o C-10 o consome e não cria outro. Se o C-05 não tiver sido mergeado, o C-10 fica bloqueado nesse helper, nas duas PRs, pois ambas registram decisões.
- Sem PR aberta do C-09 no Core na consulta.

## 11. Diferencial e paridade

1. `tests/differential/references/{core-0.3.11,0.3.13,0.3.14,0.3.18,0.3.19}` (55 JSON) **não são regeneradas**; zero diferença.
2. Não alterar `runner.HARNESS_FILES` (`__init__.py`, `fake_toolbox.py`, `jsonio.py`, `runner.py`). Adicionar `visual_context_fake.py` e `table_normalize_fake.py` no padrão de `structure_repair_fake.py` e publicar as capabilities no catálogo do perfil (`profiles.CatalogueToolbox`).
3. A comparação é sobre JSON com `sort_keys=True` (`runner.py:313`).
4. O fake calcula com docstruct, logo **não prova paridade com a Toolbox**. Exigir um teste de paridade com o manifest/provider reais (`docstruct-visual`, `docstruct-tables`), comparando para o mesmo corpus: ownership, contexto, texto deduplicado, motivo de garble, AST normalizado, backfill, métricas de releitura e linearizabilidade.
5. Registrar o commit Toolbox usado no teste de paridade.

## 12. Critérios de aceitação

| # | Critério | Como verificar |
|---|---|---|
| CA1 | Os 8 sites não executam computação docstruct local | allowlist conforme §7; `test_architecture_layers.py` verde; `grep` sem os símbolos removidos |
| CA2 | `DataOutput.table_ast()` removido | `grep` |
| CA3 | Diferencial sem diferença, referências intocadas | `git diff --stat tests/differential/references` vazio; suite verde |
| CA4 | Paridade com os providers reais | teste da §11.4 |
| CA5 | Constantes de releitura no Core, precedência e mensagens inalteradas | teste tabelado da §5.5 |
| CA6 | `collapse_repetition=false` em toda requisição; `true` na resposta falha fechado | dois testes no fake |
| CA7 | Folds continuam síncronos | revisão de código |
| CA8 | Cancelamento durante descrições chega ao executor sem `ExceptionGroup` | teste da §13 |
| CA9 | Nenhuma falha de capability apaga descrição ou tabela existente nem passa em silêncio. Toda falha transitória (`normalization_failed` ou marcador com `retryable=true`, no elemento ou no manifesto) é contada em `pddl_visual_failures`, para a execução não ser gravada no cache nem reaproveitada, inclusive quando o modelo respondeu (o ramo `answered` de `_record_unread_table` não pode apagar o motivo) | testes de degradação por operação; payload com `cacheable=false` por classe transitória |
| CA10 | Backfill bem-sucedido ⇒ zero chamadas a `pdf.render` e VLM | contagem no fake (#859) |
| CA11 | `assess_garble` calculado uma vez por execução do método | contagem no fake |
| CA12 | Registros de observabilidade identificam binding e adoção, sem conteúdo | conforme D1 |
| CA13 | `extractor.configuration` não recebe registros novos | teste de manifesto |
| CA14 | Gate exige as capabilities conforme §5.9 sem chamar a Toolbox além do catálogo | `test_toolbox_availability_gate.py` |
| CA15 | `_element_bbox`/`payload.py` e demais itens da §2.2 inalterados | diff |
| CA16 | RC-1: falha transitória ou da capability deixa o payload `cacheable=false` e contada em `pddl_visual_failures`, sem aviso falso | tabela de verificação da §8.2.2 |
| CA17 | O campo `applied` só recebe os seis estados canônicos da §9 | teste: o helper recusa outro valor; um caso por linha do mapeamento |
| CA18 | No `pandoc-table`, tabela acima do limite é recusada como limite excedido, nunca como não linearizável (§5.8) | fake com `linearizable=false` + `table_limits_exceeded`: mensagem de limite, marcador com `retryable=false`, estado `failed`; `linearizable=false` com outro motivo segue como não linearizável |

O texto do #1135 lista como evidência linhas que as decisões mantêm locais (`pictures.py:402,406`, `content.py:28,64`, `vision_agent.py:60,852`). Ler "no local Docstruct computation left for the migrated paths" como os 8 sites desta especificação (D6).

## 13. Plano de testes

Execução local: testes dirigidos, até 2 workers; suite completa na CI.

| Grupo | Casos |
|---|---|
| Determinismo | descrições concluindo em ordem invertida ⇒ mesmo manifesto; lotes por página = lote único; ids duplicados ou faltantes na resposta ⇒ falha fechada; `versions` diferentes entre lotes ⇒ falha fechada |
| Oráculo | `O03`, `O04`, `E325a`–`c`; guarda de `repetition_collapsed`; sem `surrounding_text` ⇒ nenhuma chamada; `kind="formula"` ⇒ nenhuma chamada |
| Ownership | `libs/core/tests/test_visual_text_ownership.py` (#398, #263, #325, #653) contra o fake; foto avulsa × página de documento; imagem injetada; zero imagens |
| Degradação parcial | uma de N deduplicações falha; um lote de ownership falha ⇒ nada aplicado; tabela acima da grade não esconde as demais; cada linha da §8.2 |
| Cancelamento | `ToolboxOperationCancelled` em cada operação, inclusive dentro do `TaskGroup` e na segunda passada |
| Tabelas | precedência de desqualificação; projeção de AST malformado (§5.4); limites da §5.7 |
| Paridade real | §11.4 |
| Regressão | `test_picture_enrichment_flow.py`, `test_picture_description_method.py`, `test_picture_description_failures.py`, `test_vision_provider_breaker.py`, `test_table_visual_review.py`, `test_table_enrichment_flow.py`, `test_table_enrichment_method.py` |

Fake de apoio: seguir `libs/core/tests/structure_repair_support.py`.

## 14. Riscos

| Risco | Impacto | Mitigação |
|---|---|---|
| `ExceptionGroup` mascara cancelamento ou saída inválida | P1 | §8.1, CA8 |
| Falha no bootstrap mascarada: `payload.py:540-568` recalcula ownership localmente, com `standalone` derivado de outra forma | P2 | marcador explícito (D2, decidido); documentar que o payload é fallback local fora do escopo |
| Catálogo sem a capability: o bootstrap roda antes do gate | P2 | implantar Toolbox antes do Core; seguir com marcador (D2, decidido) |
| Fake com docstruct esconde divergência real | P2 | teste de paridade (CA4) |
| Projeção do AST altera linearizabilidade | P2 | §5.4 |
| Falha de normalização repete chamada paga (`DataAgent` sem cache) | P2 | motivo explícito; sem segunda passada nem replanejamento, só nova execução quando a falha é transitória (D10, §8.2.1) |
| Mais chamadas remotas por documento | P2 | uma avaliação de garble em lote; dedup só com contexto; medir contagem no teste de fluxo |
| Divergência de versão docstruct Core (0.6.2) × Toolbox (0.6.0) | P2 | validar `versions.docstruct`; paridade na CI |
| Conflito com C-09 em `handlers/tables.py` | P3 | responsável único; PR-I2 separada |

## 15. Divergências entre a capability e o design aceito (§2.8)

A capability ainda **não está mergeada**; compara-se com `755a9979`.

| Tema | Design | Capability na PR |
|---|---|---|
| `ownership` | mapa | lista; imagens ficam em `picture_contexts` (A3) |
| Entrada de ownership | mínima | `metadata_flags`, `pages`, `bbox`, `media_facts` (A2) |
| `is_mostly_visual` / placeholder | citados na migração F3-D | sem operação (A4, OQ-5) |
| Dedup | campos menores | acrescenta `mentioned_elements`, `described`, `classified_as_logo` (A1) |
| Cobertura do `collapse` do `VisionAgent` | "cobre também" | fica local (OQ-4) |
| Consumo de `visual.context` pelo F4 (`payload.py`) | previsto | não nesta fase |
| `table.normalize` | menor | `placeholder_text`, `caption/notes/warnings`, `linearizable` anulável, `error_reason` (A6) |
| Cancelamento | 499 | 409 |
| Limites | — | colapso ≤ 6.000 caracteres (surgiu na revisão, fora de A1–A7; não afeta o Core com a flag desligada); grade ≤ 100.000 células em todas as operações |

Divergências do aditivo em relação ao código atual:
- §3.3 afirma que `DataOutput.table_ast()` roda na validação da saída do agente; ele é chamado no fold (`enrichment/tables.py:384`).
- §3.5 diz que `table_will_backfill` deve ser preservado; como cálculo antecipado do gate ele não pode continuar local nem remoto sem custo (D3).

## 16. Decisões do mantenedor (2026-12-10)

Em 2026-12-10 o mantenedor aceitou as recomendações de todos os itens desta seção (registro a partir do despacho do coordenador). Onde outras seções ainda disserem "proposta", "recomendação" ou "aprovação" sobre D1–D8, vale esta seção.

| # | Questão | Decisão em 2026-12-10 |
|---|---|---|
| **D1** | Observabilidade: o journal não guarda estado aplicado e é apagado ao fim do job | **Opção B:** journal para a operação em voo e registro compacto e durável do estado aplicado, com correlação explícita entre os dois, em helper compartilhado com o C-05. *Atualização de 2026-12-10:* o checkpoint de execução, local original, foi verificado e não serve; ruling do Architect: tabela `attempt_capability_records` em `history.db` (§9), gravada pela porta `RunPorts.capability_records`, autorizada pelo mantenedor em 2026-12-10, com três condições: `delete_request` apaga as linhas filhas na mesma transação do registro pai do job, com teste de que apagar um job não deixa órfãos; o id da tentativa é indexado (opcionalmente capability e operation); e "sem expiração" significa o tempo de vida do registro do job, não retenção indefinida |
| **D2** | Falha de `analyze_ownership` no bootstrap | Seguir com marcador e recusar no método |
| **D3** | Gate de tabelas sem chamada remota | Sobreaproximar |
| **D4** | Falha após VLM pago (dedup ou segunda anotação) | Dedup: manter a descrição bruta e marcar. Anotação: recusar o método. Aceita-se que a descrição bruta repita texto adjacente, porque o payload ainda deduplica localmente |
| **D5** | Degradação de tabelas | Seguir a §8.2, com o novo valor `normalization_failed` (redação original; o conjunto de valores é o de D5.1) |
| **D5.1** | Marcadores de motivo da normalização (supera D5, que nomeava apenas `normalization_failed`) | `normalization_failed` para falha transitória ou do lado da capability; `normalization_rejected` para rejeição determinística da entrada. A retentabilidade passa a ser propriedade do marcador, não julgamento de quem lê, e a recusa do método e o replanejamento ficam consistentes com o que o código faz |
| **D6** | Exclusões | Excluir `payload.py`, `elements.py`, os helpers de salvage, `is_document_artifact`/`is_scene_artifact` e a descoberta de alvos. **Registro explícito:** `_table_element_has_structured_content` continua sendo docstruct local dentro do caminho de tabelas |
| **D7** | Tetos publicados que o Core não tem (descrição, grade, linhas, células) | Degradar explicitamente |
| **D8** | Divisão da entrega | Duas PRs: imagens e `pandoc-table` separadas de tabelas |

**D9 — Posse do helper (2026-12-10).** A fase 2 do C-05 já está em implementação e precisa do mecanismo primeiro: **o C-05 entrega o helper compartilhado; o C-10 o consome e não cria outro. Se o C-05 não tiver sido mergeado, o C-10 fica bloqueado nesse helper.**
- *Razão:* um só mecanismo de registro, local durável e correlação, construído por quem precisa dele antes. *2026-12-10:* o local é a tabela `attempt_capability_records` em `history.db`, autorizada pelo mantenedor, gravada pela porta `RunPorts.capability_records` com os seis estados canônicos; as linhas duram o que durar o registro do job.
- *Evidência:* C-05 redirecionado para a opção B em 2026-12-10, registrado agora na §13 de `core-1130-c05-phase2-implementation-spec.md`. O estado "em implementação" vem do despacho; na consulta não encontrei branch nem PR do #1130 no remoto.

**D10 — Retentativa (2026-12-10).** Falha transitória ou do lado da capability pode ser retentada, por nova execução (além das retentativas internas do SDK); rejeição determinística da entrada não é retentada. Detalhe na §8.2.1.
- *Razão:* o Core não repete método por falha de capability no replanejamento, e a segunda passada repetiria uma chamada de modelo paga.
- *Evidência:* a da tabela de níveis da §8.2.1, em `develop` `9d91f3b0`.
- *Proveniência:* o critério (transitória × determinística) veio do despacho e a classificação por erro foi derivada do código pelo Architect. A separação em dois valores foi aceita pelo mantenedor em 2026-12-10 (D5.1).

**D11 — Quem aplica um teto de grade, linhas ou elementos (2026-12-10).** A Toolbox, não o Core. Os limites publicados que o Core já pré-verifica (§5.3, §5.4) não mudam.
- *Razão:* este import, neste caminho, se aposenta com a migração, e reter o contador iria contra ela. A razão **não** é que a fase zere os imports computacionais de docstruct: a §7 e a D6 mantêm outros depois dela. Além disso, a capability tem de rejeitar de todo modo, com erro e motivo documentados, e o teto em bytes (no máximo os 8 MiB publicados) limita o custo de transporte dessa rejeição.
- *Consequência:* no estado-alvo o Core não consegue pré-verificar um teto de grade; depende da resposta e do motivo da capability, e a regra de aceitação da §5.3.1 é demonstrada dentro da capability, com as mesmas margens e teste de fronteira na dimensão declarada.
- *Risco residual aceito:* uma tabela patológica que caiba no teto em bytes e ainda exceda o teto de grade é rejeitada pela Toolbox depois do transporte; é o custo de não manter o contador no Core.
- *Proveniência:* decisão do coordenador, transmitida no despacho.

**D12 — Teto de lote em grade ou linhas: decisão adiada, condicional e bloqueante (2026-12-10).** Não se acrescenta agora à PR #292, que já foi revisada e recomendada.
- *Estado:* no HEAD `755a9979` a capability limita grade e linhas só por tabela e o lote a 500 tabelas (`operations/table_normalize.py:451-466`). Um teto de lote em grade ou linhas seria código novo na Toolbox e provavelmente uma nova versão da capability, depois do merge da PR #292.
- *Condição:* a medição da §5.3.1 avalia o trabalho total do lote no pior caso (500 tabelas, cada uma perto do teto por tabela). Se ele não satisfizer a regra de aceitação, o teto de lote é **obrigatório**, exige nova versão da capability, e a PR de tabelas fica bloqueada até ele existir.
- *Caso contrário:* se os tetos por tabela e o limite de 500 tabelas contiverem o lote dentro da regra, registrar que o teto de lote é desnecessário e por quê, com a evidência medida.
- *Proveniência:* decisão do coordenador, transmitida no despacho.

**Condições de reavaliação:**
1. Mudança de schema ou operação na PR Toolbox #292 antes do merge.
2. C-09 mergeado antes do início desta fase.
3. *Atualizada em 2026-12-10 (a condição original, sobre o checkpoint, ocorreu e foi resolvida pela autorização da tabela):* o registro durável exigir mudança incompatível em `attempt_capability_records` ou descumprir uma das três condições da autorização (exclusão na mesma transação do job, sem órfãos; índice pelo id da tentativa; retenção igual à do registro do job, não indefinida).
4. O C-05 não ter sido mergeado quando o C-10 precisar do helper: o C-10 fica bloqueado, e qualquer proposta de o C-10 criar o mecanismo reabre D9.
5. O helper entregue pelo C-05 não atender ao registro lógico da §9 (inclusive a anotação sem método e `versions` por capability), ou a opção B de D1 ser alterada em qualquer das duas entregas.
6. Mudança no código em que D10 se apoia: `MethodFailureKind`, os conjuntos de motivos retentáveis, as condições de cache ou a política de retentativa do SDK.
