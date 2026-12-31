# Tarefa 21 — Corrida final integrada (G07–G10)

Roteiro do arquiteto, 24/12/2026. Critérios: `docs/aep/history/core-735-source.json`. Alvo aprovado por Marcelo: https://claude.ai/artifact/NQRhrNxgyq8bKtFs5Ey4Nm. A corrida reúne evidência; quem declara um critério cumprido é Marcelo.

## Antes de começar
Tudo mesclado, versões publicadas e congeladas:
- [x] Core mesclado: 1267, PR A (1272), 1269
- [ ] Core: A2 (1277), tarefa 18, PR B, tarefa 20, issue 1280, 1268
- [ ] Migração restante: DOCX/PDF-UA (12A-3), retirada do Markdown de benchmark (1278), montagem do documento (1279 e 12B-3), 12E
- [x] Toolbox mesclada: 350, 351
- [ ] Toolbox: 354, 357
- [ ] Pré-requisitos do servidor conferidos com Marcelo
- [ ] container-tests verde, com a exceção aprovada por Marcelo
- [ ] Lista do G03: nenhum cálculo operacional do Docstruct no Core ou no SDK, ou exceção registrada
- [ ] Quadro do G01 confirmado e situação da ADR-0044 decidida (Marcelo)
- [ ] Autorização de Marcelo para reiniciar a Toolbox, matar worker e saturar o servidor

## Congelar e registrar primeiro
Commit, versão e resumo da imagem de Core, SDK, Toolbox e Docstruct; provedores e modelos; autoridade; contratos; configuração sem segredos; `extractor.configuration` devolvida por extração; corpus com SHA-256. **Se uma peça mudar, a corrida recomeça.** Evidência antiga serve de contexto, não de prova.

## Casos
| # | Caso | Critério | Prova |
| --- | --- | --- | --- |
| 1 | Documento completo, sem cache, piloto ligado (036), todos os formatos | G07, G08, G10 | Reconhecimento remoto real; um efeito por fórmula |
| 2 | O mesmo com piloto desligado | G10 | Caminho comum íntegro |
| 3 | Efeito aceito e plano novo | G08, PL-06 | Efeito antes do plano; estado simbólico mudou |
| 4 | Observação obsoleta, repetida e tardia | G08, S5 | Tabelas lógicas idênticas; nenhum plano |
| 5 | Resposta perdida, com e sem queda do processo | G07 | Uma operação, um envio |
| 6 | Core morto antes, durante e depois do commit | G08 | Job chega à entrega; um efeito |
| 7 | Core morto durante a exportação | G07 | Mesma identidade por chamada |
| 8 | Toolbox reiniciada com operação pendente | G07 | Mesma autoridade; operação encerra ou é recuperada |
| 9 | Worker morto em execução | G07 | Vaga só é liberada com prova |
| 10 | Cancelamento contra publicação e contra commit | G07, ADR-0035 | Nada entregue; desfechos distintos |
| 11 | Saturação: 5º pedido, exportações grandes | G07, limites | 503 tipado; `/ready` e consultas respondem; memória medida |
| 12 | Sem plano válido e orçamento esgotado | G08, PL-04 | Término explícito |
| 13 | Toolbox fora do ar em cada etapa | G02, G09 | Nenhum cálculo local |
| 14 | Fórmula não lida | G09 | Texto original com aviso, em todos os formatos |
| 15 | HTML acima do limite | G09 | Entrega sem HTML, com aviso |
| 16 | Checkpoints e planos históricos | G06 | Retoma ou recusa com motivo |
| 17 | Desligar o piloto e voltar a versão, com e sem job pendente | G10, S3 | Conforme a decisão 4 |
| 18 | Restaurar backup com job pendente | S4, O6 | Job do piloto não retoma |
| 19 | Antes e depois: 006 e 036, Docling, MinerU e fusão | G09 | Diferenças só as declaradas |

## Registro
Um só, para G07 e G08, com resultado da Toolbox separado da decisão do Core. Falhas ficam no registro com o texto original. Guardar em `evidencias/g10/`. Publicar na #735 só com autorização de Marcelo.

## Parar e avisar o arquiteto
Efeito duplicado; envio com outra identidade; cálculo local; entrega de job cancelado; vaga presa.

## Limites da corrida
Fórmula aceita e errada (006, fórmula 2) é limite declarado, não falha nova. Não se afirma execução exatamente uma vez no provedor.

## Pedido da arquitetura (25/12, 02:47 UTC)
Registrar com as evidências do projeto um caso real de fórmula não lida, com o DOCX e o PDF finais. Os testes da 1284 conferem só a árvore enviada à Toolbox.
