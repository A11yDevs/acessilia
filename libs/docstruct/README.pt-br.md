# acessilia-docstruct

Núcleo puro de processamento estrutural de documentos do Acessilia.

> Também disponível em **inglês (EUA)**: [English version](README.md) — versão autoritativa.

## Princípios

- **Algoritmos puros**: sem rede, arquivos do consumidor, subprocess, settings, logger ou i18n dinâmico. O accessor de schema lê apenas seu recurso fixo empacotado (ADR 0023). Zero dependências de runtime (`dependencies = []`); motores de validação são injetados.
- **Direção única de dependência**: `backend → docstruct` ou `acessilia-toolbox → docstruct`. A lib nunca importa de `backend/` ou `acessilia_toolbox/`.
- **i18n = msgids**: funções que produzem mensagens retornam `(msgid, args)`; o consumidor traduz.
- **IDs determinísticos ou injetados**: nada de `uuid4` dentro da lib.

## API pública

A tabela lista os **destaques** de cada módulo, e não o `__all__` completo: os
nomes que quem lê provavelmente precisa, não todos os nomes exportados. Uma
**lista de símbolos** é a sequência inicial de nomes entre crases, separados por
vírgulas, no começo de uma célula ou de um grupo separado por `;`; a prosa ao
redor é descritiva. Todo nome não qualificado em uma lista de símbolos é
exportado pelo módulo da primeira coluna, e um nome de outro módulo nessa lista
é escrito com o caminho completo do módulo (por exemplo
`docstruct.text.paragraphs.PAGE_HEADING`). Para um módulo que antecede o
`__all__`, seu namespace público, excluindo módulos e importações de
infraestrutura, é a lista de exportações. A linha de compatibilidade legada é
verificada contra os módulos que ela nomeia. `tests/test_docstruct_readme_sync.py`
guarda essas regras, além de toda referência `docstruct.*` em uma linha, para
que uma linha não mantenha um nome que o módulo deixou de exportar.

