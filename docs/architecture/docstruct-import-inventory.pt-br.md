# Inventário: os imports do Docstruct no Core (#735 fase 4, ADR-0028)

Inglês, versão normativa: [English version](docstruct-import-inventory.md)

A [ADR-0028](../adr/0028-operational-execution-in-the-toolbox.pt-br.md) tira
toda a computação documental do processo do Core. A migração começa por este
inventário: cada módulo `docstruct.*` importado pelo Core
(`libs/core/src/acessilia_core`) e por `backend/`, classificado como
contrato, algoritmo, validação, política ou operação. A revisão da
classificação decide quais módulos continuam na allowlist, uma das decisões
em aberto da ADR ([#758](https://github.com/A11yDevs/acessilia/issues/758)).

A classificação fica como dados em
[`tests/fixtures/docstruct_import_allowlist.json`](../../tests/fixtures/docstruct_import_allowlist.json),
e `tests/test_architecture_layers.py` mantém o código, os dados e esta página
alinhados (veja [A guarda](#a-guarda)).

## Resumo

Medido em `develop` no `82424b34`, com uma varredura AST que inclui imports
dentro de funções e instruções `import docstruct.x` (a mesma da guarda); os
números abaixo foram remedidos depois que a #636 removeu o último import
direto de `docstruct.imaging` no Core (`toolbox/vision_payload` agora pede o
plano de redução ao SDK).

- Depois que a [#804](https://github.com/A11yDevs/acessilia/issues/804) levou o
  roteamento de páginas, as identidades, a ordem de leitura e os slides para
  `document.structure.arrange@1`, toda fusão entre dois provedores, para
  `document.fusion.candidate@1`, as tarefas 12A-2 e 12B da AEP-0002 levaram o TXT
  e o HTML para `document.export.canonical@1` e a montagem do documento para
  `document.canonical.prepare@1`, a tarefa 12A-4 retirou o Markdown de benchmark
  de cada job a tarefa 12A-3 levou a AST Pandoc do DOCX e do PDF/UA para
  `document.export.docx@2` e `document.export.pdf_ua@2` e a tarefa 12B-3 levou o
  documento de texto simples para `document.canonical.prepare@1`, **26 arquivos**
  importam **21 módulos** do Docstruct, e **20 arquivos** importam computação. As contagens
  abaixo são as anteriores.
- 43 arquivos importam 50 módulos do Docstruct.
- **37 arquivos** importam computação (algoritmo ou operação), medidos depois
  que a [#1138](https://github.com/A11yDevs/acessilia/issues/1138) aposentou
  os quatro agentes sem chamador no pipeline, e depois que a
  [#1119](https://github.com/A11yDevs/acessilia/issues/1119) levou as
  detecções de layout e o reparo de títulos para
  `document.structure.repair@1`, e o follow-up dela levou também a detecção
  de lacunas de título (`manifest/detectors/layout`,
  `pipeline/handlers/text` e `manifest/builder` não importam algoritmo do
  Docstruct agora). A ADR-0028 conta 43 na revisão dela.
- **6 arquivos** importam só contratos, validação ou política:
  - só contrato: `export/catalog`, `manifest/document_adapter`,
    `manifest/models`, `manifest/toolbox_fusion_candidate`;
  - só validação: `pipeline/validators`;
  - só política: `manifest/toolbox_extractor`.
- A ADR-0028 conta 46 arquivos no `46f2fe7e`. A mesma varredura encontra 50
  ali, os mesmos arquivos do `82424b34`: a diferença está na contagem, e
  nenhum arquivo passou a importar o Docstruct desde então.

| Classe | Módulos | O que é | Destino |
|---|---|---|---|
| contrato | 2 | Modelos, mensagens e schemas de interoperabilidade | Importável em qualquer lugar, até a ADR de contratos decidir onde ficam |
| validação | 1 | Verificação de um documento contra um schema ou regras | Transitória, fixada: a validação de schema fica perto da camada de interoperabilidade; a auditoria do documento vira capacidade |
| política | 0 | Regras de decisão que o Core usa para coordenar | Não resta nenhuma: a parte estratégica está no Core (ADR-0029); os parâmetros dos algoritmos ficam com a Toolbox |
| operação | 4 | Composições: montagem canônica, renderização de exportação | Uma capacidade composta da Toolbox, por trás de uma ação planejada |
| algoritmo | 14 | Algoritmos estruturais sobre o conteúdo do documento e os tipos internos a eles | Uma capacidade atômica da Toolbox, migrada com o método do plano ou o agente que a usa |

Toda classe, exceto contrato, é fixada: cada importador e cada nome que ele
importa ficam listados, e a lista só diminui.

## A regra de classificação

> Módulos mistos são classificados pela sua responsabilidade mais
> operacional. Um módulo não é classificado como contrato ou política só por
> conter alguns símbolos de contrato ou de política: enquanto também contiver
> algoritmos documentais, fica fixado até que as partes sejam separadas
> fisicamente.

Contrato é a única classe não fixada, por isso é mantida estreita: um módulo
é contrato quando dois componentes o trocam, não por ser uma dataclass pura
ou não ter dependência externa. A guarda fixa o conjunto de módulos de
contrato no próprio teste, então ampliá-lo é uma mudança revisada no teste.

## As classes

- **Contrato.** Modelos, constantes e mensagens que dois componentes trocam:
  - `docstruct.export.formats.FormatSpec`, os registros de identidade dos
    formatos;
  - `docstruct.manifest`, o modelo normativo do manifesto (ADR-0007). É um
    contrato **transitório**: também verifica invariantes e adapta payloads,
    e depende de `docstruct.geometry.boxes` (`OrientedBox`) e de
    `docstruct.validation` (`Finding`). A ADR de contratos separa os modelos
    e schemas desses algoritmos e mantém uma única fonte de verdade.
- **Validação.** `docstruct.validation`, **transitória** e fixada. Reúne duas
  coisas diferentes:
  - `validate_against_schema` verifica um documento contra um schema de
    interoperabilidade; fica perto da camada de interoperabilidade;
  - `audit_canonical_document` inspeciona a estrutura, a semântica e a
    acessibilidade do documento processado; vira uma capacidade da Toolbox
    (por exemplo `document.audit.*`).

  O módulo inteiro não recebe uma allowlist permanente.
- **Política.** Regras de decisão. Nenhuma é importada agora:
  - `profiles.verbosity_for_mode`, o exemplo da ADR-0028, é o
    `acessilia_core.verbosity` do próprio Core desde a tarefa 12B-3 da AEP-0002;
  - `policy.FusionPolicy`, que deixou de ser importada quando toda fusão passou
    para a Toolbox (#804) e mistura política de workflow com os
    parâmetros dos algoritmos (veja [Política estratégica e configuração operacional](#política-estratégica-e-configuração-operacional)).
- **Operação.** Uma composição de algoritmos com um resultado no nível do
  documento:
  - `canonical`, o construtor canônico;
  - os oito módulos `export.*`, exceto `formats`. A ADR-0028 classifica a
    renderização de exportação como computação por trás de uma ação
    planejada;
  - `fusion.payload`, a fusão entre provedores e o roteamento de páginas.
- **Algoritmo.** Todo o resto: fusão, ordem de leitura, geometria, tabelas,
  texto, matemática, reparo de Unicode, imagens e texto visual, e os tipos
  internos a eles. Pela regra acima, isso inclui três módulos que têm alguma
  política ou tipos:
  - `docstruct.types`: `Region` carrega dados de processamento
    (`image_bytes`), ao lado de `CanonicalBlock`, `BlockPairing`,
    `OrientationResult` e tipos legados de documento. Só os tipos realmente
    compartilhados vão depois para o pacote de contratos;
  - `docstruct.regions.classify`: `region_needs_vision` e
    `region_prompt_key` encaminham uma região, mas `classify_region` calcula
    sobre geometria, densidade de texto e confiança;
  - `docstruct.fusion.judge`: `should_judge` decide se o juiz VLM é
    consultado, mas `debias`, `p2_from_logprobs` e `decide_pair` normalizam
    probabilidades, corrigem viés e comparam candidatos.

  Em cada caso, a computação vai para a Toolbox. O Core fica com a decisão
  de quando pedir uma capacidade, a partir das evidências que a Toolbox
  devolve.

## Política estratégica e configuração operacional

O `FusionPolicy` reúne os dois tipos de ajuste:

| Tipo | O que decide | Campos, por exemplo |
|---|---|---|
| Política de workflow (Core) | Quais passos rodam e que evidência pedir | `page_judge` (consultar o juiz VLM), `text_pick` (de quem preferir o texto), `upscale`, `orientation_reinfer` |
| Configuração operacional (Toolbox) | Como um algoritmo roda | `align_tau`, `align_lambda`, `xycut_min_balance`, `tailjoin_k`, `rep_max_n`, a calibração `pic_*` e `merge_*` |

Levar a classe inteira para o Core faria o Core depender dos parâmetros
internos da Toolbox. A política estratégica pertence ao Core (ADR-0029); os
parâmetros dos algoritmos ficam com a Toolbox, por trás das capacidades.
Até a classe ser dividida fisicamente, mantendo a compatibilidade durante a
migração, ela fica fixada aos importadores atuais.

## Módulos mistos

Pela regra de classificação, um módulo tem uma única classe: a mais
operacional das suas partes. Alguns
módulos também trazem vocabulário ou tipos que, por natureza, são contratos;
a ADR de contratos decide se eles vão para um pacote de contratos:

- `docstruct.placeholders`: `UNSTRUCTURED_PAGE_FLAG` e
  `UNSTRUCTURED_PAGE_LABEL` são vocabulário; `has_meaningful_text`,
  `is_mostly_visual` e `is_placeholder_visual` são algoritmos.
- `docstruct.geometry`: `OrientedBox` e `ReadingItem` são tipos (o Core importa
  só `OrientedBox` desde a #804);
  `order_reading_items`, `reading_role`, `union` e `is_bottom_left` são
  algoritmos.
- `docstruct.geometry.boxes`: `PageBox` é um tipo; o resto são algoritmos.
- `docstruct.tables.ast`: `TABLE_SECTIONS` e as mensagens `MSG_TABLE_TEXT_*`
  são vocabulário; os construtores da AST e a linearização são algoritmos.
- `docstruct.fusion.judge` e `docstruct.regions.classify`: veja a classe
  algoritmo acima.
- `docstruct.fusion.types` **não** é contrato: sua docstring diz que é
  interno ao fusor e não é uma API pública estável.

## Onde está a computação

Os importadores se agrupam pela parte do Core que executa a computação. Esta
é a ordem que a migração pode seguir, por método do plano ou por agente
(ADR-0028):

| Parte do Core | Arquivos | O que sai |
|---|---|---|
| Agentes operacionais (`agents/*`) | fusion, vision, prompt tools, output schemas | Fusão, ordem de leitura, guarda contra repetição. Saem com os agentes classificados como operacionais (#735, linha dos agentes) |
| Handlers dos métodos do plano (`pipeline/handlers/*`) | text, content, formula, structure, order, rescue, unicode repair, inspection, fusion, judge | Uma capacidade por método, a migração por método da ADR-0028 |
| Enriquecimento (`pipeline/enrichment/*`) | common, formulas, inline math, pictures, tables | Recorte de imagem, fórmulas e matemática inline, contexto de figuras, recuperação de tabelas. São também os estágios semânticos que a ADR-0029 planeja |
| Documento entregue | `pipeline/canonical_builder`, `pipeline/delivery`, `pipeline/elements`, `pipeline/formula_conversions`, `pipeline/obligations` | A montagem do documento de uma execução é uma chamada a `document.canonical.prepare@1` desde a tarefa 12B da AEP-0002. A do documento construído de texto simples, para scripts, também, desde a tarefa 12B-3. Restam: o texto reunido das páginas e as variáveis do documento durante o plano |
| Exportação acessível (`export/*`) | exporters, exportador Pandoc, markers, catalog | O filtro de auditoria e os marcadores, aplicados antes da exportação. TXT e HTML são chamadas a `document.export.canonical@1`; DOCX e PDF/UA, a `document.export.docx@2` e `document.export.pdf_ua@2` |
| Construção do manifesto (`manifest/*`) | builder, detectores de layout e texto | Campos de fórmula e marcas de página sem estrutura durante a construção do manifesto; o roteamento de páginas, as identidades, a ordem de leitura, os slides e as lacunas de título são uma chamada `document.structure.arrange@1` desde a #804; as detecções de layout (ordem XY-cut, junção da cauda, versos, números de linha marginais) e o reparo de títulos são chamadas a `document.structure.repair@1` desde a #1119 |
| Coordenação e fronteira | `pipeline/fusion`, `pipeline/secondary`, `pipeline/toolbox`, `pipeline/judge`, `manifest/toolbox_extractor` | Recorte de regiões e o limiar do juiz; a fusão é `document.fusion.candidate@1` e o roteamento de páginas faz parte de `document.structure.arrange@1` |
| Shims de compatibilidade | `pipeline/validators` | Traduz os achados de `docstruct.validation`. O `formula_tools` não usa mais nenhum nome do Docstruct desde a tarefa 12E |

## Módulos
| Módulo | Classe | Nomes que o Core importa | Quem importa |
|---|---|---|---|
| `docstruct.export.formats` | contrato | `FormatSpec` | `export/catalog` |
| `docstruct.manifest` | contrato | `MSG_CHAR_RANGE_REVERSED`, `MSG_DUPLICATE_ELEMENT_IDS`, `MSG_DUPLICATE_PAGE_NUMBERS`, `MSG_ELEMENT_UNKNOWN_PAGE`, `MSG_PAGE_DUPLICATE_ELEMENT_IDS`, `MSG_PAGE_UNKNOWN_ELEMENTS`, `MSG_PARENT_CYCLE`, `MSG_PARENT_REF_MISMATCH`, `MSG_PROVENANCE_UNKNOWN_PAGE`, `MSG_SELF_PARENT`, `MSG_UNKNOWN_PARENT`, `StructuredDocument`, `document_invariant_findings`, `structured_document_from_payload`, `structured_document_to_payload` | `manifest/document_adapter`, `manifest/models` |
| `docstruct.validation` | validação | módulo, `audit_canonical_document`, `validate_against_schema` | `export/pandoc_exporter`, `pipeline/validators` |
| `docstruct.canonical` | operação | `sanitize_canonical_document` | `pipeline/canonical_builder` (o `ToolboxMathEnricher` não deriva mais de `MathEnricher`, porque quem faz o enriquecimento é a Toolbox) |
| `docstruct.export.filters` | operação | `strip_internal_audit_blocks` | `export/pandoc_exporter` |
| `docstruct.export.markers` | operação | `wrap_object_markers` | `export/markers` |
| `docstruct.export.page_text` | operação | `pages_text` | `pipeline/payload` |
| `docstruct.data_uri` | algoritmo | `decode_data_uri` | `pipeline/enrichment/common` |
| `docstruct.fusion.repetition` | algoritmo | `collapse` | `agents/vision_agent` |
| `docstruct.fusion.verse` | algoritmo | `split_box_rows` | `pipeline/handlers/structure` (`manifest/detectors/layout` deixou de importar `verse_blocks` quando a detecção de versos passou para `document.structure.repair@1`, #1119; `split_box_rows` permanece com a divisão do próprio manifesto no Core; `agents/fusion_agent` era o último chamador de `verse_blocks` e foi aposentado, #1137) |
| `docstruct.geometry` | algoritmo | `OrientedBox` | `manifest/detectors/types`, `pipeline/elements` (`pipeline/secondary` deixou de importar `OrientedBox` com o pareamento de caixas, #1130) |
| `docstruct.geometry.boxes` | algoritmo | `PageBox`, `best_effort_clip` | `pipeline/enrichment/common`, `pipeline/toolbox` (`pipeline/enrichment/inline_math` deixou de importar `holds_point` quando a marcação de matemática inline passou para `document.math.mark_inline@1`, #1132; `pipeline/handlers/unicode_repair` deixou de importar `downward_edges` quando a busca de hospedeiro da sobreposição de negação migrou para `document.text.repair_unicode@1`, #1118) |
| `docstruct.placeholders` | algoritmo | `UNSTRUCTURED_PAGE_FLAG`, `UNSTRUCTURED_PAGE_LABEL`, `has_meaningful_text`, `is_mostly_visual`, `is_placeholder_visual`, `is_unstructured_page_placeholder` | `manifest/builder`, `pipeline/enrichment/pictures`, `pipeline/handlers/content` |
| `docstruct.tables.ast` | algoritmo | `raw_rows_from_table_ast` | `manifest/detectors/text`, `pipeline/handlers/content` (o `pipeline/table_ast` saiu com a tarefa 12B-3 da AEP-0002; `pipeline/enrichment/inline_math` deixou de importar `TABLE_SECTIONS` quando a marcação de matemática inline passou para `document.math.mark_inline@1`, #1132; `pipeline/enrichment/tables` deixou de importar `raw_rows_from_table_ast`, `table_ast_column_count` e `table_ast_from_rows` quando o enriquecimento de tabelas passou para `document.table.normalize@1`, #1135; `pipeline/handlers/unicode_repair` deixou de importar `TABLE_SECTIONS` quando o reparo de células de tabela migrou para `document.text.repair_unicode@1`, #1118; `pipeline/handlers/fusion` deixou de importar `analyze_table_complexity` quando o `table_select` passou para `document.fusion.compare@1`, #1130; `pipeline/handlers/content` deixou de importar `linearize_table_for_text` quando a validação do pandoc passou para `document.table.normalize@1`, #1135) |
| `docstruct.tables.structured` | algoritmo | `table_ast_has_structured_content` | `pipeline/elements` (`agents/output_schemas` deixou de importar `table_ast_from_structured_rows` com `DataOutput.table_ast()` quando a normalização da leitura passou para `document.table.normalize@1`, #1135) |
| `docstruct.text.equations` | algoritmo | `preserve_equation_number`, `split_equation_number` | `manifest/builder`, `pipeline/enrichment/formulas` (`pipeline/enrichment/formulas` mantém os dois: `math.recognize@2` separa o número da equação no caminho de reconhecimento e o informa no documento de reconhecimento, enquanto `preserve_equation_number` mantém um rótulo da fonte que vence o reconhecido e a comparação da própria queda de visão ainda separa a leitura antes de concordar com a camada de texto, #1131) |
| `docstruct.text.implicit_products` | algoritmo | `implicit_product_variables`, `mark_implicit_products` | `pipeline/formula_conversions` |
| `docstruct.text.latex` | algoritmo | `bare_latex`, `has_latex_markup`, `latex_text_agreement` | `manifest/builder`, `pipeline/enrichment/formulas`, `pipeline/handlers/inspection`, `pipeline/obligations` (`manifest/detectors/text` deixou de importar `normalize_latex` quando `normalize-formula-detected` foi removido, #1111; `pipeline/formula_conversions` deixou de importar `bare_latex` quando `math.convert@2`/`math.verbalize@2` absorveram o preparo de fio, #1112; `pipeline/handlers/unicode_repair` deixou de importar `has_latex_markup` quando a verificação de hospedeiro da sobreposição de negação migrou para `document.text.repair_unicode@1`, #1118; `agents/fusion_agent` era o último chamador de `normalize_latex` e foi aposentado, #1137; `pipeline/enrichment/formulas` deixou de usar `latex_text_agreement` no reconhecimento quando `math.recognize@2` passou a pontuar cada candidato contra a dica da camada de texto, e o mantém para a comparação da própria queda de visão, #1131) |
| `docstruct.text.negation_overlay` | algoritmo | `is_detached_overlay` | `pipeline/enrichment/inline_math` (descoberta de alvos: as barras destacadas enviadas ao `document.math.mark_inline@1` como candidatas a sobreposição, #1132); `pipeline/handlers/unicode_repair` deixou de importar `compose_in_grid`/`compose_in_text`/`is_detached_overlay` quando a resolução da sobreposição de negação migrou para `document.text.repair_unicode@1`, #1118 |
| `docstruct.text.math_spans` | algoritmo | `block_prose`, `inline_math_sources` | `pipeline/formula_conversions` |
| `docstruct.visual_text` | algoritmo | `bound_surrounding_items`, `is_document_artifact`, `is_scene_artifact` | `agents/prompt_tools`, `pipeline/enrichment/pictures` (`pipeline/enrichment/pictures` deixou de importar `TextOwnership`, `analyze_visual_text_ownership`, `collect_picture_context` e `deduplicate_picture_description` quando a posse, o contexto da imagem e a deduplicação passaram para `document.visual.context@1`, #1135) |

## O que fica na 0.3.0, e por quê

A tarefa 12E da AEP-0002 percorreu todos os usos restantes. Os que não tinham
função saíram. Em 2026-12-25 o mantenedor aceitou que os outros fiquem no Core na
0.3.0, cada um com seu motivo. Os tipos são:

- **decisão**: um predicado que o Core lê para escolher o que pedir ou para aceitar um passo;
- **pedido** e **resposta**: preparar uma chamada ou ler o que voltou;
- **conferência**: a validação do documento antes da exportação;
- **computação**: aqui se calcula ou altera conteúdo, e nenhuma capacidade atual
  faz isso para este caso. São aceitos como exceção na 0.3.0 e os primeiros a sair
  quando uma capacidade os cobrir.

A lista é um teto, não uma permissão: um uso novo falha na guarda.

| Função | Usada por | Tipo | Por que fica |
|---|---|---|---|
| `canonical.sanitize_canonical_document` | `export/pandoc_exporter`, through `pipeline/canonical_builder` | pedido | Normaliza o documento antes da conferência do Core e do pedido de exportação. A Toolbox aplica a mesma regra, e repeti-la não muda nada. |
| `export.filters.strip_internal_audit_blocks` | `export/pandoc_exporter` | conferência | Dá à conferência do perfil os blocos que o formato terá. O arquivo vem da Toolbox, que filtra de novo. |
| `export.markers.wrap_object_markers` | `export/markers` | computação | Envolve os objetos nos marcadores que o job pediu, antes do pedido de exportação. |
| `export.page_text.pages_text` | `pipeline/payload` | resposta | Junta o texto das páginas montadas para a entrada de cache e para recusar um documento vazio. Nenhum arquivo entregue sai dele. |
| `data_uri.decode_data_uri` | `pipeline/enrichment/common` | pedido | Decodifica a imagem que a extração embutiu, para enviá-la ao modelo de visão. |
| `fusion.repetition.collapse` | `agents/vision_agent` | computação | Corta a repetição de uma resposta truncada do modelo, quando o Core a aproveita. A Toolbox tem `document.text.guard_repetition@1`, mas ela está depreciada. |
| `fusion.verse.split_box_rows` | `pipeline/handlers/structure` | computação | Divide a caixa de um elemento que o Core separa no manifesto, na proporção das linhas. |
| `geometry.OrientedBox` | `manifest/detectors/types`, `pipeline/elements` | pedido | Converte uma caixa em frações da página, a unidade dos pedidos e das comparações. |
| `geometry.boxes.PageBox` | `pipeline/toolbox` | pedido | O tipo de uma caixa, só em anotação. |
| `geometry.boxes.best_effort_clip` | `pipeline/enrichment/common`, `pipeline/toolbox` | pedido | Diz se uma caixa pode ir para `pdf.render` e com qual origem. Quem recorta é a Toolbox. |
| `placeholders.UNSTRUCTURED_PAGE_FLAG` | `manifest/builder` | decisão | Marca no manifesto uma página sem estrutura. |
| `placeholders.UNSTRUCTURED_PAGE_LABEL` | `manifest/builder` | decisão | O rótulo da mesma marca. |
| `placeholders.is_unstructured_page_placeholder` | `manifest/builder` | decisão | Lê essa marca, para planejar a inspeção da página. |
| `placeholders.is_mostly_visual` | `pipeline/enrichment/pictures` | decisão | Escolhe que elementos descrever quando o documento não tem imagem. |
| `placeholders.is_placeholder_visual` | `pipeline/enrichment/pictures` | decisão | A mesma escolha, para cada elemento. |
| `placeholders.has_meaningful_text` | `pipeline/handlers/content` | decisão | Se uma imagem já está descrita, para aceitar o passo. |
| `tables.ast.raw_rows_from_table_ast` | `manifest/detectors/text`, `pipeline/handlers/content` | decisão | Lê as células de uma tabela para achar texto a reparar e ver que ela não está vazia. |
| `tables.structured.table_ast_has_structured_content` | `pipeline/elements` | decisão | Se uma tabela ainda precisa de leitura. |
| `text.equations.preserve_equation_number` | `manifest/builder`, `pipeline/enrichment/formulas` | computação | Tira o número da equação do texto e o põe nos metadados; o rótulo da fonte vence. |
| `text.equations.split_equation_number` | `pipeline/enrichment/formulas` | computação | Deixa o número fora da comparação com a camada de texto. |
| `text.implicit_products.implicit_product_variables` | `pipeline/formula_conversions` | computação | As letras usadas como variáveis, necessárias durante o plano, antes de a montagem dar as do documento. |
| `text.implicit_products.mark_implicit_products` | `pipeline/formula_conversions` | computação | Marca os produtos no LaTeX enviado a `math.convert` e `math.verbalize` e diz que conversões venceram (ADR-0036). |
| `text.latex.bare_latex` | `pipeline/enrichment/formulas`, `pipeline/handlers/inspection`, `pipeline/obligations` | resposta | Tira os delimitadores da fórmula de um modelo e mostra se uma fórmula tem conteúdo. |
| `text.latex.has_latex_markup` | `manifest/builder` | decisão | Se uma fórmula já é LaTeX ou precisa ser reconhecida. |
| `text.latex.latex_text_agreement` | `pipeline/enrichment/formulas` | computação | Pontua a fórmula do modelo de visão contra a camada de texto. O `math.recognize@2` só pontua os próprios candidatos. |
| `text.math_spans.block_prose` | `pipeline/formula_conversions` | decisão | Os textos de uma tabela que podem ter fórmula. |
| `text.math_spans.inline_math_sources` | `pipeline/formula_conversions` | decisão | Se um elemento traz uma fórmula dentro de uma frase. |
| `text.negation_overlay.is_detached_overlay` | `pipeline/enrichment/inline_math` | decisão | Acha as barras de negação soltas a enviar para `document.math.mark_inline@1`. |
| `validation.validate_against_schema` | `export/pandoc_exporter` | conferência | A conferência do schema antes da exportação (ADR-0026). |
| `validation.audit_canonical_document` | `pipeline/validators` | conferência | A auditoria que recusa um documento antes de qualquer arquivo (ADR-0026). |
| `validation.validate_canonical_document` | `pipeline/validators` | conferência | A conferência da estrutura do documento. |
| `validation.validate_export_profile` | `pipeline/validators` | conferência | A conferência dos blocos que um formato aceita. |
| `validation.validate_output_text` | `pipeline/validators` | conferência | A conferência de uma saída em texto. |
| `validation.MSG_INCONSISTENT_CODE_INDENT` | `pipeline/validators` | conferência | O achado por trás de um aviso ao leitor. |
| `validation.MSG_TABLE_AST_WIDTH_INCONSISTENT` | `pipeline/validators` | conferência | O achado por trás de um aviso ao leitor. |
| `visual_text.bound_surrounding_items` | `agents/prompt_tools` | pedido | Limita o texto da página que vai num prompt. |
| `visual_text.is_document_artifact` | `pipeline/enrichment/pictures` | decisão | Lê a resposta de `media.inspect`: página de documento ou não. |
| `visual_text.is_scene_artifact` | `pipeline/enrichment/pictures` | decisão | O mesmo, para uma foto. |

### Quando cada computação sai

O mantenedor responde por estas exceções, e a [#1305](https://github.com/A11yDevs/acessilia/issues/1305)
as acompanha. Uma **computação** sem condição aqui reprova na guarda.

| Função | Sai quando |
|---|---|
| `export.markers.wrap_object_markers` | A montagem ou a exportação da Toolbox recebe a escolha de marcadores do job. |
| `fusion.repetition.collapse` | Uma operação da Toolbox corta a repetição de uma resposta aproveitada, ou o aproveitamento acaba. A capacidade existente está depreciada: decide-se antes se ela volta. |
| `fusion.verse.split_box_rows` | Uma operação de estrutura da Toolbox separa o elemento e devolve as caixas. |
| `text.equations.preserve_equation_number` | A extração devolve o número separado da fórmula. |
| `text.equations.split_equation_number` | O mesmo, ou quando sair a comparação com a camada de texto. |
| `text.implicit_products.implicit_product_variables` | `math.convert` e `math.verbalize` recebem as variáveis do documento. |
| `text.implicit_products.mark_implicit_products` | `math.convert` e `math.verbalize` marcam os produtos por conta própria. |
| `text.latex.latex_text_agreement` | Uma operação da Toolbox pontua uma fórmula que ela não reconheceu, ou a leitura de fórmulas por visão acaba. |

## O SDK, para informação

O SDK importa dois módulos do Docstruct, um deles computacional -- o "5" dos
indicadores da #735, agora em um:

- `docstruct.manifest` (contrato), em `toolbox/results/layout`;
- `docstruct.imaging`, em `toolbox/clients/pdf`.

O `operations/fusion` e o `operations/formula` também importavam o docstruct até
a #1136 e foram removidos com o pacote `operations` (#639). O `extract_fused` do
core faz as duas extrações com o próprio `extract_dual_payloads` e pede a fusão a
`document.fusion.candidate@1` (#804): o Core não tem fusão local.

Suas operações vão com o runtime operacional para a Toolbox (#735 fase 1,
ADR-0028). O `tests/test_purity.py` do próprio SDK guarda suas dependências,
então esta página não as fixa.

## A guarda

Os testes em `tests/test_architecture_layers.py` leem o fixture:

- **Classificado e fixado.** Todo módulo do Docstruct que o Core ou
  `backend/` importam precisa estar no fixture. Um módulo de contrato pode
  ser importado por qualquer arquivo. Os demais listam os arquivos que os
  importam e os nomes que cada arquivo importa. Para
  `import docstruct.x as m`, os nomes são os `m.attr` que o arquivo lê, e `*`
  marca qualquer outro uso de `m`. Um arquivo novo, ou um nome novo num
  import existente, falha: ele deve chamar uma capacidade da Toolbox.
- **Só diminui.** Um módulo, arquivo ou nome que não é mais importado falha
  até ser removido, então cada migração tira suas linhas do fixture, e o
  último importador de um módulo tira sua linha desta página.
- **Classes fechadas.** As classes são as cinco acima, e o conjunto de
  módulos de contrato fica fixado no teste: reclassificar um módulo
  computacional como contrato muda o teste, não só o fixture.
- **Os casos da própria guarda.** Testes sintéticos verificam um nome novo
  num import existente, um importador novo, um módulo sem classificação,
  fixações obsoletas e a resolução de aliases de módulo.
- **Alinhado com esta página.** As linhas de módulos da tabela acima, nos
  dois idiomas, precisam ser os módulos do fixture.
- **Um motivo para cada uso.** Todo nome fixado precisa da sua linha em "O que fica na
  0.3.0, e por quê", nas duas línguas, e nenhuma linha pode sobrar sem o uso.

### Acesso dinâmico: `*`

Um módulo que lê seu módulo do Docstruct dinamicamente, com `getattr(module,
name)`, é fixado como `*`, que não restringe os atributos lidos. Nenhum módulo
faz isso desde a tarefa 12B-3 da AEP-0002, e a guarda recusa um `*` novo como
qualquer outra fixação nova.

### Entre commits

Os testes comparam o código com o fixture, então um pull request que mude os
dois juntos ainda passaria por eles. O workflow `docstruct allowlist`
([#764](https://github.com/A11yDevs/acessilia/issues/764)) também compara o
fixture com o da branch base (`scripts/check_docstruct_allowlist.py`). Ele
falha quando um pull request acrescenta um módulo, um importador ou um nome,
ou reclassifica um módulo como contrato. Trocar um `*` por nomes, remoções e
mudanças entre classes fixadas passam. Ele falha fechado: uma ref base que não
resolve, ou um fixture base que não pode ser lido, reprova a verificação. Só
um commit base que comprovadamente não tem o fixture não tem o que comparar.

A mesma verificação compara `tests/fixtures/preparation_docstruct_pending.json`,
as chamadas ao Docstruct que o Core ainda faz antes do primeiro plano (#804). Um
par `(caller, function)` novo a reprova, mesmo quando outro sai da lista.

### Exceções

Uma fixação nova é uma decisão arquitetural, não um atalho de revisão. O
rótulo `architecture-exception` transforma a falha da verificação num aviso;
ele não substitui a revisão arquitetural. Um pull request que o usa:

- vincula a ADR ou a issue de decisão que autoriza a exceção;
- nomeia os módulos, arquivos e nomes que acrescenta;
- diz se a exceção é temporária ou permanente, por quê, e quando sai, se
  temporária;
- é aprovado por um mantenedor responsável pela arquitetura.

CODEOWNERS ou uma verificação automática da aprovação podem reforçar isso
depois.

## Indicadores

A baseline deste inventário, para a #735 acompanhar enquanto a migração
avança:

| Indicador | Baseline (`82424b34`) | Meta |
|---|---|---|
| Módulos do Docstruct importados diretamente | 57 | só os módulos de contrato |
| Arquivos que importam computação (algoritmo ou operação) | 45 | 0 |
| Exceções `*` fixadas | 2 | 0 |
| Imports fora da allowlist | 0 | 0 |
| Exceções novas sem decisão arquitetural | 0 | 0 |

## Como uma migração diminui a allowlist

Cada migração, por método do plano ou por agente (ADR-0028):

1. disponibiliza uma capacidade equivalente na Toolbox;
2. troca a computação local por uma chamada pelo Core SDK;
3. preserva os contratos e a equivalência funcional;
4. acrescenta um teste diferencial de regressão;
5. remove do fixture os arquivos e nomes obsoletos e, quando o último
   importador de um módulo sai, sua linha desta página;
6. remede o resumo acima, que acompanha o código; os indicadores mantêm a
   linha de base do `82424b34`.

Uma capacidade segue a semântica dos métodos do plano e dos agentes. Nem
toda função utilitária vira uma chamada remota: algoritmos de baixo nível
são compostos dentro do runtime da Toolbox, o que reduz a latência e mantém
o planejamento PDDL simples.

## Ainda em aberto

A classificação em si foi decidida na revisão do #760. Restam:

- **Divisões físicas.** Quando `docstruct.validation` (validação de schema e
  auditoria do documento), `FusionPolicy` (política de workflow e
  configuração operacional), `docstruct.fusion.judge` e
  `docstruct.regions.classify` são divididos, e em quais pull requests.
- **Vocabulário e o manifesto.** Quais tipos e vocabulário dos módulos
  mistos e de `docstruct.manifest` vão para o pacote de contratos que a ADR
  de contratos avalia.
- **Shims.** Os dois shims de compatibilidade saem com o último chamador, ou
  antes?
