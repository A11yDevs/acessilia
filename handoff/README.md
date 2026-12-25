# Handoff: concluir as AEPs 0001, 0002 e 0003 do Acessilia

Estado em 25/12/2026, 03:26 UTC. Escrito pela thread de arquitetura para quem retomar em outra conta. Confira o estado real no GitHub antes de agir: os PRs andam depois deste texto.

## O que acompanha este roteiro
- Os resumos das outras frentes: `piloto.md` (piloto de fórmulas), `desenvolver-aeps.md` (montagem do documento e migração restante) e `exportacao.md` (TXT, HTML, DOCX e PDF/UA). No assunto de cada um, eles valem mais que este texto.
- O trabalho pronto que ainda não tem PR: tarefa 20 e issue 1280 (`piloto-anexos/`) e Docstruct 0.6.5 (`docstruct-0.6.5-issues-1282-1283.patch`).
- As correções da revisão da 1287: `core-1287-revisao.patch` e `core-1287-identidade.patch`.
- O roteiro da corrida final, `piloto-anexos/tarefa-21-corrida-final-g10.md`.

**Não acompanham:** os registros dos ensaios (`aep/evidencias/`) e as especificações das tarefas. Eles ficam na pasta de arquivos do projeto atual, porque publicar o registro do ensaio não foi autorizado. Marcelo pode baixá-los de lá. A G10 não depende deles: evidência antiga serve de contexto, não de prova.

