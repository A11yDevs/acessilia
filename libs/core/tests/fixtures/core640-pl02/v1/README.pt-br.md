# Corpus privado PL-02 de fixtures v1

[English](README.md)

`observations.json` fixa envelope sintético integrado #1091 e hash do fixture
original. Os exemplos original/replay/conflito usam a API Core de observações.
Não são dados de provider real nem checkpoint histórico.

`commitment.json` contém oráculos semânticos independentes, quatorze requisitos
de cenário e exemplos congelados de evidência. O pool evita repetir snapshots;
resolver referências apenas expande entradas, sem executar compromisso. Aliases,
labels, tokens de decisão/progresso e campos da projeção são vocabulário privado
de teste, não chaves/formato/API/estados de produção. Protocolo/chave/store
permanecem UNDECIDED.

O oráculo avalia snapshots/contagens fornecidos e recusa exemplos adversariais.
Não implementa decisão/store/recuperação. Adapters reais deverão reter observações
brutas independentes, autorização por consumo distinto, baseline de contagens e
evidência real de overlap/crash/restart. Reproduzir JSON sintético não qualifica
produção.

Preservar v1 e versionar mudanças. Validar contexto atual para novo consumo
separadamente do replay de decisão commitada. Nenhum fixture #1091/#1089, arquivo
W4, journal ou default é alterado.
