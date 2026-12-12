# 0042. Compatibilidade temporária para o adaptador fixado do Benchmark

Inglês: [English](0042-benchmark-adapter-compatibility.md).

- **Status:** Proposta
- **Data:** 2026-12-08
- **Componentes:** Core, Benchmark
- **Issues:** [Core #384](https://github.com/A11yDevs/acessilia/issues/384)

## Contexto

O adaptador do Benchmark fixado em `810c748` usa interfaces internas do Core
que não fazem parte de um contrato público. Os modos `structure` e `pipeline`
precisam delas durante a migração.

## Decisão proposta

Restringir a exceção temporária a P3 a esse pin e ao uso atual de:

- `backend.config.settings`, e da factory da Toolbox configurada a partir
  dele;
- do ponto de entrada do serviço;
- de `scripts.bench.core`, que converte payloads da Toolbox em documentos
  canônicos;
- da função canônica de markdown em `docstruct.export.markdown`
  (`libs/docstruct/src/docstruct/export/markdown.py`).

As chamadas internas do Core continuam passando a configuração do job
explicitamente por `acessilia_core`.

Os mantenedores do Core cuidam da ponte e do smoke test dos dois modos no
CI. Os mantenedores do Benchmark migram `structure` para clientes públicos
do SDK e `pipeline` para um ponto de entrada público do Core. A aceitação
da exceção exige revisão das duas equipes.

## Consequências

Quando os dois modos passarem no CI usando apenas interfaces públicas,
atualizar o pin do Benchmark e remover a ponte e a exceção na mesma mudança.
