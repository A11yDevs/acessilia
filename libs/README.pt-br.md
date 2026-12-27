# Bibliotecas do Acessilia

Pacotes Python compartilhados que vivem neste repositório: o core e as duas bibliotecas abaixo dele. O serviço (`backend/`) e os front-ends (`frontend/`) dependem do core.

> Também disponível em **inglês (EUA)**: [English version](README.md) — versão autoritativa.

| Pacote | Diretório | Em uma frase |
|---|---|---|
| `acessilia-core` | [core/](core/) | **Quando e por quê**: o pipeline PDDL que planeja e executa a acessibilidade de um documento, com seus agentes, etapas de enriquecimento e exportadores ([ADR-0016](../docs/adr/0016-core-package.pt-br.md)). |
| `acessilia-docstruct` | [docstruct/](docstruct/) | **O que** se calcula sobre um documento: algoritmos estruturais puros. |
| `acessilia-sdk` | [sdk/](sdk/) | **Como** o core pede à Toolbox que execute uma operação: contratos, transporte HTTP, clientes, referências de artefatos e failover; **infraestrutura genérica compartilhada** para locales e tradução de catálogo. |

## docstruct vs. SDK

| | **acessilia-docstruct** | **acessilia-sdk** |
|---|---|---|
| **O que é** | Algoritmos de estrutura de documentos: tipos de valor (`CanonicalBlock`, `BBox`…), dicionários canônicos definidos pelo schema, ordem de leitura, fusão de vários provedores, normalização de texto e LaTeX, tabelas, validação | Acesso uniforme às capacidades da Toolbox: registro de contratos, transporte HTTP (`execute_capability`), clientes, catálogo, erros, referências de artefatos, retries e failover |
| **Natureza** | Pura: sem rede, arquivos, subprocess ou settings | Faz I/O: cliente HTTP assíncrono |
| **Dependências** | Nenhuma (`dependencies = []`) | `httpx` |
| **Quem usa** | O core (`libs/core/src/acessilia_core/pipeline`, `tools`, `export`…) **e a Toolbox**, que roda esses algoritmos do lado dela | Só o core, para falar com a Toolbox |
| **Distribuição** | Wheel publicada em GitHub Release (`.github/workflows/docstruct-release.yml`, tags `docstruct-v*`); a Toolbox a fixa por hash | Instalada em modo editável, só dentro deste repositório |
| **Restrição de imports** (`tests/test_purity.py`) | Não pode importar `backend`, `acessilia_toolbox` nem `acessilia_sdk` | Não pode importar `acessilia_core`, `backend` nem `acessilia_toolbox` |

## Tipos canônicos legados

`CanonicalDocument` e `CanonicalSection` são dataclasses legadas de compatibilidade,
descontinuadas desde a docstruct 0.5.3. Ambas continuam exportadas por
`docstruct.types` e `docstruct`; construção e serialização continuam funcionando.
Código novo usa os dicionários do builder e o schema canônico empacotado. Veja a
[nota de migração](docstruct/README.pt-br.md#dataclasses-canônicas-legadas-descontinuadas-desde-053).

## Direção das dependências

```
backend ──→ acessilia-core ──→ acessilia-sdk ──contrato HTTP──→ Toolbox
                  │                  │                             │
                  ▼                  ▼                             ▼
                        acessilia-docstruct  ←─────────────────────┘
```

As dependências só apontam para baixo: a docstruct não importa nada acima dela,
a SDK nunca importa o core nem o pacote da Toolbox, e a Toolbox nunca importa a
SDK. A matriz completa de responsabilidades e dependências permitidas está no
[ADR-0002](../docs/adr/0002-component-responsibilities.pt-br.md).

## Por que a docstruct não faz parte da SDK

A separação é intencional, e os testes de pureza a garantem:

1. **A Toolbox depende da docstruct, não da SDK.** Juntar as duas obrigaria a
   Toolbox a instalar a SDK (com `httpx` e o código cliente que chama a própria
   Toolbox) só para ter os algoritmos. O servidor passaria a depender do próprio
   pacote cliente.
2. **A pureza é um contrato.** A docstruct não tem dependências e não pode
   importar `acessilia_sdk`. Juntar as duas misturaria código puro e
   determinístico com I/O assíncrono.
3. **Elas evoluem em ritmos diferentes.** A docstruct tem versão, tags de release
   e procedimento de atualização próprios na Toolbox; a SDK acompanha os
   contratos de capacidade da Toolbox. Um pacote único exigiria uma nova versão
   de um sempre que o outro mudasse.

A relação prevista é a inversa, e limita-se a contratos: **a SDK e o core usam a
docstruct no próprio processo só pelos módulos de contrato**, para ler e validar os
modelos do documento. Não calculam conteúdo do documento com ela. Esse cálculo roda
na Toolbox, que tem a docstruct como biblioteca
([ADR-0028](../docs/adr/0028-operational-execution-in-the-toolbox.pt-br.md)). O mesmo
vale para as outras capacidades operacionais (Pandoc, TeX Live, veraPDF,
renderização com PyMuPDF, inspeção de mídias, OCR, modelos de IA): a SDK não tem
executores locais nem um extra `[local]` para elas
([ADR-0003](../docs/adr/0003-remote-only-operational-capabilities.pt-br.md)).

## Testes

```bash
cd libs/docstruct && python -m pytest
cd libs/sdk && python -m pytest
```