| Módulo | Símbolos |
|---|---|
| `docstruct.types` | `BBox`, `CanonicalBlock`, `Region`, `BlockPairing`, `OrientationResult`, `DocumentIdFactory`, `BlockIdFactory` — os dois hooks de `id_factory` injetados: `DocumentIdFactory` não recebe argumentos, `BlockIdFactory` recebe o índice do bloco |
| Exports legados de compatibilidade em `docstruct.types` e `docstruct` | `CanonicalDocument`, `CanonicalSection` — descontinuados desde 0.5.3; mantidos com comportamento inalterado (veja migração abaixo) |
| `docstruct.geometry` | `content_fingerprint`, `overlaps_clean`, `merge_bboxes`, `union`, `intersection_area` |
| `docstruct.geometry.boxes` | `OrientedBox`, `PageBox`, `is_bottom_left`, `downward_edges`, `best_effort_clip`, `holds_point`, `boxes_overlap`, `union_area`, `expand_box`, `spans_horizontally`, `boxes_side_by_side`, `box_distance`, `box_contains_center` — caixas que mantêm a origem de coordenadas (`TOPLEFT`, `BOTTOMLEFT`, `UNKNOWN`), com conversões e auxiliares espaciais `OrientedBox.top_left(height)` valida caixas finitas com área positiva em uma referência comum, sem adivinhar origens UNKNOWN; BOTTOMLEFT exige altura de página finita e positiva. |
| `docstruct.placeholders` | `is_unstructured_page_placeholder`, `UNSTRUCTURED_PAGE_LABEL`, `UNSTRUCTURED_PAGE_FLAG` — o elemento substituto de uma página extraída sem estrutura; `is_placeholder_text`, `is_ocr_noise`, `has_meaningful_text`, `is_placeholder_visual`, `is_mostly_visual` — qual texto extraído conta como conteúdo |
| `docstruct.visual_text` | `VisualTextRole`, `TextOwnership`, `PictureTextContext`, `MAX_CONTEXT_ITEM_CHARS`, `MAX_CONTEXT_TOTAL_CHARS`, `MAX_CONTEXT_ITEMS`, `SCENE_TEXT_TRANSCRIBED_SHARE`, `analyze_visual_text_ownership`, `collect_picture_context`, `bound_surrounding_items`, `deduplicate_picture_description`, `scene_text_residue`, `is_scene_text_covered`, `is_scene_text_fragment`, `is_scene_text_garbage`, `is_document_artifact`, `is_document_page_picture`, `is_scene_artifact`, `is_confirmed_logo_description`, `is_prose_sentence`, `is_caption_text` — propriedade semântica de texto associado a regiões visuais; o texto de cena fica com a sua imagem (o que a descrição não transmite vai no texto alternativo, nunca como bloco do documento); distinção entre página de documento e cena pela natureza do artefato; contexto textual limitado ao redor de imagens; e deduplicação conservadora (#398, #653) |
| `docstruct.data_uri` | `decode_data_uri` — os bytes de uma imagem embutida como URI `data:` em base64, para os tipos de mídia e o tamanho que quem chama aceita; uma URL remota nunca é buscada |
| `docstruct.blocks.callouts` | `dedupe_callout_titles` — um callout dividido em vários blocos mantém o título só no primeiro bloco; `callout_titles` — o título de cada callout, lido do seu elemento de título |
| `docstruct.regions.grouping` | `find_callout_groups`, `CalloutItem`, `CalloutGroup`, `CalloutGroupingOptions` — grupos por página em ordem de leitura, sem unir elementos; títulos vêm de `known_titles`, limites geométricos e de títulos são configuráveis, listas exigem título forte e grupos do provedor são preservados (Toolbox #72) Opções não finitas são rejeitadas; caixas inválidas não fornecem geometria de agrupamento. |
| `docstruct.regions.letterhead` | `letterhead_groups`, `is_beside`, `is_logo_sized`, `PlacedItem` — um logo e as linhas de cabeçalho de página ao lado dele, agrupados por página (dois logos só se juntam por uma linha compartilhada) |
| `docstruct.blocks.lists` | `list_start`, `list_numbering`, `marker_numbering`, `item_label` — numeração de listas; `recover_empty_lettered_list_items` — itens `a) b)` vazios preenchidos a partir de um parágrafo vizinho; `merge_list_blocks` — itens seguidos de uma mesma lista de origem viram uma lista só |
| `docstruct.geometry.reading_order` | `refine_reading_order` — refinamento de ordem de leitura sensível a colunas com isolamento de marginais e particionamento em 2/3 colunas; `order_reading_items`, `ReadingItem`, `reading_role` — a ordem de leitura do processing manifest (grupos primeiro, cabeçalhos e rodapés isolados, 2–3 colunas entre banners de largura total), sobre caixas que mantêm a origem |
| `docstruct.manifest` | `StructuredDocument`, `DocumentElement`, `PageDescriptor`, `Provenance`, `BoundingBox`, `field_specs`, `validate_structured_document`, adaptadores de payload — a parte documental do processing manifest: tipos e invariantes normativos contra os quais os schemas de wire são verificados |
| `docstruct.manifest_cases` | `example_document`, `BROKEN`, `SUPPORTED`, `document_findings` — os casos de contrato compartilhados da parte de documento do manifesto: um exemplo válido, alterações que quebram uma regra cada e alterações que precisam continuar válidas, que o core e o SDK rodam contra os seus próprios modelos (a Toolbox os adota quando fixar a 0.5.5) |
| `docstruct.policy` | `FusionPolicy` (+ presets: `drbench_v12`, `drbench_v13`) |
| `docstruct.fusion` | `merge_blocks`, `block_to_diff`, `DiffBlock`, `ProviderBlocks`, `quality`, `is_junk`, `is_legitimate_text`, `MIN_LEGITIMATE_QUALITY`, `skeleton_reading_order`, `DEFAULT_MIN_SKELETON_MATCH`, `fuse_extraction_payloads`, `normalize_element_ids`, `route_pages`, `apply_page_routes`, `PageRouteResult` |
| `docstruct.fusion.payload` | `fuse_extraction_payloads`, `normalize_element_ids`, `route_pages`, `apply_page_routes`, `PageRouteResult`, `element_to_canonical_block`, `group_payload_by_page`, `page_similarity`, `structure_signature`, `page_content_signature`, `page_scales`, `scaled_box`, `adopt_elements`, `TEXT_KINDS`, `STRUCTURAL_TYPES` — fusão pura de payloads multi-provider e roteamento determinístico por página (acelerador opcional `rapidfuzz` com fallback em Python puro); `route_pages` devolve `page_evidence` anotada, enquanto `apply_page_routes` mantém a tupla histórica `(payload, replaced)` e não anota a lista do chamador; `route_pages` também dá aos elementos primários sem id utilizável um id determinístico e por página, `element-p{page}-{position}`; `normalize_element_ids` expõe a mesma normalização de ids para payloads que o roteamento nunca toca (#679) |
| `docstruct.fusion.noise` | `decor_role`, `split_decor` — mobiliário de página dos blocos extraídos; `element_role` — o papel de um elemento do documento, pelos metadados ou pelo tipo; `is_legitimate_text`, `MIN_LEGITIMATE_QUALITY` — texto legítimo vs resíduo de OCR; `is_decorated_page_number`, `is_bare_page_number`, `is_page_number_in_margin`, `select_page_numbers`, `PAGE_NUMBER_MARGIN`, `PAGE_NUMBER_MAX_LEN` — quais números são números de página, regras compartilhadas com o payload do core |
| `docstruct.fusion.skeleton` | `skeleton_reading_order`, `DEFAULT_MIN_SKELETON_MATCH` — reconstrução de ordem de leitura a partir de posições pareadas num esqueleto de referência |
| `docstruct.fusion.xycut` | `xycut_order`, `count_columns`, `column_balance`, `reorder` — ordem de leitura XY-cut opcional (`FusionPolicy.order_xycut`) |
| `docstruct.fusion.verse` | `record_like`, `verse_lines`, `chunk_verse`, `split_box_rows`, `verse_blocks` |
| `docstruct.fusion.line_numbers` | `line_number_chain`, `extract_line_numbers` |
| `docstruct.fusion.flood` | `flood_guard` |
| `docstruct.fusion.tailjoin` | `is_page_number`, `join_tail`, `page_number_position`, `tailjoin3`, `FurnitureBlock` — `page_number_position` lê `DiffBlock`s ou qualquer visão somente leitura de `role`, `md` e `box`, como o payload do core |
| `docstruct.fusion.similarity` | `area`, `iou`, `sim`, `ordered_box`, `pair_block`, `swallows`, `is_duplicate` — sobreposição de caixas e semelhança de texto entre blocos, e qual bloco candidato forma par com um bloco |
| `docstruct.fusion.repetition` | `collapse`, `guard_page`, `is_blank_page`, `strip_comment` |
| `docstruct.fusion.page_select` | `fuse`, `select_by_agreement`, `swap_low_agreement_pages`, `ratio` |
| `docstruct.fusion.judge` | `debias`, `decide_pair`, `p2_from_logprobs`, `should_judge` |
| `docstruct.fusion.adjudication` | `decide_v0`, `decide_v1`, `decide`, `filter_decision` |
| `docstruct.fusion.oracle` | `oracle_page`, `best_score`, `summarize` |
| `docstruct.fusion.hf_end` | `move_hf_to_end`, `move_body_hf_to_tail` |
| `docstruct.fusion.table_specialist` | `extract_table`, `norm_table`, `select_table`, `select_greedy` |
| `docstruct.text.negation_overlay` | `negates`, `is_detached_overlay`, `compose_negation`, `locate_in_text`, `locate_in_grid`, `table_grid`, `compose_in_text`, `compose_in_grid` — devolve uma barra de negação solta (U+0338) à relação que ela nega, só quando a escolha não é ambígua |
| `docstruct.text.inline_math` | `detect_inline_math`, `detect_inline_math_by_page`, `span_lines_on_page`, `top_left_box`, `assign_runs_to_cells`, `splice_inline_math` — matemática inline encontrada na camada de texto de um PDF pelas fontes e linhas de base (ADR 0011), localizada nas caixas de um elemento página a página e escrita no seu texto como `$…$` |
| `docstruct.text.named_operators` | `normalize_named_operators`, `speak_named_operators` — um operador nomeado reconhecido mantém um único identificador no MathML (`\operatorname{D o m}` → `\operatorname{Dom}`) e a sua forma falada em pt-BR (`\mathop{\text{domínio}}`), para ser aplicado, não lido como produto de letras (#546) |
| `docstruct.text.latex` | `bare_latex`, `ensure_math_delimiters`, `has_latex_markup`, `latex_text_agreement`, `strip_latex_delimiters`, `normalize_latex`, `wrap_latex` — normalização canônica e padronização de fórmulas LaTeX; `ranked_latex_candidates` — os candidatos de um reconhecedor, sem delimitadores, por confiança decrescente |
| `docstruct.text.equations` | `split_equation_number`, `preserve_equation_number`, `equation_number`, `numbered_latex`, `numbered_speech` — rótulos de equações em destaque guardados em `metadata.equation_number` e restaurados por cada exportador |
| `docstruct.text.normalize` | `norm` — limpezas determinísticas de texto |
| `docstruct.text.norm_fix` | `norm_fix` — reparos pós-normalização |
| `docstruct.adapters.mineru` | `clean_mineru_text`, `format_mineru_block_text`, `extract_mineru_blocks` — parsing de `middle_json` do MinerU, espaçamento, de-hifenização e formatação de fórmulas/tabelas |
| `docstruct.tables.ast` | `TABLE_SECTIONS`, `table_ast_from_rows`, `table_ast_from_docling_grid`, `analyze_table_complexity`, `raw_rows_from_table_ast`, `table_ast_column_count`, `TableAST`, `TableComplexityMetrics`, `TableASTError` |
| `docstruct.tables.structured` | `StructuredTableCell`, `rows_look_like_placeholder`, `table_ast_has_structured_content`, `normalize_strict_table_ast`, `table_ast_from_structured_rows` — validação estrita de `table_ast` em metadados, verificação de placeholder e construção canônica de `table_ast` a partir de linhas estruturadas; `table_ast_has_structured_content` exige pelo menos uma célula não vazia, então uma grade toda vazia é lida de novo |
| `docstruct.tables.text_rows` | `rows_from_visual_table_text`, `rows_from_pipe_table`, `rows_from_delimited_lines`, `looks_like_markdown_separator`, `score_rows` — linhas de uma tabela lidas do seu texto simples (barras, tabs, `;` ou `,`) |
| `docstruct.text` | `sanitize_text`, `merge_broken_paragraphs`, `normalize_code_text`, `classify_text_block`; `docstruct.text.paragraphs.PAGE_HEADING` — o cabeçalho de página que `merge_broken_paragraphs` nunca atravessa |
| `docstruct.sections` | `HeadingGap`, `find_heading_gaps`, `repair_heading_levels`, `explicit_section_title`, `section_body_blocks`, `section_title_alias` — detecção/reparo de lacunas na hierarquia de títulos e auxiliares legados de seção |
| `docstruct.imaging.headers` | `image_dimensions` — dimensões de cabeçalho PNG/JPEG a partir de bytes puros (apenas `struct` da biblioteca padrão, sem PIL/cv2) |
| `docstruct.imaging.policy` | `upscale_factor`, `decide_orientation` (sem PIL/cv2) |
| `docstruct.evaluation.holdout` | `partition`, `score`, `evaluate_candidate` |
| `docstruct.evaluation.metrics` | `text_ed`, `reading_order_score`, `teds_score`, `cdm_score`, `overall_score`, `PageScores` — métricas locais de parsing de documentos |
| `docstruct.evaluation.markdown` | `score_markdown_page` — uma página de markdown predito contra o ground truth |
| `docstruct.export.markdown` | `document_to_markdown`, `render_table`, `bare_latex` (de `docstruct.text.latex`) — documento canônico → markdown de benchmark (tabelas HTML, matemática `$$`) |
| `docstruct.export.page_text` | `blocks_text`, `pages_text` — o texto simples do payload PDDL, página a página (quem chama dá o texto de uma imagem sem descrição) |
| `docstruct.export.walk` | `walk`, `Visitor`, `SectionContext`, `BlockContext`, `BLOCK_TYPES`, aliases de tipos de callback — travessia ordenada de seções com seleção e renderização definidas pelo consumidor |
| `docstruct.export.formats` | `FormatSpec`, `Execution` — identidade imutável de formato; sem catálogo, renderização ou I/O; consumidores definem entrega e execução (ADR 0025) |
| `docstruct.profiles` | `OUTPUT_PROFILES`, `filter_blocks_for_profile`, `normalize_profile` |
| `docstruct.schemas` | `accessible_document_schema` — um dicionário novo do JSON Schema de documento acessível empacotado |
| `docstruct.validation` | `validate_canonical_document`, `validate_output_text`, `Finding`; `validate_against_schema`, `SchemaValidator` — validação de schema optativa com motor injetado |

Módulos planejados (fases 2–3): `blocks/`, `regions/`, `tables/`, `math/`, `render/`, `validation.py`.

## Módulos

### Dataclasses canônicas legadas (descontinuadas desde 0.5.3)

`CanonicalDocument` e `CanonicalSection` continuam importáveis por
`docstruct.types` e pela raiz do pacote `docstruct`. Docstrings e atributos
informativos de classe `__deprecated__` marcam a descontinuação; imports e
construção continuam silenciosos. Construtores, campos, defaults, `blocks()`,
saída de `asdict` e pickles mantêm seu comportamento. A linha 0.5.x preserva
ambos os nomes; remoção exige decisão separada de versão incompatível e migração
de consumidores ([ADR 0024](../../docs/adr/0024-legacy-canonical-type-deprecation.pt-br.md)).

Código novo constrói a árvore canônica serializada como dicionários:

```python
from docstruct.canonical import build_canonical_document
from docstruct.schemas import accessible_document_schema

document = build_canonical_document("# Title\n\nBody.\n\n## Child\n\nChild text.")
schema = accessible_document_schema()
child = document["sections"][0]["children"][0]
```

O schema empacotado define essa árvore. As dataclasses legadas omitem os campos
de schema/id/idioma do documento e filhos de seção; convertê-las com `asdict`
não produz um documento canônico conforme ao schema. Na migração, construa a
partir do texto original ou payload estruturado. `CanonicalBlock`, `BBox` e os
demais objetos de valor dos algoritmos continuam ativos.

### Schema canônico (`docstruct.schemas`, `docstruct.validation`)

Adicionado na 0.5.2 para a [#371, E1.2a](https://github.com/A11yDevs/acessilia/issues/371)
([ADR 0023](../../docs/adr/0023-packaged-canonical-schema.pt-br.md)). O schema
normativo é `src/docstruct/schemas/accessible_document.schema.json`, incluído no
wheel instalado. Bytes, draft e identificador permanecem iguais. O arquivo da
raiz `schemas/accessible_document.schema.json` é uma cópia gerada de compatibilidade.

```python
from jsonschema import validate  # instalado pelo consumidor; só dev aqui
from docstruct.schemas import accessible_document_schema
from docstruct.validation import validate_against_schema

schema = accessible_document_schema()  # independe do diretório de trabalho
validate_against_schema(document, validate)
```

O callable injetado recebe `(document, schema)`, retorna `None` no sucesso e
lança exceção na falha. Exceções são propagadas sem alteração; outros retornos
causam `TypeError`, evitando descartar falhas booleanas ou iteradores de erros.
O documento original é repassado e deve ser tratado como somente leitura. Cada
chamada carrega um novo dicionário de schema, impedindo que uma mutação contamine
leituras posteriores. A docstruct não importa motor de validação em runtime.

Regenerar/conferir a cópia da raiz no ambiente travado do repositório:

```bash
uv run python scripts/sync_accessible_document_schema.py
uv run python scripts/sync_accessible_document_schema.py --check
```

O core verifica a paridade da cópia e saídas do builder, incluindo filhos. A CI
também valida o schema do wheel instalado fora do checkout. O Core 0.2.0 usa
essa API no gate estrito, com motor injetado (E1.2b,
[ADR 0026](../../docs/adr/0026-strict-canonical-export-gate.pt-br.md)).
Serializadores puros mantêm fallback e snapshots dos exports inalterados.

**Exclusão documentada: `block.children`** ([#1106](https://github.com/A11yDevs/acessilia/issues/1106),
D2; decisão do mantenedor de 2026-12-23, registrada em
[#1237](https://github.com/A11yDevs/acessilia/pull/1237)).

- **O que não é verificado:** o schema declara o `children` de um bloco como um
  array sem restrição sobre os itens, então o gate de exportação aceita qualquer
  valor ali. Passar no gate não é evidência de que os blocos aninhados são válidos.
- **Alcance:** somente este campo. O `children` de uma seção é validado como seções.
- **Motivo:** restringir os itens agora poderia recusar documentos que hoje são
  exportados.
- **Condição de saída:** a versão 0.4.0 restringe os itens, com um plano de
  compatibilidade. A versão 0.3.0 só documenta a exclusão; o schema não muda.

### Walker de exportação (`docstruct.export.walk`)

Adicionado na 0.5.1 para a [#371, E1.6](https://github.com/A11yDevs/acessilia/issues/371).
TXT, HTML, AST Pandoc e Markdown agora usam este walker em produção (E1.7), após
a revisão do contrato no PR #570
([ADR 0022](../../docs/adr/0022-export-walker-contract.pt-br.md)). APIs e saídas
dos exportadores existentes permanecem iguais. Cada formato registra seus onze
callbacks e fallback explícito, reutilizando helpers quando as políticas coincidem.

| Serializador | Seleção preservada na E1.7 |
|---|---|
| TXT | Primeiro título legado omitido; filtro atual de perfil; rótulos de fórmula personalizados aplicam-se apenas na profundidade raiz, como antes |
| HTML | Primeiro título legado omitido; filtro global de perfil/links entre coleta e renderização; sumário, numeração de tabelas e alocação de IDs locais a cada documento |
| AST Pandoc | Primeiro título legado omitido; sem filtro de perfil no serializador; comportamento por destino DOCX e PDF/UA preservado |
| Markdown | Todo heading cujo texto sem espaços nas pontas coincide com o título da seção é omitido; sem filtro de perfil |

Os helpers existentes de seção/bloco usados pelos adaptadores do core delegam
aos mesmos visitors. A biblioteca instalada continua pura, sem dependências de
runtime.

```python
from docstruct.export.walk import Visitor, walk

visitor = Visitor[str](
    default=lambda block, ctx: block.get("text", ""),
    enter_section=lambda ctx: ctx.data.get("title") or None,
)
parts = list(walk(document, visitor, select=lambda block, ctx: not ctx.is_legacy_title))
```

`walk(document, visitor, select=None)` visita cada seção sob demanda, na ordem de
entrada: hook de entrada, blocos selecionados, filhos, hook de saída. Metadados
do documento ficam com quem chama. A seleção padrão inclui todos os blocos,
inclusive títulos legados; nunca poda filhos nem suprime hooks de seção. Não
aplica políticas de perfil, validação ou rótulos.

`Visitor` exige um fallback `default` chamável e aceita callbacks opcionais com
os nomes dos onze `BLOCK_TYPES`, além de `enter_section` e `leave_section`.
Tipos desconhecidos e callbacks ausentes usam `default`. Callbacks de bloco
recebem `(block, BlockContext)`; hooks de seção recebem `SectionContext`. Cada
callback emite um valor, ou `None` para não emitir nada; strings e listas vazias
e outros valores falsos são preservados. Quem chama agrega os resultados.
Exceções do consumidor são propagadas.

Os contextos expõem o mapping original da seção, `path` de índices de irmãos
iniciados em zero, `depth` relativo à raiz (raiz = 0) e `index` original do bloco,
antes do filtro. `legacy_title`, `title_alias` e `is_legacy_title` consultam sob
demanda os helpers de seção existentes; não são regras automáticas de omissão.
Os campos dos contextos são congelados, mas os mappings são compartilhados:
callbacks e seletores devem tratá-los como somente leitura. O walker não copia
nem modifica o documento.

### Normalização de LaTeX (`docstruct.text.latex`)

Rotinas canônicas para padronização e higienização de fórmulas matemáticas:
- `strip_latex_delimiters(text)`: Remove delimitadores inline (`$...$`, `\(...\)`) e display (`$$...$$`, `\[...\]`).
- `normalize_latex(text)`: Converte caracteres Unicode em seus equivalentes ASCII (e.g., letras gregas, expoentes, operadores), padroniza macros comuns (e.g., `\bm` para `\mathbf`, `\bold` para `\mathbf`) e colapsa espaços redundantes.
- `wrap_latex(text, display=True)`: Envolve expressões LaTeX brutas nos delimitadores padrão (`$$...$$` por padrão, `$...$` com `display=False`).
- `bare_latex(text)`: Normalização conservadora: remove um par de delimitadores externos e colapsa espaços, sem reescrever a expressão.
- `ensure_math_delimiters(text)`: Envolve o texto em `$...$`, a menos que ele já esteja delimitado por `$` ou `\[...\]`.
- `has_latex_markup(text)`: Diz se o texto de uma fórmula é LaTeX (delimitadores matemáticos, um comando, ou `^`/`_` aplicado a um grupo, como `x^{2}`) ou só caracteres matemáticos, como a camada de texto de um PDF os entrega (`s(t) = s0 + v0t + 1 2 at2`). Índices soltos (`2^8`, `v_0`) e chaves sozinhas não contam: camadas de texto e notação de conjunto também os trazem.
- `latex_text_agreement(latex, text)`: F1 (0–1) entre as letras, dígitos e símbolos matemáticos de uma fórmula LaTeX (comandos lidos como seus glifos, `\alpha` → α) e os de um texto da camada de texto, ignorando a estrutura. Índices e expoentes Unicode e ligaduras são normalizados (`x²` vira `x2`, como `x^2`), e os nomes de função em português casam com o comando LaTeX (`sen x` ↔ `\sin x`, `tg` ↔ `\tan`). Distingue um reconhecimento da mesma fórmula de uma leitura errada; a troca de um único símbolo quase não o altera. `None` significa que não há evidência para nenhum lado.

### Operadores nomeados (`docstruct.text.named_operators`)

Um reconhecedor pode imprimir o nome de um operador com espaços entre as letras (`\operatorname{D o m}`). O MathJax preserva os espaços e escreve um `<mi>` por letra, então o MathCAT lê um produto de letras e trata o parêntese depois da última como multiplicação (#546). O módulo cobre os nomes cujo significado é inequívoco:
- `normalize_named_operators(latex)`: Reescreve um nome reconhecido na grafia canônica (`\operatorname{D o m}`, `\operatorname{D\,o\,m}`, `\operatorname{dom}` → `\operatorname{Dom}`), para o MathML levar um único identificador e a fala aplicar o operador ("Dom de"). Espaços e comandos de espaçamento LaTeX entre as letras são ignorados na busca. Nomes desconhecidos ficam como estão.
- `speak_named_operators(latex)`: Escreve um nome reconhecido na forma falada em pt-BR (`\mathop{\text{domínio}}`), para o MathCAT dizer "domínio de". O motor continua produzindo toda a fala; não é um segundo verbalizador.

O texto do documento nunca é reescrito: só o LaTeX enviado para o MathML e para a fala passa por essas funções. A lista de operadores é conservadora (só `Dom`); um nome fora dela nunca recebe um significado inventado. Um `Dom(...)` solto, sem `\operatorname`, também fica como está: as letras podem ser um produto. A forma falada em pt-BR depende de o MathCAT aplicar um cabeçalho `<mtext>` ao argumento, como o motor fixado faz; o arquivo golden de `math.verbalize` detecta uma atualização que mude isso.

### Adaptador MinerU (`docstruct.adapters.mineru`)

Parser leve para saída `middle_json` do MinerU:
- `clean_mineru_text(lines_or_pieces)`: Preserva quebras de linha com espaços únicos e reconstrói palavras hifenizadas no final de linhas (e.g., `["impor-", "tant"]` -> `"important"`).
- `format_mineru_block_text(block)`: Formata blocos de fórmulas e tabelas para texto canônico (fórmulas display envolvidas em `$$...$$`, inline em `$...$`, tabelas em markdown/HTML).
- `extract_mineru_blocks(middle_json)`: Extrai lista linearizada de blocos com geometria e conteúdo normalizados.

### AST de Tabelas e Complexidade (`docstruct.tables.ast`)

Análise pura de grades e conversão em AST:
- `table_ast_from_rows(rows, *, caption=None)`: Constrói uma `TableAST` canônica apenas de corpo a partir de linhas de texto de células. Uma célula vazia e uma linha de células vazias permanecem, porque são posições da grade; uma linha sem célula e uma tabela vazia ficam de fora (`None`) (#601). O construtor canônico usa esta única implementação.
- `table_ast_from_docling_grid(grid_or_cells, caption=None)`: Constrói uma `TableAST` canônica a partir de células do Docling (`start_row_offset_idx`, `start_col_offset_idx`, spans de linhas e colunas).
- `analyze_table_complexity(table_ast_or_cells)`: Avalia métricas de complexidade retornando `TableComplexityMetrics` (`has_spans`, `max_rowspan`, `max_colspan`, `spanned_cell_count`, `is_complex`).

### Refinamento da Ordem de Leitura (`docstruct.geometry.reading_order`)

Otimização topológica da ordem de leitura:
- `refine_reading_order(blocks)`: Agrupa blocos por página, isola cabeçalhos e rodapés nas margens superior e inferior, e reconstrói o fluxo de leitura em páginas multicolunares (calhas de 2 e 3 colunas separadas por banners de largura total).

### Fusão (`docstruct.fusion`)

Porta do Tree Differ v2 da PR #98 (Dr.DocBench) como biblioteca pura:

- `merge_blocks(D, M, policy)` — fusão block-level de dois providers com
  alinhamento Húngaro texto+bbox; o provider B (MinerU) fornece o esqueleto
  de ordem de leitura; blocos unilaterais de A são inseridos junto ao
  vizinho geometricamente mais próximo.
- `_hungarian.py` — implementação pura Kuhn-Munkres O(n³) (substitui scipy;
  zero dependências).
- `noise.py` — decor-tail, running heads, junk filter, supressão de regiões,
  re-fusão de parágrafos, fusão de colunas de linhas.
- `FusionPolicy` — frozen dataclass. Os defaults são a política de **produção**:
  as capacidades determinísticas com evidência de ganho (ou que corrigem um
  defeito) ficam ligadas, e o que consome modelo fica desligado. Os presets de
  benchmark (`drbench_v12`, `drbench_v13`, `drbench_v14`, `drbench_v15`,
  `drbench_best_method`) são classmethods nomeados, nunca defaults (foram
  sobreajustados ao split dev).
- `fusion/verse.py`, `fusion/line_numbers.py`, `fusion/flood.py`,
  `fusion/tailjoin.py`, `fusion/repetition.py`, `fusion/page_select.py`,
  `fusion/judge.py`, `fusion/adjudication.py`, `fusion/oracle.py`,
  `fusion/hf_end.py`, `fusion/table_specialist.py` — as políticas
  determinísticas da PR #125 do Dr.DocBench, portadas como funções puras.
- `text/normalize.py`, `text/norm_fix.py` — primitivas de normalização de texto.
- `imaging/policy.py` — decisões puras de upscale/orientação (sem PIL/cv2).

### Defaults de produção

| Capacidade | Default | Por quê |
|---|---|---|
| `verse_chunk` 300, `verse_kind` records | ligado | determinístico; preserva verso real inteiro |
| `line_numbers`, `table_eq`, `norm_text`, `hf_end` | ligado | determinístico, baixo risco |
| `tailjoin` end / 50 / 3 / `hdr` | ligado | a regra `tj3`: Δtune +1.47, Δhold +0.79 |
| `rep_guard`, `blank_pages` | ligado | corrige loops de geração degenerada |
| `upscale`, `orientation` | ligado | maior ganho isolado da linha Tele (Δtune +1.59, Δhold +2.91) |
| `page_judge` | **desligado** | consome modelo; ligue quando a Toolbox expuser `document.adjudicate.page` |

Os experimentos rejeitados (word_vote, dedup_blocks, medoide, juiz por bloco,
mover cabeçalho, tabelas do dots, árbitro DeepSeek, seletor logístico, ensemble
de prompts, reajuste de limiares) **não** entram nos defaults: mostraram
Δtune ≤ 0 e Δhold ≤ 0.

### Presets do Dr.DocBench

| Preset | Composição | Status |
|---|---|---|
| `drbench_v12` | differ-v12 (calibrado no dev) | nomeado, nunca default |
| `drbench_v13` | v12 + pic-need-text + formula-text | nomeado, nunca default |
| `drbench_v14` | v13 + line-numbers + table-eq + verse-chunk 300 | nomeado, nunca default |
| `drbench_v15` | v14 + juiz de página + tailjoin `end/50/3/hdr` + rep-guard + hf-end + upscale + orientation | **melhor submissão dentro do método do artigo** (EvalAI 70.37) |
| `drbench_best_method` | v15 + limiares do judge2 + page swap + páginas brancas + norm-text | melhor de dev (87.33); **EvalAI 71.01**, a melhor submissão (gap dev→test de 16.3 pts) |

`drbench_best_method` existe para tornar o melhor método do loop reproduzível
para trabalho futuro de performance. Ele nunca deve virar default: o ganho de
TEDS não transferiu (dev +5.9 → test +0.2), e o ganho real no test veio da ordem
de leitura com a fonte MinerU hybrid-VLM.

## Desenvolvimento

```bash
pip install -e "libs/docstruct[dev]"
pytest libs/docstruct/tests
```

`tests/test_purity.py` importa todos os módulos num interpretador que recusa `backend`, `acessilia_toolbox` e `acessilia_sdk`, então uma mudança que os importe falha mesmo quando eles estão instalados (como no CI do core). O `tests/test_infrastructure.py` mantém o docstruct longe da rede, do ambiente, de arquivos e de processos (ADR-0017): ele recusa os módulos da biblioteca padrão, os built-ins e os atributos de `sys` que lista, e faz falhar uma importação que os use. O relógio, a aleatoriedade e as threads ficam fora dessa regra.

## Releases

A Toolbox e os demais repositórios consomem um artefato publicado, não este
diretório. O `.github/workflows/docstruct-release.yml` publica uma wheel e um
sdist num GitHub Release quando é enviada uma tag igual à versão:

1. Atualizar `version` em `libs/docstruct/pyproject.toml` (versionamento
   semântico: mudar o comportamento ou a assinatura de uma função pública é
   major enquanto a versão for menor que 1.0, e minor depois).
2. Fazer o merge e criar a tag no commit mergeado:
   `git tag docstruct-v0.2.0 && git push origin docstruct-v0.2.0`.

O workflow recusa uma tag diferente da versão do pacote, roda esta suíte só com
a docstruct instalada, gera os arquivos de forma reprodutível a partir do commit
(`SOURCE_DATE_EPOCH`), importa todos os módulos a partir da wheel instalada e
anexa os arquivos com o SHA-256. As notas do release trazem a linha para copiar:

```
acessilia-docstruct @ https://github.com/A11yDevs/acessilia/releases/download/docstruct-v<versão>/acessilia_docstruct-<versão>-py3-none-any.whl#sha256=<hash>
```

O pip confere o fragmento `#sha256=` no download, inclusive quando o
consumidor instala sem arquivo de lock.

### Depois do release

Confira a execução e os arquivos publicados antes que alguém dependa deles:

```bash
gh run list --workflow docstruct-release.yml --limit 1   # depois: gh run watch <id>
gh release view docstruct-v<versão>                      # as notas trazem a linha de dependência
gh release download docstruct-v<versão> -D /tmp/docstruct-rel
(cd /tmp/docstruct-rel && sha256sum -c SHA256SUMS)       # macOS: shasum -a 256 -c
```

O release é criado no último passo, então uma execução que falha não publica
nada. Para tentar de novo, apague a tag (`git push --delete origin
docstruct-v<versão>` e `git tag -d docstruct-v<versão>`), corrija num PR e crie a
tag no novo commit de merge. Uma versão publicada nunca é substituída: uma
correção sai como versão nova.

### Atualizar os consumidores

Publicar não muda nenhum consumidor. Cada um passa para a versão nova num PR
próprio, trocando a URL e o `#sha256=` pelos que aparecem nas notas do release.
Para a Toolbox, veja
[Updating docstruct](https://github.com/A11yDevs/acessilia-toolbox/blob/develop/docs/dev-workflow.md#6-updating-docstruct) no fluxo de desenvolvimento dela.
O core instala este diretório a partir do próprio checkout (modo editável no
desenvolvimento, `pip install ./libs/docstruct` no CI e na imagem), então sempre
roda o código do mesmo commit e não precisa de atualização.
