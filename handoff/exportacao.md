# Handoff: exportação pela Toolbox (AEP-0002, tarefas 12A)

Situação em 25/12/2026, 00:05 (horário de Brasília).

## Pull requests

| PR | O que faz | Estado |
|---|---|---|
| Core 1257 e Toolbox 350 (limite de 96 MiB) | TXT e HTML por `document.export.canonical@1` (12A-1 e 12A-2) | mesclados |
| Core 1278 | fim do Markdown de benchmark (12A-4) | mesclado |
| Toolbox 357 | DOCX e PDF/UA na versão 2, a partir do documento canônico (12A-3) | mesclado, no ar na homologação |
| Core 1287 | o Core e o SDK passam a usar a versão 2 (12A-3), Core 0.3.77 | aberto, revisão tratada em `abe9a85d`, CI verde; falta o merge de Marcelo |

### Revisão do 1287 (comentário de Marcelo no PR, 25/12): três achados P3, todos respondidos no PR

| Achado | Situação |
|---|---|
| AR-01: `id` aleatório impede compartilhar o cache | comentário do código corrigido no PR. O defeito, que também muda a identidade das exportações de um job retomado, virou a issue 1288; a correção está pronta em `core-issue-1288-identidade.patch` |
| AR-02: orçamento acima de 8 reduzido sem aviso; atribuído também no DOCX | corrigido no PR, com aviso a cada exportação de PDF/UA e testes |
| AR-03: versões conferidas depois do download | mantido, com a explicação no PR |

## O que falta

1. O merge do 1287, por Marcelo. Se outro PR mesclado antes usar a 0.3.77, subir a versão (pyproject, `__init__.py`, `uv.lock`, `libs/core/uv.lock` e os dois changelogs do Core). Depois, a issue 1288, obrigatória antes da G10.
2. As condições do arquiteto para o merge já estão atendidas: LaTeX recusado de verdade, veraPDF sobre o arquivo recuperado, endereço sem proxy e 660 s. As evidências ficam na pasta de arquivos do projeto, fora deste PR.
3. Issues abertas do tema: Toolbox 359 (fórmulas válidas viram texto quando a busca chega a 8 tentativas) e Core 1276 (o usuário não é avisado das fórmulas em texto).
4. Não iniciado: imagens por referência de artefato (0.4.0). A montagem canônica (12B) já entrou, pelo 1279.
5. Para a corrida final (G10): medir pedidos de até 96 MiB, pedidos simultâneos e a memória durante a chamada.

## Implantação

- O que entra na `develop` vai ao ar sozinho na homologação.
- `TOOLBOX_PDF_UA_TIMEOUT_SECONDS` precisa ser 660 em todo ambiente que receber o 1287. Na homologação já é.
- **Produção:** ao atualizá-la, primeiro a Toolbox com a versão 2, depois o tempo de espera em 660, depois o Core.

## Armadilhas

- A espera do Core (660 s) precisa ficar acima dos 600 s que a Toolbox gasta em um PDF. Um proxy no caminho precisa esperar o mesmo.
- Chamadas que executam algo na Toolbox do servidor precisam do ok de Marcelo a cada vez. As 5 autorizadas já foram usadas.
- `SUPPORTED_RENDER_VERSIONS` e `SUPPORTED_EXPORT_VERSIONS` (`export/canonical_export.py`) recusam versões desconhecidas: ao subir a composição ou o Docstruct na Toolbox, atualizar o Core antes.
- Rodar as suítes `tests` e `libs/sdk/tests` em comandos separados: juntas, um substituto da primeira faz a segunda falhar.
- `scripts/check_duplication_ratchet.py` lê o commit, não os arquivos: rodar depois de commitar.
- Todo `.md` alterado precisa do espelho `.pt-br.md`; texto novo no repositório é em inglês.
