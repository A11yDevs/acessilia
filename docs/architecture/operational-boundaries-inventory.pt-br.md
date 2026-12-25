# Inventário: contratos estruturais e fronteiras operacionais (#470, fase 1)

Também disponível em **inglês (EUA)**: [English version](operational-boundaries-inventory.md)

A [#470](https://github.com/A11yDevs/acessilia/issues/470) propõe fazer do
docstruct o núcleo estrutural portável do ecossistema e permitir que o SDK
ofereça operações e workflows determinísticos, não só transporte. A fase 1 dela
pede um diagnóstico antes de qualquer decisão. Esta página registra o que o
código e as ADRs já resolvem e o que continua em aberto. A medição foi feita na
develop em 8d7465e4 (a Toolbox nas refs da seção dela, abaixo), com uma varredura de AST que inclui os imports dentro de
funções. A [ADR-0017](../adr/0017-operational-sdk-and-agentic-core.pt-br.md)
parte daqui. A fase 5 mede o que mudou, na
[avaliação](core-sdk-docstruct-evaluation.pt-br.md).

## O que já está decidido e verificado

Boa parte da #470 repete a [ADR-0002](../adr/0002-component-responsibilities.pt-br.md),
que já foi aceita:

| Princípio da #470 | Onde já vale |
|---|---|
| P1, portabilidade (só a biblioteca padrão, aceleradores opcionais protegidos) | Tabela e conformidade da ADR-0002; o `libs/docstruct/tests/test_purity.py` confere que o `pyproject.toml` não declara dependência de execução, que todo outro import é um acelerador listado atrás de `except ImportError` e que todo módulo é importado num interpretador que recusa tudo fora da biblioteca padrão. O único acelerador é o `rapidfuzz`, em `evaluation/metrics/text_ed.py`. A alternativa A da #470, portanto, já está em vigor. |
| P2, contratos estruturais compartilhados | [ADR-0007](../adr/0007-manifest-model-and-mathml-conversion.pt-br.md) e #203: o `docstruct.manifest` é o modelo normativo do documento. Os modelos pydantic do core e da Toolbox ficam só como modelos de transporte 1.1.0, conferidos contra o `docstruct.manifest.field_specs` em testes de contrato. |
| P3, independência de infraestrutura | **Em parte.** A tabela da ADR-0002 enuncia a regra. O `test_purity.py` confere dependências e imports, mas permite toda a biblioteca padrão: um módulo que lê `os.environ` ou um arquivo ao ser importado ainda passa, como a revisão da #471 reproduziu. **Coberto pela fase 2 da #470, para os quatro da ADR-0017 (rede, ambiente, arquivos, processos):** o `test_infrastructure.py` recusa, de forma estática, os módulos da biblioteca padrão, os built-ins e os atributos de `sys` que lista, e faz falhar uma importação que abre um arquivo, lê o ambiente, cria um socket, inicia um processo, imprime ou configura o logging. O relógio, a aleatoriedade e as threads não fazem parte da regra. |
| Direção das dependências, sem ciclos | A ADR-0002 já permite **SDK → docstruct** e oferece "acesso em processo aos algoritmos puros do docstruct" pelo SDK. O `test_purity.py` do SDK mantém as dependências dele "dentro do `httpx`, do Babel e do docstruct". |
| P7, uma implementação por algoritmo estrutural | ADR-0002 e #203; o `tests/test_docstruct_bridges.py` falha com uma nova cópia de um algoritmo já ligado ao docstruct. |
| A Toolbox não importa o core nem o SDK | O `tests/unit/test_architecture.py` da Toolbox. Fora dele, `acessilia_sdk` e `backend` aparecem só em um teste entre projetos (`tests/cross_project/test_core_storage_outage.py`). |

## O que difere entre as ADRs e o código

- **O SDK não usa o docstruct, e o job isolado do CI o proíbe.** A ADR-0002
  permite a dependência, mas o `libs/sdk/pyproject.toml` declara só o `httpx`.
  O job `SDK alone` recusa o `docstruct` junto com o `backend`, a Toolbox, o
  Agno e o FastAPI. Se o SDK compuser algoritmos do docstruct (#470, P5), a
  dependência e esse job mudam. **Fechada pela fase 3 da #470:** a operação de
  fórmula compõe o `best_effort_clip` e o `ranked_latex_candidates`, o SDK
  declara o docstruct e o `SDK alone` o instala.
- **A Toolbox e o core concordam sobre o docstruct só por convenção.** Cada
  branch da Toolbox fixa o wheel de release do docstruct pelo SHA-256, e as
  versões fixadas batem com os branches do core:

  | Branch | Core (`libs/docstruct`) | Toolbox (`pyproject.toml`) |
  |---|---|---|
  | `main` | 0.4.0 (cac215df) | `docstruct-v0.4.0` (e77869be) |
  | `develop` | 0.5.0 (b6ca0ecf) | `docstruct-v0.5.0` (77c7df7c), desde o db866c60 da acessilia-toolbox (2026-11-02) |

  Então não há divergência hoje. Mas nada conferia se uma release do docstruct
  e a versão fixada pela Toolbox andam juntas, nem se os dois ainda concordam
  sobre os modelos compartilhados: é o risco da P8 da #470. **A metade do pin é
  conferida desde a fase 2 da #470:** o `scripts/check_docstruct_pin.py` lê a
  versão fixada no branch pareado da Toolbox, confere com a release publicada e
  com o SHA-256 do wheel dela, e acusa uma Toolbox atrás da release mais nova
  para a versão do core. Ele avisa nos pull requests e faz falhar o
  monitoramento agendado. **A parte dos modelos tem casos compartilhados
  desde o docstruct 0.5.5:** o `docstruct.manifest_cases` traz um exemplo
  válido, alterações que quebram uma regra cada e alterações que precisam
  continuar válidas. O teste de contrato do core e o leitor de manifesto do
  SDK os rodam contra os seus próprios modelos. **A Toolbox ainda não os
  roda:** o teste de contrato dela vai adotá-los quando fixar o docstruct
  0.5.5, depois de essa release ser publicada, e até lá a parte dos modelos
  continua em aberto.
- **O docstruct não tinha job de instalação isolada.** O `test_purity.py`
  recusa imports fora da biblioteca padrão num subprocesso, mas nenhum job de
  CI instalava o docstruct sozinho num ambiente limpo, como o `SDK alone` faz
  com o SDK. **Fechado pela fase 2 da #470:** o job `docstruct alone` o instala
  a partir do wheel, com o pytest, e roda a suíte sem o core, o SDK, a Toolbox
  ou o acelerador opcional (`rapidfuzz`) importáveis.
- **A independência de infraestrutura do docstruct não era testada.** Veja a
  P3 acima. Um job de instalação isolada também não a pegaria: é preciso um
  teste de que nenhum módulo lê o ambiente ou arquivos, abre sockets ou inicia
  subprocessos. **Fechado pela fase 2 da #470**, para o que o `libs/docstruct/tests/test_infrastructure.py` lista (veja a P3).

## Algoritmos estruturais: core e docstruct

Em `8d7465e4`, 19 funções de nível de módulo (`ast.FunctionDef` /
`ast.AsyncFunctionDef` em `tree.body`) tinham o mesmo nome no core e no
docstruct, das quais 15 eram adaptadores que chamam o docstruct. Depois da #470
e da #612 (a #621 removeu os cinco wrappers finos `refine_reading_order`,
`_pair_block`, `_letterhead_groups`, `_recover_empty_lettered_list_items` e
`_implicit_product_variables` em favor de imports diretos do docstruct; a
#623/#631 adicionou os adaptadores `apply_page_routes` e
`fuse_extraction_payloads` em `pipeline/fusion.py`), 14 funções de nível de
módulo têm o mesmo nome em `libs/core/src` e `libs/docstruct/src`. 12 são
adaptadores que chamam o docstruct, então não há duplicação nelas:
- `pipeline/canonical_builder.py` (`_enrich_math_blocks`,
  `build_canonical_document`, `sanitize_canonical_document`),
  `pipeline/validators.py` (`audit_canonical_document`,
  `validate_canonical_document`, `validate_export_profile`,
  `validate_output_text`) e `pipeline/table_ast.py`
  (`linearize_table_for_text`);
- `pipeline/fusion.py`: nenhum restou. O `fuse_extraction_payloads` saiu quando
  toda fusão passou para `document.fusion.candidate@1`, e o `apply_page_routes`,
  quando o roteamento passou para `document.structure.arrange@1` (#804);
- `is_unstructured_page_placeholder` no builder do manifesto;
- `wrap_latex` em `formula_tools.py`.

O resto, com as duplicações já registradas:

| Core | docstruct | Achado |
|---|---|---|
| `_table_ast_from_rows` (orquestrador) | `docstruct.tables.ast.table_ast_from_rows` | Quase duplicata com comportamento diferente: `{"body": []}` contra `None` sem linhas. Registrada no inventário do orquestrador; unificar é uma decisão de comportamento. **Resolvido:** o core usa a do docstruct (#470, fase 4); o contrato de linhas em branco está fixado em `libs/docstruct/tests/test_table_ast_from_rows.py`, e a integração do core em `libs/core/tests/test_table_ast_from_rows_integration.py`. |
| `_block_kind` (orquestrador) | `docstruct.fusion.convert.classify_kind` | Quase duplicata com comportamento diferente. Registrada no inventário do orquestrador. |
| `_area` (`libs/core/src/acessilia_core/manifest/slides.py`) | `docstruct.fusion.similarity.area` | O mesmo cálculo, para uma caixa presente. **Resolvido:** o `slides.py` passou a usar o do docstruct (#470, fase 4) e foi para a Toolbox (#804). |
| `_overlaps`, `_union_area` (`slides.py`) | nenhuma | Geometria pura de caixas. **Movidas** para `docstruct.geometry.boxes` como `boxes_overlap` e `union_area` (docstruct 0.5.6, #470, fase 4). (O `_overlaps` do docstruct compara trechos de texto, não caixas.) |
| `decide` (`planning/toolbox_gate.py`) | `docstruct.fusion.adjudication.decide` | Só o nome é igual; não têm relação. |
| `_bbox` (`pipeline/elements.py`) | `docstruct.manifest_cases._bbox` | Só o nome é igual; o `_bbox` de `manifest_cases` constrói casos de teste. |
| agrupamento de callouts (builder de normalização da Toolbox) | `docstruct.regions.grouping` | Desvio conhecido da ADR-0002 ([acessilia-toolbox#72](https://github.com/A11yDevs/acessilia-toolbox/issues/72)). |

## Operações determinísticas no core

Pela P4 da #470, estes são mecanismos que o core executa com parâmetros
explícitos, ao lado da política que decide quando e sobre o quê. São
candidatos a operações do SDK, com a parte da decisão ficando no core:

| Operação | Hoje | Mecanismo (candidato ao SDK) | Decisão (fica no core) |
|---|---|---|---|
| Cadeia de fórmula | `_formula_recognition_crop`, `toolbox_math_tools`, o enriquecimento de fórmulas. **O mecanismo foi uma operação do SDK** desde a fase 3 da #470, `acessilia_sdk.operations.formula`; esse módulo foi removido (#639), e o recorte do core chama `pdf.render@3` (a caixa como `raw_clip`) e suas ferramentas de matemática chamam `math.recognize@2`, `math.convert` e `math.verbalize` pelos clientes, e o `FormulaCrop` do próprio core (`pipeline/formula_crop.py`) é o tipo de resultado que o enriquecimento lê | renderizar uma região e depois `math.recognize`, `math.convert` e `math.verbalize` em sequência | quais fórmulas, o portão de concordância com a camada de texto, o fallback da visão, o disjuntor |
| Juiz de página | `_render_page_png`, `_judge_page`, `_judge_one_page` (no `libs/core/src/acessilia_core/pipeline/judge.py` desde o passo 6 da #402). **O mecanismo foi uma operação do SDK** desde a fase 4 da #470, `acessilia_sdk.operations.page_judge` (#605); esse módulo foi removido (#639), e o juiz do core chama `pdf.render` e `document.adjudicate.page` pelos clientes atômicos | renderizar uma página e depois `document.adjudicate.page`, lendo o `pB` | quais páginas, o tamanho da renderização (144 dpi, lado maior de no máximo 1600 pixels), o limiar, se troca |
| Extração com dois provedores | `extract_fused` e a fábrica de clientes (`libs/core/src/acessilia_core/pipeline/fusion.py`). **O mecanismo foi uma operação do SDK** desde a #612; a extração dupla passou para o core (`pipeline/dual_extraction.py`) quando as operações do SDK foram removidas (#639) | duas chamadas `document.structure.extract` (reuso de artefato com fallback para upload) e uma chamada `document.fusion.candidate@1` para a fusão (#804) | quais provedores, a política de artefato/upload, os logs e o ciclo de vida dos clientes |
| Inspeção de mídia | `libs/core/src/acessilia_core/toolbox/media_inspect.py` | `media.inspect` | o que uma apresentação ou um limite de páginas significa para o job |
| Auditoria PDF/UA | `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py` | `pdf.validate.pdf_ua` | o que uma auditoria reprovada faz com o job |
| Text spans | `libs/core/src/acessilia_core/toolbox/text_spans.py` | já é `ToolboxPdfClient.text_spans_by_page` (#455) | quais páginas, o cache por documento |
| Exportação Pandoc | `libs/core/src/acessilia_core/export/canonical_export.py` | `document.export.pdf_ua@2`, `document.export.docx@2` | qual perfil, quais formatos, quantas renderizações para recuperar fórmulas recusadas |
| Montagem do documento canônico | `libs/core/src/acessilia_core/pipeline/assembly.py` | `document.canonical.prepare` | quais elementos, quais conversões de fórmula ainda valem, as frases que ela pode acrescentar, as versões de runtime aceitas |
| Exportação canônica (TXT, HTML) | `libs/core/src/acessilia_core/export/canonical_export.py` | `document.export.canonical` | qual formato, o gate de exportação antes da chamada, as versões de runtime aceitas |

**Resultado da fase 4 (#470).** Duas destas viraram operações do SDK, e o core
chama os passos delas: a cadeia de fórmula (#504, #507, #509) e o juiz de
página (#605, #607). Cada uma era uma sequência fixa de passos mecânicos que o
core executava por conta própria. As outras quatro não são operações e ficam
como estão. A última coluna repete a decisão de cada linha da tabela acima, que
fica no core, e depois o encanamento que vem com ela:

| Linha | A mecânica já é | O que fica no core |
|---|---|---|
| Inspeção de mídia | um método de cliente, `ToolboxMediaInspectClient.inspect` (uma chamada a `media.inspect`), que também recusa uma resposta sem objeto de documento | **Decisão:** o que uma apresentação ou um limite de páginas significa para o job. **Encanamento:** se a etapa roda (`media_inspect_enabled`), a escolha do cache remoto, a conferência de que o arquivo de origem existe, a conferência de um cliente passado pelo chamador, o log traduzido |
| Auditoria PDF/UA | um método de cliente, `ToolboxPdfValidateClient.validate` (uma chamada a `pdf.validate.pdf_ua`) | **Decisão:** o que uma auditoria reprovada faz com o job. **Encanamento:** se a auditoria roda (`pdf_validate_enabled`), a escolha do cache remoto, o tempo de vida do cliente, o log traduzido e o `summarize_audit`, as linhas traduzidas do e-mail com o veredito e as regras reprovadas |
| Text spans | um método de cliente, `ToolboxPdfClient.text_spans_by_page` (#455), que agrupa as páginas em chamadas a `document.text.spans` de no máximo `TEXT_SPANS_MAX_PAGES` | **Decisão:** quais páginas, o cache por documento |
| Exportação Pandoc | um método de cliente por formato, o `export` dos clientes de exportação; a AST e a busca das fórmulas recusadas rodam na Toolbox (AEP-0002, tarefa 12A-3) | **Decisão:** qual perfil, quais formatos, e quantas renderizações um PDF/UA recusado pode gastar para mostrar as fórmulas em texto literal, uma política de degradação (P6). **Encanamento:** se um formato está ligado, o tempo de vida do cliente, a gravação do arquivo |

Uma operação do SDK para qualquer uma delas embrulharia um método de cliente.
Não tiraria nada do core, e mover o que o core mantém poria no SDK uma decisão
ou uma apresentação traduzida, o que a ADR-0017 não permite.

## Em aberto, para a ADR-0017 e as seguintes

- ~~Quais dessas operações viram operações do SDK, e em que ordem.~~
  Resolvido pela fase 4 da #470: a cadeia de fórmula e o juiz de página (veja
  o resultado acima).
- Qual é a API pública estável do docstruct.
- Como uma mudança do docstruct chega à Toolbox, e como os dois são conferidos
  um contra o outro.
- Se o SDK deve executar um contrato de plano operacional. A #470 registra o
  risco de o SDK virar um segundo orquestrador.
