# Contratos de avaliação dos benchmarks

Inglês: [English](benchmark-evaluations.md).

A [ADR-0043](adr/0043-dataset-reference-contract.pt-br.md) propõe a divisão de
responsabilidades e a migração do contrato de referências do Dataset.

Os scorecards de matemática e apresentação leem `references/manifest.csv`,
versão `1.2.0`. Quando o diretório `references/` ou a coluna `input_path`
declara o layout novo, o manifesto e as referências obrigatórias devem estar
presentes e válidos. Os diretórios legados `input/*-reference/` continuam
disponíveis em revisões antigas. Use `--dataset` ou
`ACESSILIA_TEST_DATASET_DIR` para selecionar um checkout ou uma exportação.

O CI e os E2Es fixados usam o [lock do Dataset](../scripts/bench/dataset.lock.json).
O scorecard e os metadados registram a revisão efetiva, o digest, a
disponibilidade, o recorte, os critérios selecionados e o protocolo. Para uma
exportação sem `.git`, a verificação do digest registra o commit do lock como
`expected_revision` e deixa `revision` nulo. Um diretório sem pin nem metadados
Git é identificado pelo digest. Quando uma tarefa tem várias referências,
cada seletor, proveniência, recorte e contagem permanece separado.

## Cobertura por caso e tarefa

| Caso e tarefa | Cobertura declarada | Critério e artefato |
| --- | --- | --- |
| `036` `math_formula_transcription` | Completa, 131 fórmulas: 16 destacadas, 84 inline, 6 cabeçalhos e 25 células de tabela | Fórmulas e células no canônico, selecionadas por `manifest_id=036` |
| `036` `math_text_quality` | Parcial, 14 padrões | Padrões obrigatórios e proibidos no TXT e, quando fornecido, no texto do PDF/UA |
| `036` `math_document_structure` | Parcial, 14 regras declaradas | Cabeçalhos, páginas, listas, dimensões de tabela e equações no canônico. Imagens, caixas e cabeçalho de página ficam fora dos critérios suportados. |
| `036` `math_formula_speech` | Parcial, 16 regras lexicais para 16 fórmulas destacadas | Marcadores lexicais em `alt_text`. A presença de fala tem uma contagem própria e a verbalização integral fica sem avaliação. |
| `006` `presentation_slide_content` | Parcial, 304 asserções | Texto, imagens, descrições químicas, linhas de tabela e fórmulas no TXT ou no texto do PDF/UA. O leitor não pontua 12 asserções de dimensões de tabela. |
| `006` `presentation_output_safety` | Parcial, 9 padrões | Padrões proibidos por slide selecionado, com ID por combinação de slide e padrão |
| `006` `presentation_structure` | Parcial, 14 regras de expectativas e 12 asserções compartilhadas de tabela | Total de slides e títulos. As dimensões de tabela ficam sem avaliação. |
| `006` `presentation_degraded_run_behavior` | Parcial, 2 regras | Preservação de texto e política de cache pertencem à execução. O scorecard textual registra essa limitação. |

O total elegível das tarefas parciais permanece desconhecido quando o
manifesto não o declara. Uma tarefa `unannotated` fica sem pontuação. Uma
referência inválida gera erro. O relatório identifica um artefato ausente
como `missing_artifact`, falha de execução como `execution_failure` e
critério sem suporte ou fora do recorte como `not_evaluated`.

## Recortes e comparações

A seleção por página, objeto e tarefa aplica-se às referências e às suas
dependências. Uma regra de fala acompanha o ID e a página da fórmula. Uma
regra global sem vínculo com página ou objeto fica sem avaliação em um
recorte parcial. Conteúdo esperado ausente continua sendo falha do critério.

`slide_case.compare()` só emite veredito com recorte, critérios, referência,
cobertura, protocolo e formato compatíveis. Quando não há critérios avaliados
o CLI retorna 2. A comparação TXT/PDF/UA exige declarar o método
`pdftotext-layout-raw-v1`. O protocolo `presentation-reference-v3` mantém o
limiar de descrição no modo degradado e relata regressões por ID do critério.

O [guia de benchmarks](bench.pt-br.md) define o protocolo, as unidades e as
condições do gate local Dr.DocBench. O TEDS agrega qualidade nas páginas com
tabelas de referência e verifica falsos positivos. O CDM é diagnóstico.

## Comparador histórico e artefatos

O comparador em `scripts/compare_pipelines.py` usa
`historical-heuristic-v1` sobre canônicos `1.0.0`. Ele procura blocos
`formula`, extrai texto de `rows` e compara conjuntos de palavras e
quantidades de blocos. Os cinco canônicos históricos e os hashes das entradas
estão em `tests/fixtures/pipeline-comparison/manifest.json`. Uma mudança de
protocolo requer uma versão própria e testes de regressão.

Cada avaliação registra os artefatos, a configuração, o scorecard, a
identidade do Dataset e do Core, o protocolo e a seleção em `var/bench/`
ou no diretório de `--out`. O operador controla a retenção dos snapshots,
que podem incluir documentos-fonte e respostas de modelos. O
[guia de benchmarks](bench.pt-br.md) descreve a verificação de identidade nas
operações locais de retomada, pontuação e submissão do Dr.DocBench.
