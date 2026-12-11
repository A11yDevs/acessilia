# Proposta arquitetural: contratos mínimos da Toolbox e integração no Core para as fatias F2 e F3 (`Core #804` / `#735`)

**Status:** revisão R4 para ratificação humana da revisão exata. Substitui a R3 publicada no PR #1151, integrada em `8ea0b30aac904670cf65994c709f8c92f6245702`, a R2 do PR #1150 e a R1 do PR #1149. Documento originalmente autorado localmente em 2026-12-08; origem: `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-f2-f3-toolbox-contracts-and-integration.md`.
**R4 revalidada:** Core `develop` `8ea0b30aac904670cf65994c709f8c92f6245702`; baseline Toolbox herdada da R3 `develop` `a0481dd4d0acad240ae9aa617b694326660a052a`; escopo C-08/C-09.
**Data da R4:** 2026-12-10.
**Autor:** Acessilia Architect · **Decisor final:** mantenedor (`A11yDevs/acessilia` e `A11yDevs/acessilia-toolbox`)
**Escopo:** fatias **F2 (reparo, ordenação e resgate)** e **F3 (multimodal e matemática)** de `A11yDevs/acessilia#804` dentro de `#735`.
**Base R3 (registro histórico, escopo C-08/C-09):**
- `A11yDevs/acessilia` (`develop`): `853963bd8453ce9d34a1557e268dc52f0406855e` (merge da R2 pelo PR #1150).
- `A11yDevs/acessilia-toolbox` (`develop`): `a0481dd4d0acad240ae9aa617b694326660a052a` (baseline herdada na R3).
**Base R4 revalidada:** Core `develop` `8ea0b30aac904670cf65994c709f8c92f6245702` (merge da R3 pelo PR #1151); o baseline Toolbox `a0481dd4d0acad240ae9aa617b694326660a052a` é carregado da revisão anterior, sem nova verificação nesta correção focal.
- Os SHAs da revisão original de 2026-12-08 são snapshots históricos de autoria, não o estado atual; a R1 foi submetida no PR #1149, fechado sem merge, a R2 no PR #1150 e a R3 no PR #1151, agora substituídas por esta R4.

> **Proveniência e verificação de pin:** leitura estática direta nos SHAs acima e nas issues/PRs referenciadas (`#804`, `#735`, `#980`, `#982`, `#992`, `#998`, `#1082`, `#1106`, `#1111`, `#1112`; Toolbox `#117`, `#118`, `#170`, `#264`, `#265`, `#266`, `#273`, `#277`, `#278`, `#279`, `#280`; Core PRs `#1104`, `#1105`, `#1108`). `git diff --stat docstruct-v0.6.0..42549788 -- libs/docstruct/src/docstruct/` altera apenas `__init__.py`, `canonical.py` e `text/code_reflow.py`: **todos os algoritmos de F2 e F3 são idênticos entre `docstruct 0.6.0` (Toolbox) e `0.6.1` (Core)**. O pin da Toolbox permanece em `0.6.0`; a correção de `bare_latex` em equações exige `docstruct >= 0.6.2` e é rastreada por **Toolbox #285**.

---

## 0. Linha de base efetiva e governança aplicável

### Estado já mesclado (não duplicar)

| Frente | Evidência mesclada | O que falta para F2/F3 |
|---|---|---|
| **F1a (bootstrap facts)** | Core `#1104`/`#1105` (leitor opcional com fallback); Toolbox `#264` (`operations/bootstrap_facts.py`, privado). | Decisão `Core #1106` **D1** (ponto de referência pré vs pós-roteamento/layout) antes de ativação pública e antes de F2/`rescue-omitted` (RV-06) depender de facts. |
| **F1b (fusão mono/dual)** | Toolbox `#266` → `#273` → `#277`/`#278` publicou **`document.fusion.candidate@1`** (`docstruct-fusion`, `transport: in_process`, com `docstruct` em `versions()`). Core `#1108` preparou o consumidor fail-closed (`toolbox_fusion_candidate.py`). **Core `#1122` (C-01) ligou o consumidor à capacidade publicada** (mesclado). | Corrigir `#992` (guarda de repetição autorreferencial) com oráculo independente antes de aposentar fusão local e `sdk/operations/fusion.py`. |
| **F3 prep (evidência de reconhecimento)** | Toolbox `#265` + `#279` (`operations/recognition_evidence.py`, privado): separa `validate_scale` de bytes PNG/JPEG/TIFF, modela `recognized` vs `legitimate_absence`, recusa TIFF em `table.recognize@1`, impõe placeholders `candidate-pending-approval`. | Promover o contrato de evidência para revisão versionada pública de `math.recognize` (fechando `#118`) e alinhar `table.recognize@2` (`#170`) quando autorizado. |
| **Core `#980` (preparo matemático remanescente)** | **Lote 1:** Core `#1111` (remover `normalize-formula-detected`) — **mesclado**.<br>**Lote 2a:** Toolbox `#280` (absorver `bare_latex` + `named_operators` em `math.convert`/`math.verbalize`) — **mesclado**.<br>**Lote 2b:** Core `#1112` / `#1126` (consumir `math.convert@2` e `math.verbalize@2` no Core preservando `obligations.py` e fallback canônico) — **mesclado**.<br>**Lote 3 opcional** (`variables` / `mark_implicit_products`) permanece coordenado com `ADR-0036` e F4. | Lote 3 opcional (`variables` / `mark_implicit_products`) coordenado com `ADR-0036` e F4. |
| **Pré-requisitos transversais** | `Core #1082` fechado pelo PR #1134; `ADR-0040` aceita; `Core #982` rastreia invalidação de `formula_recognition`/`equation_number`/ownership visual. | O gate de cancelamento de #1082 está satisfeito; alinhar as chaves de invalidação `#982` com os contratos de delta F2/F3 antes da migração correspondente. |

### Regras arquiteturais vinculantes
- **ADR-0032 (Accepted):** reutilizar o processo leve da Toolbox (`acessilia_toolbox.operations.*` + providers `transport: in_process`), sem novos sidecars nem cópia de código do Docstruct; agrupar por coesão sem criar 1 RPC por micro-transformação; nunca trafegar `ProcessingManifest` completo; registrar versões de `docstruct`/runtime/provider em `reported_versions()`, chave de cache e proveniência.
- **ADR-0017 (Accepted) e ADR-0028 (Proposed):** hoje `acessilia_sdk.operations.{formula,fusion,page_judge}` e `plan_downscale` rodam no chamador (`acessilia-sdk`). Sob `#804`/`#735` G04, o Core SDK mantém transporte, contratos, validação pura de parâmetros (ex.: `validate_shrink_to`) e aliases depreciados com critério explícito de saída; toda computação documental migra para a Toolbox.
- **ADR-0036 (Accepted):** no perfil `obligations@2.4`, a invalidação seletiva de `mathml`/`verbalization` permanece determinística e fora do plano (fronteira única em `pipeline/payload.py` + `formula_conversions.py`), e a regeneração chama `math.convert`/`math.verbalize`.
- **ADR-0012 (Accepted) e `#804` MG-01:** prompts, schemas de resposta (`VisionOutput`/`DataOutput`) e decisões autorizadas de `VisionAgent`/`DataAgent` **podem permanecer no Core em 0.3.0** (chamando o VLM pelo gateway da Toolbox); `vision-description` e `pandoc-table` retêm apenas checagens lógicas/contratuais no Core após a migração da computação documental.
- **Auditoria pré-migração (`docs/architecture/toolbox-runtime-placement.md`):** cada método/wrapper passa pelos 5 destinos (*Aposentar, Remover duplicata, Incorporar, Migrar, Manter no Core*); paridade com defeito conhecido não prova correção (MG-07 invariante 8).

---

## 1. Grupos coesos, capacidades e versões (F2 e F3)

Em `planning/toolbox_gate.py`, restam **16 métodos `transitional`** (11 em F2, 5 em F3), **2 `validation`** (`vision-description`, `pandoc-table`), **1 `symbolic`** (`human-review`, fica no Core) e **1 `NEVER_AVAILABLE`** (`table-specialist`). A arquitetura mínima abaixo cobre **todos** os caminhos suportados de F2 e F3 com **apenas 6 capacidades `in_process` novas** (3 em F2, 3 em F3), **1 capacidade já publicada** (`document.fusion.candidate@1`) e revisões versionadas de `math.convert`, `math.verbalize`, `pdf.render` e `math.recognize`. A R2 concretiza a revisão de render como `pdf.render@3`, preservando `@2`; a R3 explicita seus limites e resultados geométricos. Zero novos containers/sidecars.

### Tabela consolidada de capacidades e versões

| Grupo | Capacidade e versão | Status | Provider (`transport`) | Cobre no Core / SDK | Permanece no Core |
|---|---|---|---|---|---|
| **F2-0** | `document.fusion.candidate@1` (e rev. `1.1.0` / `@2` p/ `#992`) | **Publicada** (`#273`) + **C-01 wiring mesclado em Core `#1122`** + rev. `#992` pendente | `docstruct-fusion` (`in_process`, `>=1.0.0`, `#992`: `>=1.1.0`) | Wire binding do Core (`#1108`/`#1122`: `toolbox_extractor`, `pipeline/fusion`, `handlers/fusion`), retirada de `sdk/operations/fusion.py` e `FusionPolicy` local. | Política de adoção (`dual-provider-fusion` apenas), roteamento de páginas (ou decisão D-F2-5), reuso/cache autorizado, PL-02. |
| **F2-A** | `document.text.repair_unicode@1` | **Nova — fase 1 mesclada em Toolbox `#284` (commit `8d77f359`)**; fase 2 em voo (`#1118`) | `docstruct-text` (`in_process`, `>=1.1.0`) | `unicode-repair` (`handlers/unicode_repair.py`), detector (`detectors/text.py:detect_legacy_unicode`), overlays de negação (`negation_overlay`, `downward_edges`, `has_latex_markup`), reparo em células `table_ast`. | Modo `off/detect/repair`, limiar documental (`standalone_spacing_min=5`), seleção de alvos, aplicação de deltas, `invalidate_derived_results`, aviso em `payload.py`. |
| **F2-B** | `document.structure.repair@1` | **Nova** | `docstruct-structure` (`in_process`, `>=1.0.0`) | 5 métodos single-source + `detectors/layout.py`: `deterministic-heading-repair`, `line-number-extractor`, `verse-chunker` (+ `split_box_rows`), `tailjoin` / `tailjoin-positioned`, `xycut-order`, e detecção de heading-gaps (RV-06). | Seleção de obrigação/alvos, exclusão de `is_slide_heading`, mutação do manifesto (`replace_elements`, `remap_references`, `unique_element_id`, `joined_provenance`, `record_structural_remap`), PL-02. |
| **F2-C** | `document.fusion.compare@1` | **Nova** | `docstruct-fusion` (`in_process`, `>=1.1.0`) | 4 métodos dual-source + `handlers/judge.py` + `pipeline/secondary.py`: `skeleton-order`, `table-smart-fusion` (pareamento + complexidade), `agreement-rule` (`decide_v1`, sujeito a D-F2-3), `rescue-omitted` (identificação + âncoras), `should_judge` (`judge_prefilter`). | Verificação SHA-256 do artefato secundário, guarda do par calibrado (`docling+mineru`), política de aceite/adoção de tabela e `inline_math_stale`, splice/IDs/replanejamento de resgate, decisão de `human-review`. |
| **F3-A** | `math.convert@2` e `math.verbalize@2` (com `@1` legacy passthrough) | **Revisão entregue** — Lote 2a (`Toolbox #280`) + Lote 2b (`Core #1112`/`#1126`) **mesclados**; Lote 3 opcional pendente | `math-speech` (`http`, `>=1.1.0` com `docstruct` em `reported_versions()`) | `#980` Lote 2a/2b (`bare_latex` + `named_operators`, `#546` em `latex-to-mathml` e `verbalize` `pt-BR`). `@1` legacy passthrough mantido para compatibilidade. Opcional Lote 3: parâmetro `variables` para `mark_implicit_products`. | `label_spoken_formula` (`"Fórmula: "`), `_formula_has_readable_content` (`obligations.py`), `bare_latex` fallback em `canonical_builder.py` até F4, invalidação seletiva `ADR-0036` (`formula_conversions.py`). |
| **F3-B** | `pdf.render@3` (preserva o `@2` publicado) + `math.recognize@2` + alinhamento `table.recognize@2` (`#170`) | **Nova revisão versionada** (promove `#265`/`#279`) | `pymupdf-pdf` (`in_process`), provider de `math.recognize`, `qwen3-vl-8b` / futuro `#170` | Retira a composição migrada de downscale/clip e reconhecimento do SDK/Core; fecha `#118` (`legitimate_absence`); base p/ DN-06. | Validação pura de `shrink_to`; decisão de fallback para VLM conforme D-F3-4; reclassificação `formula -> picture`; PL-02 commitment (`#640`); invalidação `#982`. |
| **F3-C** | `document.math.mark_inline@1` | **Nova** | `docstruct-math` (`in_process`, `>=1.0.0`) | `inline-math-marker` (`handlers/inline_math.py`, `enrichment/inline_math.py`) e marcação de células em `table-enrichment` (`detect_inline_math_by_page`, `splice_inline_math`, `assign_runs_to_cells`, `top_left_box`, `holds_point`, `is_detached_overlay`). Reutiliza `pymupdf-pdf` internamente (ADR-0032). | `inline_math_policy` (`off`/`fonts`), descoberta de alvos e `inline_math_renewed`, limpeza de `inline_math_stale`, aplicação de deltas e `record_derived`, ADR-0036. |
| **F3-D** | `document.visual.context@1` e `document.table.normalize@1` | **Novas** | `docstruct-visual` e `docstruct-tables` (`in_process`, `>=1.0.0`) | `picture-description` (`visual_text.*`, `placeholders.*`, `collapse` de `VisionAgent`) e `table-enrichment` (`table_garble_reason`, `rows_from_visual_table_text`, `table_ast_from_rows`, `table_ast_from_structured_rows`, `normalize_strict_table_ast`, comparação técnica de releitura). | Prompts/schemas/budgets/breaker de `VisionAgent` e `DataAgent` (`ADR-0012`); limiar `_TABLE_REREAD_MIN_SHARED=0.5` e orçamento de releituras; validações lógicas de `vision-description` e `pandoc-table`. |

> **Observações explícitas de auditoria (o que NÃO vira capacidade):**
> - `Core #998` (fidelidade de código): pertence à correção do algoritmo em `docstruct.text.code_reflow` + composição canônica **F4** (`Toolbox #256`), nunca a nova capacidade F2 ou restauração de `pandoc-code`.
> - `vision-description` e `pandoc-table` (`LOCAL_METHODS` papel `validation`): **Manter no Core** como validações contratuais/lógicas; remover apenas o import computacional `linearize_table_for_text` (coberto por `document.table.normalize@1`) e `has_meaningful_text`.
> - `FusionAgent` (`agents/fusion_agent.py`) e os 4 agentes órfãos Dr.DocBench (`AdjudicationAgent`, `OrderAdjudicationAgent`, `PageLevelAgent`, `TableSpecialistAgent`) + `NEVER_AVAILABLE_METHODS["table-specialist"]`: **sem consumidor em produção** após F2; aposentar/remover do Core ou mover para tooling de benchmark (ver Decisão D-F2-4).
> - `docstruct.data_uri.decode_data_uri` (`enrichment/common.py`): utilitário RFC 2397 de biblioteca padrão (sem algoritmo documental); mover para helper interno ou contrato de entrada sem criar RPC.

---

## 2. Formas contratuais exatas (DTOs, envelopes e erros)

Todos os contratos novos seguem o padrão estrito já estabelecido em `text-normalization-{request,result}@1.json` e `fusion-candidate-{request,result}@1.json`:
- JSON Schema Draft 2020-12 (`$id: urn:a11y-devs:schema:<nome>:1.0.0`), `additionalProperties: false` em todos os objetos (exceto mapas explícitos de estatísticas/metadados quando declarados), números finitos (`allow_inf_nan=False`), chaves duplicadas recusadas, limites explícitos de bytes/profundidade/itens.
- **Vínculo de contexto obrigatório:** todo resultado devolve `binding: {request_fingerprint, input_digest, versions: {composition, docstruct, ...}}` e/ou `input_fingerprint` por alvo (`sha256:<64-hex>`), nunca um `ProcessingManifest` completo (`#908`, ADR-0032).
- **Sem efeito lógico ou adoção:** nenhum contrato altera obrigações, orçamentos ou marca resultados como aceitos (PL-02 permanece exclusivo do Core).
- **Erros tipados:** reutilizam exclusivamente a taxonomia existente (`InvalidInputError` 400, `UnsupportedMediaTypeError` 415, `ProviderOutputInvalidError` 502 [`#117`], `ProviderUnavailableError` 503, `OperationCancelledError` 499 [`#1003`]) e códigos subtipados apenas quando distinguem modos de recuperação (como `fusion_candidate_*`).

### 2.1. `document.text.repair_unicode@1` (F2-A)
- **Entrada (`artifact/unicode-repair-request@1`, `application/json`, limite 8 MiB / 2.000 itens):**
```json
{
  "contract": "unicode-repair@1",
  "mode": "detect | repair",
  "language": "pt-BR",
  "policy": {
    "standalone_spacing_min": 5,
    "allow_standalone_override": null,
    "overlay_host_tolerance": 6.0
  },
  "elements": [
    {
      "id": "el-1",
      "block_type": "prose | heading | table | formula | other",
      "page_number": 1,
      "bbox": {"left": 0.0, "top": 0.0, "right": 100.0, "bottom": 20.0, "coord_origin": "TOPLEFT"},
      "text": "string | null",
      "table_ast": "object | null",
      "overlay_already_resolved": false
    }
  ]
}
```
- **Saída (`artifact/unicode-repair-result@1`, `application/json`):**
```json
{
  "contract": "unicode-repair@1",
  "mode": "detect | repair",
  "binding": {"request_fingerprint": "sha256:...", "versions": {"composition": "unicode-repair/1.0.0", "docstruct": "0.6.0"}},
  "document_evidence": {
    "elements_with_signal": 3,
    "combining_runs": 1,
    "combining_marks": 1,
    "dotless": 0,
    "spacing_diacritics": 6,
    "spacing_word_internal": 6,
    "replacement_characters": 0,
    "allow_standalone_applied": true
  },
  "overlays": [
    {"overlay_id": "el-slash", "outcome": "composed | host-is-latex | ambiguous | no-candidate | ambiguous-host | no-host", "host_id": "el-1 | null"}
  ],
  "results": [
    {
      "id": "el-1",
      "input_fingerprint": "sha256:...",
      "edited": true,
      "text": "string | null",
      "table_ast": "object | null",
      "rules": ["spacing_diacritic"],
      "edits": 2,
      "needs_review": false,
      "confidence": 0.95,
      "negation_overlays_composed": 1
    }
  ]
}
```
- **Invariantes:** `mode="detect"` retorna `overlays=[]` e nenhum delta de texto/AST (preservando estritamente `LEGACY_UNICODE_REPAIR=detect`); em `mode="repair"`, overlays são resolvidos **antes** do reparo textual; fórmulas com `has_latex_markup` retornam `host-is-latex` intocadas; elementos já marcados `overlay_already_resolved=true` são idempotentes em retry.

### 2.2. `document.structure.repair@1` (F2-B)
- **Entrada (`artifact/structure-repair-request@1`, `application/json`, limite 8 MiB / 5.000 blocos):** união discriminada por `operation`:
  - `operation: "repair_headings"` (`dry_run: bool`): `headings: [{id, type: "title"|"heading", hierarchy_level: int}]` (em ordem de leitura).
  - `operation: "extract_line_numbers"` (`dry_run: bool`): `blocks: [{id, type, role, text, bbox?}]`.
  - `operation: "chunk_verse"` (`dry_run: bool`, `max_chars: 300`, `kind: "records"|"all"`): `blocks: [{id, type, role, text, bbox?}]`.
  - `operation: "join_tail"` (`dry_run: bool`, `position_mode: "auto"|"none"`, `mode: "end"|"num"|"any"`, `max_len: 50`, `k: 3`, `bot: "keep"|"hdr"`): `pages: [{page_number, target_ids: [...], blocks: [{id, type, role, text, bbox?}]}]`.
  - `operation: "xycut_order"` (`dry_run: bool`): `pages: [{page_number, items: [{id, bbox: [x0,y0,x1,y1]}]}]` (caixas normalizadas `[0,1]`; exclusão de `is_slide_heading` feita pelo Core).
  - *(Opcional se F1a `bootstrap_facts` não cobrir RV-06)* `operation: "detect_heading_gaps"`: mesma entrada de `repair_headings`, retornando `heading_gaps: [{element_id, previous_level, current_level}]`.
- **Saída (`artifact/structure-repair-result@1`, `application/json`):** envelope comum `{contract: "structure-repair@1", operation, dry_run, binding, changed: bool, observations: ...}` mais payload discriminado:
  - `repair_headings`: `updates: [{id, new_level, demote_title_to_heading: bool, changed: bool}]`, `gaps_before: [...]`.
  - `extract_line_numbers`: `results: [{id, input_fingerprint, changed, text, line_numbers: [str]}]`.
  - `chunk_verse`: `splits: [{id, input_fingerprint, chunks: [{text, line_count, bbox: [l,t,r,b] | null}]}]` (já inclui `split_box_rows`!).
  - `join_tail`: `page_plans: [{page_number, position: "top"|"bot"|null, changed, survivor_id, removed_ids: [str], joined_text, before_count, after_count}]`.
  - `xycut_order`: `page_orders: [{page_number, changed, ordered_ids: [str]}]`.
- **Invariantes:** `ordered_ids` é permutação exata dos `id`s recebidos por página; `join_tail` valida atomicamente que todos os `removed_ids` pertencem a `target_ids` (ou devolve `mismatch` tipado sem efeito parcial); `dry_run=true` permite que `detectors/layout.py` (se mantido — ver D-F2-1) use exatamente o mesmo motor sem duplicar `docstruct`.

### 2.3. `document.fusion.compare@1` (F2-C)
- **Entrada (`artifact/fusion-compare-request@1`, `application/json`, limite 12 MiB / 2.000 elementos por lado):**
  - Campos comuns: `contract: "fusion-compare@1"`, `operation: "skeleton_order" | "table_select" | "agreement_route" | "rescue_omitted" | "judge_prefilter"`, `strategy: "default"` (opaca; parâmetros técnicos como `min_iou=0.3`, `min_text_ratio=0.8`, `min_skeleton_match=0.5`, `min_contained_text=8` ficam calibrados sob a estratégia versionada na Toolbox, nunca espalhados no Core!), `context: {document_id, revision, primary_provider, secondary_provider, input_digest}`, `pages: [{page_number, primary_size?, secondary_size?, primary_elements: [...], secondary_elements: [...]}]`.
- **Saída (`artifact/fusion-compare-result@1`, `application/json`):** `{contract, operation, strategy, binding}` + resultado por operação:
  - `skeleton_order`: `pages: [{page_number, status: "reordered"|"confirmed"|"insufficient_match", ordered_ids: [str], matched_count, match_ratio}]`.
  - `table_select`: `tables: [{primary_id, matched_secondary_index: int|null, primary_has_spans: bool, secondary_empty: bool, recommended_source: "primary"|"secondary", reason: "primary-has-spans"|"no-secondary-table"|"no-secondary-match"|"secondary-table-empty"|"preference-secondary"}]` *(Core aplica sua política de adoção e decide `inline_math_stale`!)*.
  - `agreement_route`: `pages: [{page_number, recommended_choice: "primary"|"secondary", reason: str}]`.
  - `rescue_omitted`: `pages: [{page_number, insertions: [{after_primary_id: str|null, secondary_source_index: int, source_element_id: str}]}]` *(Core instancia os `ManifestElement` resgatados, gera IDs únicos, faz splice e replaneja necessidades!)*.
  - `judge_prefilter`: `pages: [{page_number, should_judge: bool, reason: str}]`.
- **Invariante de não adoção:** nunca modifica ou substitui elementos; `primary_provider`/`secondary_provider` são registrados na proveniência, enquanto o Core continua dono da guarda do par calibrado (`docling+mineru`).

### 2.4. Revisão `document.fusion.candidate` para `#992` (F2-0b)
- Requer correção prévia em `docstruct.fusion.payload` / `docstruct.fusion.repetition` (novo wheel `docstruct >= 0.6.2` + atualização do SHA-256 na Toolbox) usando **o outro provedor** (nunca o texto do próprio bloco) como referência de repetição legítima, com oráculo independente cobrindo `primary-only`, `secondary-only` e `both`.
- Expor sob revisão versionada (`docstruct-fusion >= 1.1.0`, `composition: "fusion-candidate/1.1.0"`, ou estratégia explícita / `@2` — ver Decisão D-F2-2) para impedir reutilização de cache de `1.0.0` e permitir rollback limpo.

### 2.5. `math.convert@2` e `math.verbalize@2` revisados (F3-A — `#980` Lote 2a/2b + Lote 3 opcional)
- **Lote 2a (`Toolbox #280`, mesclado):** preserva `schemas/latex@1.json`, `schemas/mathml@1.json`, `schemas/verbalized@1.json`. Em `MathSpeechProvider`:
  - `math.convert` (`direction == "latex-to-mathml"` exclusivamente) e `math.verbalize`: aplicam `bare_latex` → `normalize_named_operators` (+ `speak_named_operators` condicionado a `language == "pt-BR"` em `verbalize`).
  - Entrada vazia pós-`bare_latex` (`"$ $"`) → `InvalidInputError` (400). `mathml-to-latex` intocado.
  - `reported_versions()` / `reported_components` inclui `docstruct` (invalidando cache quando `docstruct` muda).
  - Documentar explicitamente semântica de `document["latex"]` na resposta (eco da forma `bare_latex` normalizada para compatibilidade).
- **Lote 2b (`Core #1112`/`#1126`, mesclado):** consome `math.convert@2` e `math.verbalize@2` no Core preservando `obligations.py` e fallback canônico; `@1` legacy passthrough mantido para compatibilidade com Toolbox antiga.
- **Lote 3 opcional (pós-Lote 2b, coordenado com ADR-0036 e F4):** parâmetro opcional `variables: list[str]` (itens `^[A-Za-z]$`, ordenados e deduplicados na chave de cache e proveniência) aplicando `docstruct.text.implicit_products.mark_implicit_products`.

### 2.6. Revisões de `pdf.render` e `math.recognize` (F3-B; aplicação R3)

- **`pdf.render@2` permanece inalterada:** a versão publicada aceita `artifact/binary@1` com PDF, PNG e JPEG e retorna `artifact/image@2` por referência. R3 não troca esse envelope nem seus significados publicados de `clip` e `scale`.
- **`pdf.render@3` (R2, detalhada em R3):** nova versão aditiva, com `artifact/binary@1` e os mesmos tipos PDF/PNG/JPEG; saída por referência em `artifact/image@3`. O schema `image@3` retém os campos e semânticas de `image@2` e adiciona `applied`, `no_op_reason`, `clip_used` e `binding`. A decisão de criar capability e schema novos evita alterar silenciosamente `image@2`, que é estrito (`additionalProperties: false`) e consumido pelo SDK do Core. `pdf.render@2` continua disponível para clientes atuais.
  - Mantém `page_number`, `dpi`, `max_side` e `clip`; a combinação legada `max_side` + `clip` continua válida.
  - Usa `shrink_to` (`0 < shrink_to < 1`) como limite máximo da escala final em pixels por unidade de página: `effective_scale = min(dpi / 72, shrink_to)`. Se `effective_scale == dpi / 72`, não houve redução: `applied=false`, `no_op_reason="already_within_scale"` e nenhum artefato; caso contrário, `applied=true` e o resultado `scale` é `shrink_to`. Não reutiliza o nome de saída `scale` como parâmetro de entrada.
  - `clip_min_side` é expresso em unidades de página, default 4 e mínimo 1. `raw_clip` exige coordenadas finitas e `coord_origin` explícito. Para `clip_policy: "best_effort"`, normalizar cantos, converter para origem canônica top-left, intersectar com os limites da página, expandir cada lado simetricamente em torno do centro até o mínimo e clampear aos limites da página. Se a página inteira for menor que o mínimo numa dimensão, usar toda essa dimensão; resultado menor devido aos limites da página continua válido. Retângulo não finito, sem interseção ou de área resultante zero retorna somente `InvalidInputError(400, reason="unusable_clip")`; nunca usar a página inteira como fallback nem retornar no-op.
  - `clip_used` contém `left`, `top`, `right`, `bottom` e o `coord_origin` da entrada; representa o retângulo efetivamente aceito no referencial de entrada. `clip` mantém semântica publicada.
  - `pdf.render@3` limita o payload binário efetivo a 32 MiB, com validação pré-cache e pré-provider; exceder retorna HTTP 413 `payload_too_large`. O limite global de upload do deployment é uma barreira externa e não substitui o limite da capability.
  - O SDK do Core mantém o cliente de `pdf.render@2` e adiciona o consumidor de `@3`; `plan_downscale` é retirado do caminho migrado. A validação pura recebe `shrink_to` (`validate_shrink_to`) e não lê bytes nem importa `docstruct.imaging`.
- **`math.recognize@2` (D-F3-2, `#265`/`#279`):** recebe o artefato de imagem por referência (`artifact_id`) e aceita contexto opcional `region_target`, `text_layer_hint` e `separate_equation_number`. Não usa `data_base64` no fluxo 0.3.0; upload inline requer requisito explícito futuro.
  - Rapid Latex OCR é o provider padrão de `@2`, isolado da escolha existente de `@1` pela configuração Core `toolbox_math_recognize_v2_provider` (default `rapid-latex-ocr`), passada explicitamente na chamada de `@2`. A configuração `toolbox_math_recognize_provider` e os providers de `@1` permanecem inalterados.
  - O timeout hint e o timeout do provider são 60 segundos. `provider_version` vem de `/version`; a versão do descriptor é fallback, nunca um `1.0.0` codificado.
  - `recognition_mode`: `remote_ocr` é afirmado pelo provider; `cache_only`, pela camada de cache; `crop_only` e `vlm_fallback` são evidência do Core, não valores fabricados pelo provider Toolbox. `legitimate_absence` só é emitido com sinal explícito do sidecar. LaTeX vazio sem esse sinal é saída de provider inválida, não ausência presumida.
  - `region_target` é opcional; `target` só aparece no resultado se o contexto veio na requisição. Para `legitimate_absence`, `candidates=[]` e `equation_number={"label":"", "stripped_latex":""}`; não há candidato principal exigido.
  - O envelope de resultado preserva `outcome`, candidatos ordenados e proveniência. `recognition_mode` reportado pela Toolbox fica limitado a `remote_ocr` e `cache_only`; os modos do Core permanecem no registro de execução do Core.

### 2.7. `document.math.mark_inline@1` (F3-C)
- **Entrada (`artifact/inline-math-request@1`, `application/json`, limite 12 MiB):**
  - Fonte de spans (exatamente um via `oneOf`): `{source_artifact_id: "art_...", pages: [1, 2]}` (reutiliza `pymupdf-pdf` internamente na Toolbox, ADR-0032, evitando tráfego de spans brutos) **OU** `{spans_by_page: {...}}` (para fixtures/testes offline).
  - `policy: "fonts"`, `elements: [{id, type: "paragraph"|...|"table", text?, table_ast?, placements: [{page_number, bbox}]}]`, `overlay_candidates: [{id, page_number, bbox, text}]`.
- **Saída (`artifact/inline-math-result@1`, `application/json`):**
  - `{contract: "inline-math@1", binding, status: "marked"|"spans_unavailable", stats: {elements, marked, unmatched}, results: [{id, input_fingerprint, changed, text?, table_ast?, matched_runs: int, unmatched_runs: int}], claimed_overlays: [{overlay_id, host_id, outcome: "inline-math"}]}`.

### 2.8. `document.visual.context@1` e `document.table.normalize@1` (F3-D)
- **`document.visual.context@1`** (`artifact/visual-context-{request,result}@1`):
  - `operation: "analyze_ownership"`: recebe `media_facts: {document_artifact, scene_artifact, artifact_nature?}` + elementos das páginas (`id, type, text, bbox, metadata_flags: {slide_visual, injected_picture}`); devolve `ownership: {id -> {role, owner_picture_id, ...}}`, `picture_contexts: [{picture_id, scene_text: [str], surrounding_text: [str], is_mostly_visual: bool, is_placeholder_visual: bool}]`. Consumível tanto por `picture-description` quanto por **F4** (`payload.py`).
  - `operation: "deduplicate_description"`: recebe `description`, `scene_text`, `surrounding_text`, `collapse_repetition: bool`; devolve `{text, deduplicated: bool, is_confirmed_logo: bool, scene_text_residue: [str], repetition_collapsed: bool}` (cobre também `VisionAgent`'s `collapse`!).
- **`document.table.normalize@1`** (`artifact/table-normalize-{request,result}@1`):
  - `operation: "assess_garble"`: recebe `tables: [{id, text?, table_ast?}]`; devolve `{id, has_structured_content, column_count, garble_reason: str|null, can_backfill_from_text: bool}`.
  - `operation: "backfill_from_text"`: recebe `{id, text}`; devolve `{id, input_fingerprint, backfilled: bool, table_ast, row_count, column_count, has_header}`.
  - `operation: "normalize_structured"`: recebe `{id, structured_rows | table_ast, verify_linearizable: bool}`; devolve `{id, valid: bool, linearizable: bool, table_ast, row_count, column_count, error_reason: str|null}` (alimenta `DataAgent` e retira `linearize_table_for_text` de `pandoc-table`!).
  - `operation: "compare_reread"`: recebe `{id, misread_ast, candidate_rows}`; devolve métricas técnicas puras `{candidate_garble_reason, misread_columns, candidate_columns, shared_word_ratio, kept_word_ratio, candidate_has_text}` — o Core mantém a política de limiar (`_TABLE_REREAD_MIN_SHARED = 0.5`) e orçamento de tentativas (`_TABLE_REREAD_ATTEMPTS = 3`)!

---

## 3. Integração no Core, fronteiras com F1a/F1b/F4 e controle de estado

### Padrão único de integração no Core (baseado em `handlers/text_normalization.py` + `toolbox_fusion_candidate.py`)
1. **Registro e gate (`#848`):** cada método migrado sai de `LOCAL_METHODS` (encolhendo `TRANSITIONAL_BASELINE`) e entra em `METHOD_TOOLBOX_REQUIREMENTS` (ou `METHOD_OPTIONAL_CAPABILITIES` onde degradação por elemento é contratual, ex.: `inline-math-marker`, `formula-recognizer`), com versão mínima exigida.
2. **DTOs gerados e validação na fronteira:** gerar DTOs do Core SDK a partir dos JSON Schemas publicados pela Toolbox; recusar respostas fora do contrato como `ToolboxProviderOutputInvalid` (ADR-0040).
3. **Sem fallback local silencioso e sem masking de cancelamento (`#1082`, ADR-0035, ADR-0040):** `ToolboxOperationCancelled`, `ToolboxProviderOutputInvalid`, `ToolboxAuthority*` e `FusionCandidateBindingError` propagam sem disparar fallback local, provedor secundário ou VLM.
4. **Identidade, revisão e PL-02 (`#640`, `#982`):** toda observação remota é correlacionada ao `input_fingerprint` e `content_revision(element)` antes de mutar o manifesto; se o elemento mudou no intervalo, a observação é rejeitada (`stale`) sem efeito parcial; toda mutação aceita dispara `invalidate_derived_results` cobrindo também as chaves de `#982` (`formula_recognition`, `equation_number`, ownership visual).
5. **Fronteiras compartilhadas a acordar antes de editar adaptadores comuns (MG-05):**
   - **Com F1a (`Core #1106` D1 e RV-06):** `handlers/rescue.py` ainda chama `_derive_processing_needs` (`find_heading_gaps`) após resgatar títulos. A migração de `rescue-omitted` (F2-C) deve usar `document.structure.repair@1` (`detect_heading_gaps`) ou a capacidade pública de F1a **somente após D1 fixar o ponto de referência** (pré vs pós-roteamento/layout).
   - **Com F4 (`Toolbox #256`) em `payload.py`, `formula_conversions.py` e `canonical_builder.py`:** F3 **não** reescreve `payload.py` nem `canonical_builder.py` unilateralmente. F3 publica os contratos de evidência/dados derivados (`visual_text_ownership`, `inline_math`, `formula_recognition`, `formula_conversion` + `#982`) e mantém `bare_latex` em `canonical_builder.py` (para garantir `test_delimited_formulas_deliver_what_0_3_36_did[no-conversion]`) até F4 assumir a montagem canônica; edições em arquivos compartilhados exigem um único dono de integração por PR.

---

## 4. Dependências e ordem de execução

```mermaid
flowchart LR
  P0["Pré-requisitos: #1082 cancelamento + #1106 D1 + #1111 Lote 1"]
  F1bWire["D1: Ligar Core ao document.fusion.candidate@1 (#273/#1108/#1122) ✅ ENTREGUE"]
  Doc992["D2: Corrigir #992 no Docstruct + rev. fusion-candidate 1.1"]
  F2A["D3: F2-A document.text.repair_unicode@1 (TB -> Core) — fase 1 ✅ ENTREGUE (#284), fase 2 em voo (#1118)"]
  F2B["D4: F2-B document.structure.repair@1 (TB -> Core)"]
  F2C["D5: F2-C document.fusion.compare@1 + retirar secondary/agents (TB -> Core)"]
  F3A["D6: F3-A #980 Lote 2a (#280 ✅) -> Lote 2b (#1112/#1126 ✅) — ENTREGUE"]
  F3B["D7: F3-B pdf.render@3 + math.recognize@2 (TB -> Core/SDK; preserve pdf.render@2)"]
  F3C["D8: F3-C document.math.mark_inline@1 (TB -> Core)"]
  F3D["D9: F3-D document.visual.context@1 + document.table.normalize@1 (TB -> Core)"]
  F3E["D10: Retirar sdk/operations/* + acordo F3/F4 (payload/canonical)"]

  P0 --> F2B
  P0 --> F2C
  P0 --> F3B
  P0 --> F3C
  F1bWire --> Doc992
  F1bWire --> F2C
  Doc992 --> F3E
  F2A --> F2C
  F2B --> F2C
  F3A --> F3B
  F3A --> F3E
  F3B --> F3E
  F3C --> F3D
  F3D --> F3E
```

### Regras de sequenciamento (Gate 1 de `toolbox-runtime-placement.md`)
1. **Sempre:** contrato publicado + implementação + testes/fixtures na Toolbox **antes** do binding no SDK e da troca do consumidor no Core (`TB -> SDK/Core -> encolhimento de allowlist e LOCAL_METHODS`).
2. **Paralelismo seguro:**
   - **Trilha F2-0 (imediata):** `D1` (ligar Core ao `document.fusion.candidate@1` já publicado em `#273`) **entregue em Core `#1122` (C-01)**.
   - **Trilhas paralelas pós-decisões:** `D3` (F2-A Unicode — fase 1 entregue em `#284`, fase 2 em `#1118`), `D4` (F2-B Structure), `D6` (F3-A `#980` Lote 2a→2b **entregue**), `D8` (F3-C Inline Math) tocam arquivos independentes na Toolbox e no Core.
   - **Pontos de sincronização obrigatórios:**
     - `D5` (F2-C `rescue-omitted` / `secondary.py` / aposentadoria de `FusionAgent`) depende de `D1`, `D3`, `D4` e da decisão `#1106` D1 (RV-06).
     - `D7` (F3-B `pdf.render@3` + `math.recognize@2`; `pdf.render@2` preservada) coordena com `#982` e `#735` DN-06; o gate de cancelamento de #1082 foi fechado por #1134.
     - `D10` (retirada de `acessilia_sdk.operations.*` e limpeza final de `payload.py`/`canonical_builder.py`) exige `D1..D9` e acordo explícito com F4 (`Toolbox #256`).

---

## 5. Entregáveis candidatos (propostas — nenhuma issue criada)

| ID | Repositório | Entregável candidato | Depende de | Dívida aposentada (`LOCAL_METHODS` / allowlist) |
|---|---|---|---|---|
| **C-01** | Core (`acessilia`) | **ENTREGUE** — Ligar consumidor F1b (`#1108`/`#1122`) ao `document.fusion.candidate@1` publicado (`#273`) via SDK REST | `#273` (já mesclado) | `docstruct.fusion.payload.fuse_extraction_payloads` e `docstruct.policy.FusionPolicy` no caminho ativo |
| **C-02** | Core (Docstruct) → Toolbox → Core | Corrigir `#992` (guarda de repetição não autorreferencial) com oráculo independente; publicar pin `docstruct` e revisão `fusion-candidate` | C-01, D-F2-2 | Remove limitação conhecida `#992` e destrava retirada da fusão local |
| **C-03** | Toolbox → Core | **FASE 1 ENTREGUE** (`#284`, commit `8d77f359`) — F2-A: publicar `document.text.repair_unicode@1` (`docstruct-text >= 1.1.0`) e migrar `unicode-repair` + `detectors/text.py`; **fase 2 em voo** (`#1118`) | — | `unicode-repair`; `docstruct.text.unicode_repair`, `docstruct.text.negation_overlay` (em `unicode_repair.py`), `downward_edges` |
| **C-04** | Toolbox → Core | F2-B: publicar `document.structure.repair@1` (`docstruct-structure`) e migrar heading/line-numbers/verse/tailjoin/xycut + `detectors/layout.py` | D-F2-1 | 6 métodos (`deterministic-heading-repair`, `line-number-extractor`, `verse-chunker`, `tailjoin`, `tailjoin-positioned`, `xycut-order`); `detectors/layout.py`, `handlers/structure.py:split_box_rows` |
| **C-05** | Toolbox → Core | F2-C: publicar `document.fusion.compare@1` (`docstruct-fusion >= 1.1.0`) e migrar `skeleton-order`, `table-smart-fusion`, `rescue-omitted`, `agreement-rule` (ou aposentar), `judge_prefilter` | C-01, C-03, C-04, `#1106` D1, D-F2-3 | 4 métodos (`skeleton-order`, `table-smart-fusion`, `rescue-omitted`, `agreement-rule`); `pipeline/secondary.py` computação, `handlers/judge.py:should_judge` |
| **C-06** | Core | Aposentar `FusionAgent` e aplicar disposição aprovada aos 4 agentes órfãos Dr.DocBench + `table-specialist` | C-04, C-05, D-F2-4 | 10+ entradas de `docstruct.*` em `agents/*`; limpa `NEVER_AVAILABLE_METHODS` |
| **C-07** | Toolbox (`#280` ✅) → Core (`#1112`/`#1126` ✅) + Core (`#1111` ✅) | **ENTREGUE** — F3-A: executar `#980` Lote 1 (`#1111`), Lote 2a (`#280`) e Lote 2b (`#1112`/`#1126`) | D-F3-1 | `detectors/text.py:normalize_latex`, `handlers/formula.py:speak_named_operators`, `normalize_named_operators` no envio |
| **C-08** | Toolbox → Core/SDK | F3-B: publicar revisão adicional `pdf.render@3` preservando `pdf.render@2`, e publicar `math.recognize@2` (evidência `#265`/`#279` + fecha `#118`) | `#1082` (fechada por #1134), D-F3-2, D-F3-3 | Cliente versionado de PDF, seleção versionada do provider de reconhecimento, composição de candidatos e `equation_number` |
| **C-09** | Toolbox → Core | F3-C: publicar `document.math.mark_inline@1` (`docstruct-math`) e migrar `inline-math-marker` + marcação de células em `table-enrichment` | `#1082`, C-03 | `inline-math-marker`; todo `docstruct.text.inline_math`, `holds_point`, `is_detached_overlay` em `inline_math.py` |
| **C-10** | Toolbox → Core | F3-D: publicar `document.visual.context@1` e `document.table.normalize@1`; migrar computação local de `picture-description`, `table-enrichment`, `pandoc-table` e `VisionAgent:collapse` | C-09, D-F3-4, acordo F4 | `docstruct.visual_text` (em `pictures.py`), `docstruct.tables.{garble,text_rows,structured,ast}` (em `tables.py`/`content.py`/`output_schemas.py`), `vision_agent.py:collapse` |
| **C-11** | Core / SDK | F3-E: retirar `acessilia_sdk.operations.{formula,fusion,page_judge}` (mantendo aliases depreciados com data/critério de saída ou CLI por capacidade) e fechar `#982` | C-01..C-10, D-F3-5 | Zera operações documentais no Core SDK (G04) e atualiza matriz `#804` |

---

## 6. Critérios de aceitação observáveis (mapeados a `#804` MG-07 e `#735` G02–G09)

1. **Contratos e versionamento (G06):** cada capacidade nova/revisada tem manifesto em `capabilities/*.yaml`, schemas validados (`scripts/export_contract.py --check`, `additionalProperties: false`), registro nos 4 `providers-config*.yaml`, `docstruct` e versão da composição em `reported_versions()` / chave de cache (com teste unitário provando invalidação de cache ao alterar versão `docstruct`), e DTOs gerados no Core SDK.
2. **Equivalência diferencial sem mascarar regressões (G09):** suíte diferencial (`tests/differential/`) verde sem regenerar referências históricas; `test_delimited_formulas_deliver_what_0_3_36_did` verde em `conversions` e `no-conversion`; para `#992`, oráculo independente comprova corte do loop em `primary-only`, `secondary-only` e `both` sem cortar repetições legítimas presentes no outro provedor.
3. **Sem fallback local nem mascareamento de falhas/cancelamento (G02, ADR-0035, ADR-0040):** testes negativos em cada fatia comprovam que erro remoto, `ProviderOutputInvalidError`, `FusionCandidateBindingError` e `OperationCancelledError` **nunca** acionam algoritmo local do Docstruct nem fallback para VLM/provedor secundário.
4. **Identidade, idempotência, reuso e observação obsoleta (G08, PL-02):** para cada handler migrado, testes exercitam reentrega duplicada (sem duplicar efeito/progresso), observação obsoleta (elemento alterado entre envio e retorno é recusado sem mutação parcial), falha/interrupção e retomada de checkpoint, e reuso warm sem recomputação.
5. **Encolhimento verificável de guardas (G03, G04, G05):**
   - `tests/fixtures/docstruct_import_allowlist.json` encolhe explicitamente a cada PR entregue, sem nenhuma ampliação;
   - `LOCAL_METHODS` em `planning/toolbox_gate.py` zera todos os 11 métodos F2 e `inline-math-marker` (os 4 métodos com VLM via ADR-0012 têm status explícito conforme D-F3-4);
   - instalação isolada do Core SDK sem imports computacionais do Docstruct (`test_purity.py`) e da Toolbox sem `acessilia_core`/`acessilia_sdk` (`tests/unit/test_architecture.py`) verdes em CI.
6. **Evidência F3 para reconhecimento real (`#735` DN-06 / `#118`):** `math.recognize@2` distingue em testes HTTP reais `recognized`, `legitimate_absence` (HTTP 200 sem 502), `ProviderOutputInvalidError`, `ProviderUnavailableError` e `OperationCancelledError`, com `cache_hit` e `provider`/`provider_version` preservados até o Core.

---

## 7. Decisões de contrato público e arquitetura que exigem autorização do mantenedor

| ID | Decisão necessária | Opções concretas | Recomendação do Architect | O que bloqueia |
|---|---|---|---|---|
| **D-F2-1** | **Destino dos detectores locais em `detectors/layout.py`** (XY-cut, verse, line-numbers, tailjoin hoje rodam no bootstrap só para emitir obrigações e rodam de novo nos handlers). | **(A)** Chamar `document.structure.repair@1` (`dry_run=true` / `assess`) em um passo único no bootstrap, preservando cardinalidade exata do plano 2.4; **(B)** Adotar elegibilidade puramente estrutural como `ADR-0033` (`norm-fix`), alterando os handlers para tratar no-op como sucesso. | **Opção (A)** para 0.3.0 (preserva 100% os planos/oráculos 2.4 e evita explosão de chamadas remotas em documentos limpos); avaliar (B) só com medição real tipo ADR-0033. | C-04 (retirada de `detectors/layout.py` do allowlist). |
| **D-F2-2** | **Versionamento da correção de `#992`** em `document.fusion.candidate`. | **(A)** `document.fusion.candidate@1` mantendo schema, bumping `docstruct-fusion` para `1.1.0` + `composition: "fusion-candidate/1.1.0"` (invalida cache via `versions()`); **(B)** Publicar `document.fusion.candidate@2` (ou nova `strategy: "cross-provider-guard"`) para permitir negociação explícita via `#848`. | **Opção (B) via nova versão `@2` ou `strategy` explícita** se o Core precisar garantir comportamento corrigido sem aceitar silenciosamente uma Toolbox `1.0.0` antiga. | C-02 (`#992` e aposentadoria da fusão local). |
| **D-F2-3** | **Migrar ou aposentar `agreement-rule`** (`handlers/fusion.py:226-291`). | **(A)** Migrar como operação `agreement_route` em `document.fusion.compare@1` (paridade 2.4); **(B)** Aposentar sob a auditoria pré-migração (o handler nunca aplica o roteamento e escala qualquer divergência para `human-review`, e Dr.DocBench o mediu abaixo da fusão por blocos). | **Opção (B) (Aposentar)** se nenhum experimento 0.3.0 exigir `agreement-rule` ativo; caso contrário **(A)** tem custo marginal mínimo dentro de `document.fusion.compare@1`. | C-05 (escopo de `document.fusion.compare@1`). |
| **D-F2-4** | **Disposição dos 4 agentes órfãos Dr.DocBench e `table-specialist`** (`AdjudicationAgent`, `OrderAdjudicationAgent`, `PageLevelAgent`, `TableSpecialistAgent`, `NEVER_AVAILABLE_METHODS`). | **(A)** Remover do pacote `acessilia_core` (arquivando/movendo para `scripts/bench/` se ainda usados por benchmarks) e remover `table-specialist` do catálogo; **(B)** Manter congelados no Core fora da 0.3.0 (mantém entradas de allowlist abertas). | **Opção (A)** — único caminho compatível com `G03` (zero imports computacionais do Docstruct no Core) sem criar capacidades sem consumidor (`Toolbox #194`). | C-06 e fechamento de `G03` em `#735`. |
| **D-F2-5** | **Resolução de `Core #1106` D1** (ponto de referência de F1a e onde roda `route_pages` / `slides.py`). | Consolidar pré- vs pós-roteamento/layout entre `docs/architecture/bootstrap-facts-f1a.md` e Toolbox `#264`, e definir se `route_pages` migra junto com F1b/F2 ou fica fora de 0.3.0. | **Fixar pós-roteamento/pós-layout** (alinhado ao produtor `#264` e ao `rescue-omitted` RV-06) e registrar explicitamente a disposição de `slides.py`. | C-05 (RV-06 em `rescue-omitted`) e ativação pública de F1a. |
| **D-F3-1** | **Versionamento de `#980` Lote 2a (`Toolbox #280`)** em `math.convert`/`math.verbalize`. | **(A)** ~~Revisão compatível em `@1` com `math-speech >= 1.1.0` exigido via `#848` (`Requirement` por versão de provider);~~ **(B)** Publicar `math.convert@2` e `math.verbalize@2` (negociação pura por versão de capacidade) **com `@1` legacy passthrough mantido para compatibilidade**. | **Opção (B) — resultado mesclado:** publicar `math.convert@2` e `math.verbalize@2` com `@1` legacy passthrough; evita enviar LaTeX delimitado a uma Toolbox `1.0` antiga (HTTP 400) e garante compatibilidade. **Nota:** a letra "Opção B" neste documento corresponde à "Opção A" em `toolbox-280-math-contract-versioning.md`; ambas designam o mesmo resultado autorizado (publicar `@2` com `@1` legacy passthrough). | C-07 (`#280` e `#1112`) — **decidido e entregue**. |
| **D-F3-2** | **Versão pública do contrato de evidência de reconhecimento** (`#265`/`#279` + `#118`). | **(A)** Publicar `math.recognize@2` com `outcome: "recognized"|"legitimate_absence"`, candidatos ranqueados e proveniência (mantendo `@1` inalterada durante a transição); **(B)** Estender `artifact/latex@1` com campo opcional (não impede cliente legado de confundir lista vazia com erro, nem fecha `#118` em `docling-math` sem quebra). | **Opção (A)** (`math.recognize@2`), mantendo `@1` inalterada durante a transição; evita quebrar clientes existentes e dá a taxonomia exata para DN-06 (`#735`) e PL-02 (`#640`). | C-08 e qualificação assíncrona DN-06. |
| **D-F3-3** | **Granularidade da extensão de render e downscale/clip.** | **Decisão original:** manter a transformação coesa em `pdf.render` em vez de criar `image.downscale@1`. **Aplicação R2 aceita pelo mantenedor:** preservar `pdf.render@2`/`artifact/image@2`; introduzir `pdf.render@3` + `artifact/image@3` para os novos campos, em evolução aditiva versionada. | A aplicação versionada evita alterar o contrato estrito já publicado, mantém entrada raster/PDF e saída por referência; usa `shrink_to` para não colidir com o significado de saída de `scale`. | C-08 e G04 (`sdk/clients/pdf.py`). |
| **D-F3-4** | **Escopo 0.3.0 para chamadas VLM de `VisionAgent` e `DataAgent`** (`picture-description`, `formula-region-classifier`, `table-enrichment`, fallback de `formula-recognizer`). | **(A)** Em 0.3.0, migrar toda computação Docstruct para F3-C/F3-D e manter prompts/schemas/retries VLM no Core sob `ADR-0012` (conforme `#804` MG-01), reclassificando esses métodos de computacionais-Docstruct para VLM-gateway; **(B)** Extrair também novas capacidades VLM não-agênticas (`document.describe.image@1`, `document.classify.region@1`, `table.recognize@2` `#170`) já em 0.3.0. | **Opção (A) para 0.3.0** (fiel ao texto explícito de `#804` MG-01 e evita duplicar o trabalho ainda proposto de `Toolbox #170` e `ADR-0030`); planejar **(B)** na evolução de `#170`/0.4.0. | C-10 e critério de zeragem de `LOCAL_METHODS`. |
| **D-F3-5** | **Destino das 3 operações do SDK e subcomandos CLI (`formula`, `judge`, `fusion`)**. | **(A)** Aposentar composições computacionais no Core SDK (`acessilia-core-sdk` sem `operations/`); manter `acessilia-sdk` como alias depreciado sobre capacidades publicadas com política de saída (G04), sem criar capacidade composta redundante para `page_judge`; **(B)** Criar capacidades compostas server-side `math.formula_chain@1` e `document.judge_page_chain@1` na Toolbox para a CLI. | **Opção (A)** — não há consumidor externo comprovado para novas cadeias compostas; Core já chama as capacidades atômicas planejadas; atende G04 sem inflar o catálogo. | C-11 e G04 (`#639` / `#735`). |
| **D-F3-6** | **Lote 3 de `#980` (`variables` / `mark_implicit_products`) e `ADR-0036`.** | **(A)** Manter `formula_conversions.py` (`ADR-0036` Accepted) intacto em 0.3.0 até F4 (`Toolbox #256`) definir o enriquecimento canônico; **(B)** Emendar `ADR-0036` e adicionar `variables` a `math.convert`/`math.verbalize` já em F3. | **Opção (A)** em 0.3.0 — evita violar ADR aceita ou criar RPC artificial de varredura documental enquanto `canonical_builder.py` ainda reside no Core. | Escopo de F3 vs F4 e `ADR-0036`. |

---

## 8. Riscos materiais e mitigações

| Severidade | Risco material | Evidência / Mecanismo | Mitigação obrigatória |
|---|---|---|---|
| **P1 (Alto)** | **Aposentadoria falsa por divergência de ponto de referência (F1a `#1106` D1 × F2 RV-06)** | `rescue-omitted` re-deriva `heading-hierarchy-gap` pós-splice; se F1a fixar pré-roteamento enquanto Toolbox `#264` calcula pós-roteamento, ou se `rescue` continuar chamando `find_heading_gaps` localmente, G02/G03 falham ou projetam alvos pendentes. | Resolver `#1106` D1 antes de C-05; usar `document.structure.repair@1` (`detect_heading_gaps`) ou capacidade F1a correlacionada no pós-splice. |
| **P1 (Alto)** | **Paridade cega com defeito conhecido (`#992`) ou regressão canônica em `no-conversion` (`#980`)** | `document.fusion.candidate@1` herda a guarda autorreferencial de `docstruct 0.6.0` (MG-07 inv. 8); remover `bare_latex` de `canonical_builder.py`/`obligations.py` antes de F4 quebra `test_delimited_formulas_deliver_what_0_3_36_did[no-conversion]`. | Exigir oráculo independente para `#992` em C-02 antes de retirar fusão local; preservar `bare_latex` em `obligations.py` e `canonical_builder.py` até F4 assumir o caminho `no-conversion`. |
| **P1 (Alto)** | **Vazamento de cancelamento para fallback VLM ou degradação silenciosa (`#1082`)** | O risco histórico foi resolvido pelo PR #1134, que fechou #1082; o gate continua relevante para qualquer novo handler remoto. | Preservar cancelamento terminal e testes correspondentes nos novos handlers; não manter #1082 como pré-requisito aberto. |
| **P1 (Alto)** | **Desalinhamento cliente novo ↔ Toolbox antiga (`#848`)** | Enviar LaTeX delimitado ou operadores espaçados (`#546`) para `math-speech 1.0` gera HTTP 400 (`invalid_latex`) ou fala corrompida silenciosa; idem para novos parâmetros de `pdf.render@3` ou `#992`. | Gate 1 estrito: vincular versão de capacidade/provider via `#848` (D-F2-2, D-F3-1, D-F3-2) com falha explícita (fail-closed) contra Toolbox incompatível. |
| **P2 (Médio)** | **Conflito de adaptadores compartilhados entre F3 e F4 (`payload.py`, `formula_conversions.py`, `canonical_builder.py`)** | `payload.py` já está perto do teto de 900 linhas (`#995`) e concentra `visual_text`, `formula_conversions` e projeção canônica. Edições paralelas de F3 e F4 geram conflito semântico e dupla normalização. | Congelar refatorações em `payload.py`/`canonical_builder.py` até acordo explícito F3×F4 com dono único de integração; manter `document.visual.context@1` consumível por ambos. |
| **P2 (Médio)** | **Explosão de latência/chamadas em F2 (detectores + handlers por página/bloco)** | Chamar RPC por bloco em `line-number-extractor`, `verse-chunker` ou `unicode-repair`, ou chamar 4 detectores por página no bootstrap, multiplicaria chamadas HTTP/serialização (MG-07 / `#950`). | Agrupar em lotes por documento/página (`document.text.repair_unicode@1`, `document.structure.repair@1`, `document.fusion.compare@1`) e medir chamadas/bytes/latência em planos reais de detectores antes de declarar conclusão (Gate 7 de `toolbox-runtime-placement.md`). |
| **P2 (Médio)** | **Defasagem de versão pinada do `acessilia-docstruct` (`0.6.0` na Toolbox vs `0.6.1+` no Core; `0.6.2` exigido para `#992`/`#998`)** | Hoje os módulos F2/F3 são idênticos entre `0.6.0` e `0.6.1`, mas `#992` e `#998` exigirão `docstruct >= 0.6.2`. A correção de `bare_latex` em equações em `0.6.2` altera o comportamento; Toolbox pin permanece em `0.6.0` (rastreado por **Toolbox #285**). Se a Toolbox não incluir a versão de `docstruct` em `reported_versions()` e chave de cache em cada novo provider, caches antigos (Valkey) servirão saídas pré-correção. | Exigir `docstruct` em `reported_versions()` + teste de invalidação de cache (como PR `#277`) em todo novo provider `docstruct-*` e em `math-speech` (`#280`); alinhar pin via `#285` antes de C-02. |
| **P2 (Médio)** | **Dupla aplicação de passes não idempotentes em retry/resume** | `bare_latex("$$$a$$$")` remove 1 par por chamada; `verse-chunker`, `tailjoin` e `rescue-omitted` alteram IDs e contagens de elementos; `negation_overlay` altera o texto do host. | Vincular cada chamada ao `input_fingerprint` original e `content_revision(element)` (como `handlers/text_normalization.py`); preservar `overlay_already_resolved` e `record_structural_remap` (`#843`) para idempotência lógica em retomada. |

---

## 9. Atualização de status — 2026-12-08

**O que mudou neste ciclo (alinhamento à realidade mesclada):**

1. **Cabeçalho e baseline:** mantidos os SHAs inspecionados; adicionada nota explícita de que o pin da Toolbox permanece em `docstruct 0.6.0` e que `0.6.2` (correção de `bare_latex` em equações) é rastreado por **Toolbox #285**.
2. **Tabela "Estado já mesclado" (seção 0):**
   - `#980` Lote 1 (`Core #1111`), Lote 2a (`Toolbox #280`) e Lote 2b (`Core #1112`/`#1126`) marcados como **mesclados**.
   - F1b wiring: **C-01 entregue** via `Core #1122`.
   - F2-A fase 1: **entregue** via `Toolbox #284` (commit `8d77f359`); fase 2 em voo (`#1118`).
   - PRs de follow-up abertos referenciados: `#1128` (F4 MathEnricher), `#285` (docstruct pin), `#1118` (fase 2 F2-A), `#1082`, `#1106`, `#982`, `#992`; `math.recognize` permanece em versão 1.
3. **Tabela de capacidades (seção 1):**
   - F2-0: C-01 wiring mesclado (`#1122`).
   - F2-A: status "fase 1 mesclada (#284), fase 2 em voo (#1118)".
   - F3-A: capacidade renomeada para `math.convert@2` / `math.verbalize@2` com `@1` legacy passthrough; status "Revisão entregue — Lotes 2a/2b mesclados".
4. **Mermaid e sequenciamento (seção 4):** nós D1 e D6 marcados ✅ ENTREGUE; F2-A anotado com fase 1 ✅ e fase 2 em voo.
5. **Entregáveis (seção 5):**
   - **C-01**: marcado ENTREGUE (`#1122`).
   - **C-03**: marcado FASE 1 ENTREGUE (`#284` / `8d77f359`), fase 2 em voo (`#1118`).
   - **C-07**: marcado ENTREGUE (Lotes 1, 2a, 2b mesclados).
6. **Contratos F3-A (seção 2.5):** reescrito para refletir o resultado mesclado **Opção B** — `math.convert@2` e `math.verbalize@2` publicados com `@1` legacy passthrough, não revisão `@1` com requisito de versão mínima de provider.
7. **Decisão D-F3-1 (seção 7):** opção A riscada, opção B marcada como **decidida e entregue** com `@1` legacy passthrough. **Nota:** "Opção B" neste documento = "Opção A" em `toolbox-280-math-contract-versioning.md`; ambas designam o mesmo resultado autorizado (publicar `@2` com `@1` legacy passthrough).
8. **Risco P2 "Defasagem de pin docstruct" (seção 8):** reescrito para refletir que `0.6.2` muda `bare_latex`, pin continua em `0.6.0`, rastreado por `#285`.
9. **Todas as afirmações que apresentavam trabalho já mesclado como futuro** foram convertidas para tempo passado / status entregue (ex.: "vai executar" → "executou / mesclou"; "preparou o consumidor" → "ligou o consumidor via #1122").

**Links de referência:**
- Core `#1111` (Lote 1), `#1112`/`#1126` (Lote 2b), `#1122` (C-01), `#1127` (AR-01 bare_latex equation wrapper, docstruct 0.6.2), `#1128` (F4 MathEnricher), `#1082`, `#1106`, `#982`, `#992`.
- Toolbox `#280` (Lote 2a), `#284` (F2-A fase 1, `8d77f359`), `#285` (docstruct pin alignment), `#1118` (F2-A fase 2 em voo), `#118`, `#170`, `#265`, `#279`.

**Decisões arquiteturais (D-F2-1 a D-F2-5, D-F3-1 a D-F3-6):** **inalteradas** — nenhuma decisão foi alterada, inventada ou renumerada.
**Entregáveis (C-01 a C-11):** **não renumerados** — apenas status atualizados.

## 10. Revisão R2, revalidação e substituição

Esta revisão R2 substitui a revisão documental R1 submetida no PR #1149, que foi fechado sem merge. O material foi novamente verificado contra `A11yDevs/acessilia` `develop` em `ffd41d16c6c64a17fc577ea46f0311cad1a3cb8a` (inclui o merge da #1144) e `A11yDevs/acessilia-toolbox` `develop` em `a0481dd4d0acad240ae9aa617b694326660a052a`. Os SHAs de autoria de 2026-12-08 permanecem apenas snapshots históricos.

A aplicação R2 preserva `pdf.render@2` e `artifact/image@2` como publicados. Como o novo resultado precisa expressar estado de aplicação e binding sem alterar o schema estrito existente, a escolha concreta é `pdf.render@3` + `artifact/image@3`: schema aditivo que mantém os campos `image@2`, as entradas PDF/PNG/JPEG e o transporte por referência, e acrescenta os campos de execução definidos no addendum. `shrink_to` evita colidir com o `scale` de saída. Para `math.recognize@2`, a imagem é referenciada por artefato, Rapid Latex OCR é selecionado por chave Core versionada, e os modos e outcomes pertencem às camadas que os observam.

A seção 2.6 substitui as antigas formulações inline/PDF-only e corrige os pontos de compatibilidade; o addendum R2 traz schemas, DTOs, seleção de provider e sequência de PRs. A ratificação solicitada foi para a revisão exata publicada no PR #1150.

## 11. Revisão R3 — esclarecimentos e adições de contrato

R3 substitui a revisão R2 do PR #1150. A base Core é o commit integrado `853963bd8453ce9d34a1557e268dc52f0406855e`; a seção 2.6 esclarece a escala de `shrink_to` e `clip_min_side` e registra a forma de `clip_used`. A definição do algoritmo `best_effort`, da fronteira de `unusable_clip` e do limite de 32 MiB com erro 413 acrescenta semântica material ao contrato e é submetida à ratificação humana desta revisão exata. Não há mudanças adicionais de contrato nesta R3.


## 12. Revisão R4 — correção factual de cancelamento

R4 substitui a R3 ratificada do PR #1151, integrada no commit `8ea0b30aac904670cf65994c709f8c92f6245702`. O addendum corrige nas seções 3, 4 e 5 o status de `OperationCancelledError` de HTTP 499 para HTTP 409 `operation_cancelled`, conforme o contrato publicado e AEP-0001. A correção não altera `pdf.render@3` nem as decisões Q1–Q3.

Separadamente, a taxonomia de erros já existente nesta proposta (Seção 0) ainda contém `OperationCancelledError` 499 referenciado a `#1003`; não foi alterada nesta R4, pois exige reconciliação material independente. A revisão exata R4 é submetida à ratificação humana.
