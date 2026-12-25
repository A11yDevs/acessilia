# Handoff: piloto de compromisso lógico (#1068)

Estado em 25/12/2026, 00h (Brasília). Repositório `A11yDevs/acessilia`. Os anexos citados estão em `piloto-anexos/`.

## Estado das PRs
- **Mescladas:** 1260, 1267, 1272, 1277 e 1284 (fórmula não lida vira texto, Core 0.3.75).
- **Aberta:** 1285, job do piloto termina sozinho depois de uma queda. Branch `claude/project-thread-l3cftr`, commit `62a46dd4`. Aprovada pela arquitetura com CI verde; falta a revisão de Marcelo.
  - Ao pedir o merge, lembrar: implantar sem job do piloto em andamento e com `TOOLBOX_VERIFY_AUTHORITY=true`.
  - Se a revisão mudar `recovery_permission.py`, `recovery.py` ou `operation_journal.py`, avisar a arquitetura.

## O que falta, na ordem
1. **Tarefa 20, job do piloto não volta depois de restaurar um backup.** Pronta em `1-tarefa-20-banco-restaurado.patch`; desenho em `tarefa-20-desenho.md`. Dizer na PR que não foi testada em contêiner nem com job real (fica para o caso 18 da corrida final).
2. **PR 1279**, de outra frente (montagem do documento na Toolbox). Ela precisa manter da 1284: a troca da fórmula não lida por texto antes do envio, a marca `unread_formula`, o aviso com a contagem e o cache v17.
3. **Issue 1280, registro errado quando a Toolbox recusa a identidade.** Pronta em `2-issue-1280.patch`. Obrigatória antes da corrida final. Usa Core 0.3.76, número que a 1279 já ocupa: renumerar.
4. **`container-tests` (issue 1263).** Não começada. Condições em `pr-container-tests-condicoes.md`. Esse check falha na `develop` em três testes conhecidos e não é obrigatório.
5. **Corrida final (G10).** Roteiro em `tarefa-21-corrida-final-g10.md`. Inclui a repetição sem cache e um caso real de fórmula não lida, com DOCX e PDF finais.

Abertas e sem data: issues 1264, 1265, 1274 (leitura errada aceita), 1281 e Toolbox 353.

## Como aplicar os patches
Partem do commit `62a46dd4`, nesta ordem. Depois do merge da 1285:

    git fetch origin && git checkout -b <branch> origin/develop
    git am -3 1-tarefa-20-banco-restaurado.patch
    git am -3 2-issue-1280.patch        # só depois da 1279

Os dois juntos passaram nas suítes locais em 25/12: Core 3737 e `tests` 5845. Depois disso só a base mudou, para a `develop` com a 1284, de mesmo conteúdo.

## Decisões de Marcelo
- Uma PR por vez, e a próxima só depois do merge. Os merges são dele.
- Achado de revisão que procede é corrigido na própria PR; o relevante que não for corrigido vira issue com etiqueta `bug` ou `refactor`.
- Só no piloto, um job recuperado pode enviar chamadas que prova nunca ter enviado.
- Um job do piloto inacabado nunca é retomado depois de restaurar um backup.
- **Sem resposta:** publicar ou não o registro do ensaio na #735. Só com o ok dele.

Limites do ensaio e da corrida final, nas palavras recebidas:
- "Uma operação por vez, salvo onde o caso exigir."
- "Parar e me avisar se uma vaga da Toolbox ficar presa, se houver efeito duplicado ou se um job entregar LaTeX sem compromisso gravado."
- "Falha encontrada é resultado: registre-a antes de corrigir qualquer coisa."
- "Não ligar a opção no servidor nem mudar a configuração dele."
- "Sem chave de API"

## Armadilhas
- **Perfis:** o piloto exige `obligations@2.4`. `causal@1` é outro perfil, opcional.
- **Testes do planejador:** as suítes locais os pulam. Rodar com `ACESSILIA_FAST_DOWNWARD=<script> pytest -m fast_downward`, em `tests` e em `libs/core`. O pacote `up-fast-downward` do PyPI traz o binário.
- **25 erros locais** em `test_compare_pipelines_e2e.py` são falta do dataset; rodam só no CI.
- **Cache:** ao mudar o documento entregue, subir a versão em `backend/service.py` (hoje v17) e em `tests/test_processing_options_cache.py`. Um rebase já engoliu esse aumento uma vez.
- **Versão do Core:** muda em `pyproject.toml`, `__init__.py`, os dois `uv.lock` e os dois changelogs. Quem mescla primeiro fica com o número.
- **Regras cobradas por teste:** sem português no código e nos testes; funções com até 100 linhas e complexidade até 15; módulos com até 900 linhas.
- **Textos de PR** em inglês (`modelo-de-texto-de-pr.md`); respostas a revisões em português.
- Evidências dos ensaios: ficam na pasta de arquivos do projeto, fora deste PR.
