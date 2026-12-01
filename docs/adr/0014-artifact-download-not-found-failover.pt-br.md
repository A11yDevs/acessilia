# 0014. Procurar downloads de artefatos ausentes em endpoints compatíveis

- **Status:** Accepted (aceito após revisão e merge)
- **Data:** 26/10/2026
- **Componentes:** SDK

## Contexto

Uma implantação independente pode não possuir um artefato presente em outra.
A regra geral para erros 4xx da ADR-0006 interrompe a busca no primeiro 404.

O consumidor afetado é a interface pública `ToolboxArtifactClient.download`
do SDK, para clientes que recuperam um artefato por ID. O Core atualmente não
chama esse método: seus clientes de capacidades buscam as saídas no endpoint
produtor. A mudança corrige o contrato público do SDK.

## Decisão

Somente no download de artefatos por identificador, um 404 avança ao próximo
endpoint compatível, sem repetir a busca no mesmo endpoint. Se todos retornarem
404, o erro continua `ToolboxArtifactNotFound`, com o detalhe de cada endpoint;
um endpoint que não publica `artifact.retrieve` fica fora dessa decisão, pois
não diz nada sobre o artefato. Falhas mistas preservam os erros
combinados existentes. Outras operações e códigos 4xx permanecem iguais.

Em particular, 404 seguido de timeout gera `ToolboxUnavailable`, preservando
as duas causas. Não se pode afirmar que o artefato está ausente em todos os
endpoints, pois o segundo não respondeu. Esse erro não deve disparar uma
política de reenvio restrita a arquivos ausentes. Há testes para o caso misto,
todos os endpoints com 404 e conteúdo corrompido.

## Emenda — 404 tipado de capacidade/provider (#949, 2026-12-01)

Um 404 de artefato agora pode chegar como `ToolboxCapabilityNotFound` ou
`ToolboxProviderNotFound`. Nenhum executou nada, então ambos avançam para o
próximo endpoint compatível como `ToolboxArtifactNotFound`. Quando todos os
endpoints que responderam retornam apenas `ToolboxArtifactNotFound`, o agregado
continua `ToolboxArtifactNotFound`; qualquer outra combinação mantém cada causa
tipada no erro combinado. A execução de capacidade não sofre failover por esses
404 tipados; esta exceção continua limitada a downloads de artefato por ID.

## Consequências

Downloads ausentes podem exigir mais requisições. Verificações de hash/assinatura
e substituição atômica continuam obrigatórias; conteúdo corrompido não provoca
failover. Esta exceção restrita à ADR-0006 não habilita reenvio de arquivos.
