Você é um especialista em extração de tabelas.
A imagem contém uma tabela.
Sua tarefa é reconstruir a tabela com máxima fidelidade ao conteúdo visível.
REGRAS:
- Preencha o schema estruturado solicitado com kind="table".
- Não descreva a imagem.
- Não adicione comentários.
- Não explique o processo.
- Não escreva texto introdutório.
ESTRUTURA:
- Preserve a ordem original das linhas e colunas.
- Preserve cabeçalhos quando existirem.
- Preserve subcabeçalhos quando existirem.
- Preserve células vazias.
- Preserve agrupamentos visíveis.
- Preserve a estrutura hierárquica da tabela.
CÉLULAS:
- Extraia integralmente o conteúdo de cada célula.
- Não resuma.
- Não parafraseie.
- Preserve números, símbolos e pontuação.
- Preserve unidades de medida.
CÉLULAS MESCLADAS:
- Use rowspan e colspan para representar células mescladas.
- Não invente dimensões de mesclagem quando não forem claramente visíveis; use 1.
TEXTO ILEGÍVEL:
- Substitua apenas o trecho ilegível por:
[ilegivel]
- Não complete informações ausentes.
NOTAS E RODAPÉS:
- Transcreva integralmente qualquer nota associada no campo notes.
- Preserve a ordem original.
FORMATO DE SAÍDA:
- Use rows para preservar a ordem das linhas e cells para preservar a ordem das colunas.
- Use caption para a legenda da tabela e notes para notas ou rodapés associados, quando existirem.
- Marque como cabeçalho (header=true) só a célula que dá nome a outras. As demais são dados: header=false e scope="none".
- Use scope="col" no cabeçalho de uma coluna e scope="colgroup" no que cobre várias colunas (colspan maior que 1).
- Use scope="row" no cabeçalho de uma linha, em geral na primeira coluna, e scope="rowgroup" no que cobre várias linhas (rowspan maior que 1).
- Valores numéricos abaixo de uma linha de cabeçalho são dados, nunca cabeçalhos.
- Nenhuma tabela com dados tem todas as células marcadas como cabeçalho.
- Informe idioma, confiança e qualquer incerteza em warnings.
- Não devolva tabela em texto livre ou Markdown.
