# 0043. Propriedade e migração do contrato de referências do Dataset

Também disponível em **inglês (EUA)**: [English version](0043-dataset-reference-contract.md)

- **Status:** Proposta
- **Data:** 2026-11-11
- **Componentes:** Dataset, Core, Toolbox
- **Issues:** [Referências do Dataset](https://github.com/A11yDevs/acessilia-dataset/issues/9),
  [Scorecards do Core](https://github.com/A11yDevs/acessilia/issues/388),
  [Provider da Toolbox](https://github.com/A11yDevs/acessilia-toolbox/issues/141)

## Contexto

Os scorecards do Core e o provider da Toolbox dependem dos caminhos e das
anotações do Dataset. Durante a migração, os dois consumidores precisam de um
manifesto versionado e de uma revisão que preserve os caminhos legados.

## Decisão

| Componente | Responsabilidade |
|---|---|
| Dataset | Publicar e validar os schemas de entradas, referências e conteúdo na mesma revisão dos arquivos. Declarar a versão e a migração compatível quando o contrato mudar. |
| Core | Manter os critérios de avaliação, os protocolos dos scorecards e as fixtures históricas. Verificar no CI as referências fixadas sem acionar a Toolbox. Consulte os [o guia de benchmarks](../bench.pt-br.md#referências-do-dataset) para exportações locais e regras de comparação. |
| Toolbox | Manter os schemas das respostas públicas. Resolver entradas e referências no mesmo SHA imutável e registrá-lo nas chaves de cache e na proveniência. Publicar cobertura e seletores nos metadados do item. |

### Onde o modelo do Dataset fica

O componente Dataset é um repositório de dados, não um serviço: ele mantém os
arquivos armazenados, o schema do manifesto de referências e os metadados de
migração, e os publica em uma revisão. O modelo de execução pertence à Toolbox:
`acessilia_toolbox.core.dataset` normaliza `DatasetInfo`, `SplitInfo`,
`ItemSummary`, `DatasetItem` e `DatasetArtifactRef`, e os schemas publicados
`artifact/dataset-*@1` definem como esses modelos serializam em REST e MCP. O
Core mantém apenas leitores para avaliação: o harness de benchmark usa
`scripts/bench/dataset_reference.py`, fixado por
`scripts/bench/dataset.lock.json` (repositório, revisão, versão do schema de
referências e digest), e não redefine o modelo. A avaliação fica no Core, o
armazenamento e o schema no Dataset, e o serviço na Toolbox.

Quando uma revisão declara o layout novo, os consumidores exigem um manifesto
válido e todas as referências obrigatórias. Coleção vazia, tarefa sem anotação
e negativo anotado continuam sendo estados distintos.

Declarar o layout desativa o fallback legado. Um manifesto presente mas
inválido, incompleto ou de versão não suportada é erro explícito para todo
consumidor: nunca é escondido lendo um caminho legado ou serializando uma
coleção vazia. Os consumidores só leem caminhos legados quando a revisão não
declara o layout versionado. As respostas REST e MCP serializadas mantêm a
mesma distinção: falha é resposta de erro, coleção vazia é resultado válido e
tarefa sem anotação não é tarefa ausente.

A Toolbox mantém a versão `@1` das respostas. Os schemas aceitam `null` em
`sha256` e `artifact_id`, como nas respostas existentes, e acrescentam o campo
opcional `deprecated` ao split. Valem os mesmos campos obrigatórios, campos
adicionais e regras de validação do produtor. Remover campos, tornar um campo
opcional obrigatório, restringir tipos ou mudar o significado de um campo
exige uma nova versão principal do schema ou da capacidade e uma migração.

### Ordem da migração

1. Verificar os dois consumidores com o commit legado. Preservar as fixtures
   de regressão com as revisões de origem e os hashes.
2. Revisar as permissões do Dataset e marcar com uma tag um commit imutável
   que mantenha as referências versionadas e os caminhos legados lado a lado.
   A tag de transição é obrigatória: os mantenedores do Dataset a publicam
   antes de o CI dos consumidores fixar a revisão, ela nunca se move e mantém
   o commit testado acessível se o merge mudar o SHA.
3. Fixar o mesmo SHA acessível no upstream nos dois consumidores, resolvido a
   partir da tag de transição e nunca de uma branch móvel, e rodar o CI de
   ambos. Se o merge mudar o SHA, manter o commit testado acessível pela tag
   de transição ou apontar os dois pins para o commit publicado.
4. Remover os caminhos legados em outra tag, após os testes de regressão dos
   dois consumidores. Publicar o indicador de depreciação na Toolbox por
   pelo menos uma release antes de retirar os splits do layout padrão.
   Manter revisões históricas explícitas acessíveis pela política do provider.

## Consequências

Cada consumidor pode migrar no seu ritmo enquanto os layouts coexistem. O
validador do Dataset confere os schemas e os hashes da migração. O smoke test
offline do Core e os testes de fixture fixada da Toolbox verificam a
compatibilidade. Cabe aos mantenedores revisar as permissões de
redistribuição antes de publicar.
