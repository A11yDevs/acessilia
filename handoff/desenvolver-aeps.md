# Handoff da thread de desenvolvimento das AEPs

Estado em 25/12/2026, 03:06 UTC. Leia primeiro `README.md`, que traz o objetivo, as decisões e a ordem dos merges. Confira o estado real no GitHub antes de agir.

## PRs
- **[1279](https://github.com/A11yDevs/acessilia/pull/1279), montagem do documento pela Toolbox (tarefa 12B).** Mesclado na `develop` em 25/12, 03:05 UTC, a partir de `dbc2a7b0`, com CI verde e aprovação da arquitetura. Core 0.3.76. A Toolbox de desenvolvimento já publica a operação `document.canonical.prepare@1`, de que este PR depende.
- **Correção das issues 1282 e 1283, sem PR.** Está em `docstruct-0.6.5-issues-1282-1283.patch`, nesta pasta. Detalhes abaixo.
- Na Toolbox, esta thread não tem nada pendente de publicação.

## O que falta, em ordem
1. O 1279 já entrou. O PR 1285, de outra thread, segue aberto e precisa repetir a retomada de um job do piloto agora que a entrega chama a Toolbox também para a montagem. No teste de mescla, `62a46dd4` não conflitou com o 1279.
2. Abrir o PR das issues 1282 e 1283 a partir da `develop` já com o 1279:
   - Aplicar com `git am -3`. O patch foi feito sobre `dbc2a7b0` e leva o Core a 0.3.77 e o Docstruct a 0.6.5. Se outro PR usar a 0.3.77 antes, suba o número em `pyproject.toml`, `__init__.py`, os dois `uv.lock`, os changelogs, a ADR-0026 e `docs/architecture/fusion-candidate-f1b.md` (documentos também em português, quando houver).
   - O que ele faz: tabela com linhas de larguras diferentes e código sem recuo deixam de derrubar o job. O documento sai com aviso, que cita as páginas, e o e-mail repete o aviso. O Core passa a aceitar Docstruct 0.6.4 e 0.6.5.
   - Se o PR 1287 (DOCX e PDF/UA) já tiver entrado, acrescentar `("canonical-export/2.0.0", "0.6.5")` a `SUPPORTED_RENDER_VERSIONS`, em `export/canonical_export.py`, com teste. Sem isso, o Core recusa DOCX e PDF/UA da Toolbox nova.
   - Dizer no PR o limite: tabela que só tem `rows`, sem `table_ast`, continua bloqueando.
   - Marcelo escolheu "Entregar com aviso". A arquitetura aprovou o desenho. A releitura dessas tabelas fica para a 0.4.0 e está anotada na issue 1282.
3. Pedir o ok de Marcelo para publicar `docstruct-v0.6.5`. Depois da publicação, pôr no ar o Core que aceita as duas versões. Só então abrir o PR da Toolbox com a 0.6.5.
   - Esse PR precisa do sha256 do wheel publicado. A versão está fixada em `pyproject.toml`, `uv.lock`, `operations/bootstrap_facts.py`, `canonical_export.py`, `docstruct_envelope.py`, `fusion_candidate.py`, `fusion_compare.py`, nos testes e na documentação.
   - Para voltar atrás, a Toolbox volta primeiro.
4. **12B-3, texto simples e sobras.** Pedir o texto à Toolbox com `representation: text` e `merge_broken_paragraphs`. `_ensure_document` passa a aceitar só documento pronto. `verbosity_for_mode` vira código do Core, porque é política. Os adaptadores `table_ast` e `validators` saem se ninguém mais os usar. O patch da 0.6.5 mexe em `validators`: faça a 12B-3 depois dele.
5. **12E, última parte da migração.** Percorrer `handlers/structure.py`, `handlers/content.py`, `enrichment/*`, `agents/*` e `backend/service.py`, um a um. Cada uso de Docstruct vira chamada a uma capacidade existente, ganha uma justificativa registrada ou sai. Estão nessa lista `document_variables` e `marked_latex` usados durante o plano, `_element_bbox` e `_table_element_has_structured_content`.
   - Aceite das duas: TXT, HTML, DOCX e PDF/UA iguais aos de antes em 006, 036 e nas fixtures; conteúdo inválido recusado antes de gerar arquivo; nenhum caminho local nas mensagens de falha; a lista de importações do Docstruct só diminui; documentação nos dois idiomas; CI verde.
6. Para a corrida final (G10), com ok de Marcelo: um job completo no servidor de desenvolvimento e o documento 036 com MinerU, que ainda não foi comparado.

## O que foi conferido
- **1279, depois de juntar o 1284:** Core com 3778 testes passando. Na raiz, 5803 passaram e 16 falharam. Quinze eram fórmulas de teste sem leitura registrada, já corrigidas. Uma, do contêiner do planejador, falhou por carga e passou sozinha. A suíte da raiz não foi repetida inteira depois disso; o CI a repete.
- **Documentos 006 (Docling e MinerU) e 036 (Docling), em português e inglês:** documento, TXT e HTML iguais aos da `develop`.
- **Patch da 0.6.5, já refeito sobre `dbc2a7b0`:** Core com 3794 passando e uma falha de catálogo de tradução, corrigida e conferida; Docstruct com 2167 e SDK com 1339 passando. A suíte da raiz não rodou inteira nesta versão, só os testes de arquitetura, idioma, complexidade e correções pendentes.

## Armadilhas
- **Fórmula de teste precisa de leitura aceita.** Desde o 1284, sem `metadata={"formula_recognition": {"method": "math.recognize", "confidence": 0.9}}` ela vira parágrafo com aviso e não chama nenhuma operação `math.*`.
- **Fórmula não lida vira parágrafo antes do pedido à Toolbox**, em `assemble_manifest`. A contagem entra em `technical_warnings` quando as páginas voltam, em `with_assembled_pages`. Mexer nessa ordem faz a fórmula ir como LaTeX.
- **Chave nova em bloco:** o Core só envia à Toolbox o que o contrato conhece. O que fica no Core vai em `RETAINED_KEYS`, em `pipeline/assembly_wire.py`.
- **Conteúdo do cache mudou de forma?** Suba a versão da chave em `backend/service.py`, hoje `-v17`.
- **Duas cópias de `pddl_support.py`**, em `tests/` e em `libs/core/tests/`. Não são a mesma.
- **Catálogos de tradução:** edite `scripts/gen_locale_catalogs.py` e gere os arquivos; não resolva conflito direto no `.po`.
- **Documentos `.md` com par `.pt-br.md`** precisam mudar juntos.
- **`tests/test_compare_pipelines_e2e.py`** só roda com o Dataset e uma Toolbox local. `test_fast_downward_docker_wrapper` pode falhar sob carga; repita sozinho.
- **No servidor de desenvolvimento:** não cancele fórmulas em execução, não rode `liberar_vaga.py` e não faça um job completo sem o ok de Marcelo.
- **A auditoria do Pillow** só muda por decisão de Marcelo.
