# Fixtures de observação correlacionada v1 (#632)

[English](README.md)

`observations.json` contém entradas sintéticas da fronteira Core na revisão
`1171b5e35b96b2957f0b000c7475089c9bf6ddf7`, após #1089. IDs e fingerprints
opacos são valores explícitos do fixture, não um algoritmo de geração.

Modelo/schema do envelope pertencem ao Core. O payload seleciona o schema
Toolbox `latex@1` fixado e o reader SDK `LatexResult` existente; referências
usam o reader SDK existente. Nenhum contrato Toolbox é reescrito. Proveniência
ausente permanece ausente. `reference_result` contém metadados, não bytes
recuperados/verificados. São dados de teste, não captura de provider nem
checkpoint histórico de produção.

Os oráculos distinguem novo attempt HTTP/plano substituto de conteúdo de
resultado alterado, recusam contexto atual diferente em novo consumo e
permitem comparar o resultado original para replay histórico. Não implementam
consulta de decisão, chave de consumo, efeito lógico ou journal. Outcomes não
resultado não são comparados como conflitos de resultado. É necessário usar
o reader runtime além do JSON Schema do envelope.

Preservar identidade/versão do fixture. Mudança de contrato exige nova versão
coordenada; o corpus `core640/v1` existente permanece intacto. Entrega real,
retenção, providers, recuperação de storage e compromisso PL-02 ficam fora.
Não se alteram defaults, gates ou status de ADR, nem se criam UUIDv7/watermarks.