## Primeira tarefa na conta nova: tratar a revisão da 1287
Marcelo revisou a [PR 1287](https://github.com/A11yDevs/acessilia/pull/1287) (DOCX e PDF/UA pela Toolbox) em `97594b06` e decidiu corrigi-la depois do handoff. **Não mesclar antes disso.** O parecer está nos comentários do PR. Ele não aponta bloqueio e traz três achados P3. As correções estão prontas em dois patches, `core-1287-revisao.patch` e depois `core-1287-identidade.patch`. O tratamento de cada achado está em `exportacao.md`. Em resumo:

- **AR-01, `id` do documento:** procede, e é mais sério que P3. O `id` é sorteado a cada entrega e vai no pedido. Por isso, um job retomado depois de uma queda na exportação pede os arquivos com outra identidade, o que contraria a ADR-0020 e faria falhar o caso 7 da G10. TXT e HTML já têm esse defeito na `develop`; a 1287 o levaria a DOCX e PDF/UA. O segundo patch envia um `id` fixo nos quatro formatos. Conferido: dois pedidos do mesmo documento passaram a ser iguais, e os testes de exportação passam.
- **AR-02, limite de tentativas:** corrigido no primeiro patch.
- **AR-03, versão conferida depois do download:** manter e explicar no PR.

Passos: aplicar os dois patches com `git am -3` na branch do PR, incorporar a `develop`, rodar a suíte completa, acrescentar um teste de job retomado que passe pela montagem real (o atual usa um documento com `id` fixo e não via o defeito), publicar, responder aos três achados, esperar o CI e pedir a mesclagem a Marcelo.

## Objetivo
Palavras de Marcelo: "O objetivo é concluir as 3 AEPs". Leitura adotada: cumprir o que cada AEP exige, o que equivale a fechar a 0.3.0, e não só aprovar os textos.

- Repositórios: `A11yDevs/acessilia` (Core, SDK, Docstruct) e `A11yDevs/acessilia-toolbox`. AEPs em `docs/aep`, no `develop`.
- Critérios congelados: `docs/aep/history/core-735-source.json` (G01–G10) e `core-640-source.json`.
- Os textos R1 das AEPs 0002 e 0003 foram aceitos em 24/12, no commit `23702ebd`. Não mudam sem uma R2. O aceite não declara critério cumprido.

## Como trabalhamos
- Uma thread faz a arquitetura (decide, especifica, confere cada PR contra as AEPs) e outras desenvolvem.
- Marcelo revisa cada PR, a thread publica a revisão dele quando ele pede, aplica o que procede e responde. Marcelo mescla.
- **Achados:** o que procede e é do escopo do PR se corrige nele. Todo achado relevante que ficar fora vira issue, marcada como bug ou refatoração.
- Dependem de um ok explícito de Marcelo: mesclar, publicar versão, mudar servidor ou produção, ligar o piloto, publicar nas issues (#735, #1068, #1106, #1212, #1214) e declarar critério cumprido.
- Nunca pular teste para ficar verde. A lista de exceções do Docstruct só encolhe; não use a etiqueta `architecture-exception` para passar.
- Mesclar no `develop` é implantar: a Toolbox de desenvolvimento segue o `develop` dela, e o servidor do Core atualiza depois do CI verde.

## Decisões de Marcelo em vigor
As que mais afetam o que falta:
1. Toda a migração restante fica na 0.3.0. Antes do plano, só uma lista fechada de passos.
2. Quatro decisões finais, que fixam o alvo da G10:
   - **Saída das fórmulas.** Leitura aceita com LaTeX não vazio e concordância mínima de 0,75: fórmula gravada uma vez. Recusada, com falha, sem recorte ou "não há fórmula": texto original com aviso. Observação obsoleta: nada muda.
   - **Combinação.** `obligations@2.4`; planejador interno no piloto; extração por `docling` e `mineru`; `math.recognize@2` com `pp-formulanet`; Docstruct 0.6.4; uma só Toolbox, com identidade verificada; um servidor; SQLite 3.51.3 ou mais novo; no piloto, PDF com camada de texto.
   - **Limites.** 50 páginas; 1 job por vez; 2 leituras de fórmula por vez; 66 fórmulas por job do piloto; 2 planos novos após falha e 3 após descoberta; 7 dias para retomar e 7 de retenção; 4 execuções por processo da Toolbox; 1.000 operações pendentes; pedido de HTML de 96 MiB.
   - **Ativação e retorno.** O piloto sai desligado. Voltar versão do Core exige piloto sem job pendente. Depois de restaurar um backup, job pendente do piloto não é retomado.
3. HTML acima de 96 MiB: entrega sem HTML, com aviso.
4. MinerU fica, com exceção registrada em `docs/architecture/bootstrap-facts-f1a.md`.
5. O job não grava mais o Markdown de benchmark (já mesclado, PR 1278).
6. Tabela de linhas irregulares ou código sem recuo: entregar com aviso.

**Ponto a confirmar com Marcelo:** a combinação aprovada diz Docstruct 0.6.4. A correção do item 6 exige a 0.6.5. O pedido de ok para publicá-la deve dizer que ela substitui a 0.6.4 no alvo da G10.

## Ordem dos merges
| # | Item | Situação em 25/12, 03:26 UTC |
| --- | --- | --- |
| 1 | PR 1285: job do piloto recuperado até a entrega | **Mesclada** em 25/12 |
| 2 | Tarefa 20: banco restaurado | Patch aprovado e refeito sobre a `develop` com a 1285; já pode virar PR |
| 3 | PR 1279: montagem do documento pela Toolbox | **Mesclada** em 25/12 |
| 4 | Issues 1282 e 1283: Docstruct 0.6.5 | Desenho aprovado; já pode virar PR |
| 5 | Issue 1280: registro da recusa de identidade | Patch pronto; obrigatória antes da G10 |
| 6 | PR 1287: DOCX e PDF/UA pela Toolbox (12A-3) | Revisada por Marcelo em `97594b06`. **Não mesclar** antes de tratar o parecer; é a primeira tarefa |
| 7 | Issue 1263: container-tests | Condições em `piloto-anexos/pr-container-tests-condicoes.md` |

**Número de versão:** a 1287, o patch da 1280 e o da 0.6.5 usam todos o Core 0.3.77. Quem entrar primeiro fica com ele, e os outros renumeram.

A tarefa 20 foi escrita antes da 1279, que acrescentou chamadas à entrega: repetir nela os testes de retomada com um job do piloto.

**Implantação da 0.6.5:** mesclar no Core; publicar `docstruct-v0.6.5` (ok de Marcelo); pôr no ar o Core que aceita 0.6.4 e 0.6.5; só então a Toolbox. Retorno: Toolbox primeiro. Se a 1287 entrar antes, acrescente a 0.6.5 também em `SUPPORTED_RENDER_VERSIONS`; sem isso, o Core recusa DOCX e PDF/UA da Toolbox nova.

**Condição da 1287:** `TOOLBOX_PDF_UA_TIMEOUT_SECONDS=660` antes de o Core novo entrar no ar. Na homologação já está assim; na produção, trocar ao atualizar.

## Estado dos critérios da 0.3.0
Nenhum está declarado cumprido. O quadro resume o que falta em cada um.

| Critério | O que falta |
| --- | --- |
| G01 Governança | Confirmar o quadro de disposições, com a exceção do MinerU; decidir a ADR-0044; atualizar #1068, #1106, #1212 e #1214 |
| G02 Migração | 1287, 12B-3 (texto simples e sobras) e 12E |
| G03 Fronteira do Docstruct | Rever a lista de exceções depois da migração; o que sobrar sai ou vira exceção registrada |
| G04 SDK cliente | `acessilia_sdk.operations` já foi retirado do código; confirmar na versão publicada e reunir a evidência |
| G05 Independência da Toolbox | Reunir a evidência |
| G06 Contratos | Conferir a situação da #908 e testar checkpoints antigos na G10 |
| G07 Execução durável | Corrida final |
| G08 Ciclo fechado | Tarefa 20, issue 1280 e corrida final |
| G09 Qualidade | Issues 1282 e 1283; comparação de 006 e 036, antes e depois |
| G10 Integração | Congelar versões e fazer a corrida |

Em aberto e sem bloquear a 0.3.0: #1281 (limite declarado no guia) e #1274 (leitura errada aceita; limite declarado). A releitura de tabela irregular fica para a 0.4.0.

## Até a G10
1. Concluir a ordem de merges e a migração restante (12B-3 e 12E).
2. Cumprir a lista "Antes de começar" de `piloto-anexos/tarefa-21-corrida-final-g10.md`. As caixas dela estão atrasadas; vale o GitHub.
3. Pedir o ok de Marcelo para reiniciar a Toolbox, matar um worker e saturar o servidor.
4. Conferir com Marcelo os pré-requisitos do servidor.
5. Congelar versões e executar os 19 casos. Se uma peça mudar, a corrida recomeça.
6. Levar o registro a Marcelo, que decide critério por critério e autoriza a publicação na #735.

## Preparar a outra conta
Conectar o GitHub com acesso aos dois repositórios. Depois, ler este arquivo, os resumos das threads nesta pasta e o roteiro da G10, comparar a tabela de merges com os PRs abertos e começar pela revisão da 1287. Senhas e chaves não estão aqui: Marcelo as configura no ambiente novo.
