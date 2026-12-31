# Integração de ferramentas da Toolbox ao core

Você também pode ler esta documentação em **inglês**: [English](toolbox_integration.md)

## Propósito

Este guia explica como integrar ao **core** (o backend de Acessilia) uma ferramenta
recém-disponibilizada na **Acessilia Toolbox** — o serviço remoto que oferece
capacidades de extração de estrutura, layout, OCR, matemática e PDF. Distingue os dois
cenários possíveis e define a política de implementação entre **tools locais**
(`libs/`) e **tools da Toolbox**.

> A Toolbox vive em um repositório separado (`A11yDevs/acessilia-toolbox`). Este
> documento cobre **só o lado do core**: como consumir uma capacidade nova, não como
> implementar a capacidade na Toolbox.

---

## 1. Contrato da Toolbox visto pelo core

O core conversa com a Toolbox por HTTP. Todos os adaptadores dele vivem em `libs/core/src/acessilia_core/toolbox/` e
compartilham o mesmo padrão:

| Endpoint | Método | Uso |
|---|---|---|
| `/v1/health` | `GET` | Verificação de disponibilidade |
| `/v1/capabilities` | `GET` | Descoberta de capacidades e providers disponíveis |
| `/v1/capabilities/{capability}:execute` | `POST` | Executa uma capacidade (form: `file` ou `artifact_id`, `language`, `provider`, `no_cache`) |
| `/v1/artifacts` | `POST` / `GET` | Upload / download de artefatos (artifact store) |
| `/v1/datasets` | `GET` / `POST` | Listagem e sincronização de datasets |

Uma resposta de extração bem-sucedida tem a forma:

```json
{
  "status": "succeeded",
  "provider": "docling",
  "provenance": {
    "duration_ms": 1234,
    "provider_version": "1.2.3",
    "cache_key": "abc123"
  },
  "document": {
    "elements": [
      {"type": "text", "text": "...", "bbox": [0, 0, 100, 50], "page": 1, "reading_order": 0, "page_size": [595, 842], "coord_origin": "top-left"}
    ]
  }
}
```

**Ponto-chave:** o core **não registra quais providers existem**. A única tabela de
providers do core é `PROVIDER_DEFAULTS`, em `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py`, que
guarda o provider padrão de cada capacidade. Ela não lista os providers existentes nem
faz roteamento. O `provider` é apenas uma string enviada no form; o roteamento real
acontece no `providers-config.yaml` da Toolbox. A validação de que um provider existe é feita do lado da Toolbox — quando
falha, o core recebe `ToolboxCapabilityError` ou `ToolboxContractViolation`.

### Autoridade operacional verificada (#632)

Com `ToolboxConfig.verify_authority=true`, o SDK confirma a identidade opaca
de `GET /v1/operations/authority` autenticado, em vez do placeholder
`base_url` configurado no endpoint. O Core persiste essa identidade e a
intenção de envio no journal SQLite de operações existente antes do envio.
A retomada usa o mesmo ID de operação, perfil de verificação e autoridade;
as consultas `found`, `absent` e `unknown` do journal continuam distintas.
Um journal indisponível nunca autoriza uma operação substituta.

Identidades verificadas são gravadas como divulgadas. A comparação mantém
compatibilidade com journals anteriores ao upgrade que removiam barras finais:
`store-a` e `store-a/` coincidem sem reescrever o binding persistido. O envio
usa a forma confirmada ao vivo. Autoridades diferentes na mesma URL continuam
recusadas. Respostas de sucesso
devem confirmar o binding em `X-Acessilia-Authority-Id`; qualquer eco
`authority_id` no primeiro nível do corpo também deve coincidir. Evidência
de identidade ausente, desconhecida ou contraditória é recusada sem failover
para autoridade independente. Ecos no corpo de erro não substituem o erro HTTP
tipado original; um header com autoridade positiva divergente ainda recusa a
resposta. Chamadas diretas de transporte verificado
exigem um binding prévio. O comportamento legado `verify_authority=false`
e os placeholders de URL permanecem inalterados; a verificação continua
desligada por padrão, a ADR-0040 permanece em `observe`, e esta alteração
não habilita o modo durável da Toolbox.

### Hierarquia de exceções

Todas herdam de `ToolboxError` (definida no SDK, `acessilia_sdk.toolbox.errors`, e importada diretamente de `acessilia_sdk.toolbox` pelo core):

- `ToolboxProviderUnavailable` — serviço/provedor indisponível (HTTP 502, 503)
- `ToolboxTimeout` — excedeu `toolbox_timeout_seconds`
- `ToolboxUnsupportedMediaType` — tipo de mídia não suportado
- `ToolboxResourceNotFound` — base para um recurso ausente na Toolbox (HTTP 404)
  - `ToolboxArtifactNotFound` — artefato inexistente, ou 404 legado sem código tipado
  - `ToolboxDatasetNotFound`, `ToolboxSplitNotFound`, `ToolboxItemNotFound`, `ToolboxOperationNotFound` — recursos que não são artefatos e não existem (HTTP 404 com o código publicado)
- `ToolboxUploadTooLarge` — a requisição excede um limite publicado pela Toolbox (HTTP 413: `upload_too_large`, o teto de upload da implantação, ou `payload_too_large`, o teto mais restrito da própria capacidade); os dois compartilham esse tipo de propósito, e nenhum sofre retry ou failover
- `ToolboxContractViolation` — resposta fora do contrato (ex.: `status != "succeeded"`)
- `ToolboxCapabilityError` — base para capacidade ou provider recusado pela Toolbox
  - `ToolboxInvalidInput` — recusa 400 `invalid_input` (a requisição chegou a um provider)
  - `ToolboxCapabilityNotFound` — capacidade não publicada (404 ou 400 legado, `capability_not_found`)
  - `ToolboxProviderNotFound` — provider não configurado (404 ou 400 legado, `provider_not_found`)
  - `ToolboxProviderNotBound` — provider existe, mas não está vinculado à capacidade (HTTP 409, `provider_not_bound`)
  - `ToolboxIncompatibleEndpoint` — catálogo secundário não publica a capacidade como esperado
- `ToolboxOperationCancelled` — um cancelamento venceu a transição terminal da Toolbox (HTTP 409, `operation_cancelled`); desfecho terminal intencional, nunca uma falha de provider, por isso não sofre retry, failover nem aciona o provider secundário do modo dual ([ADR-0035](adr/0035-cancellation-publication-boundary.pt-br.md), #1003)
- `ToolboxAuthenticationError` — credenciais inválidas
- `ToolboxProviderUnavailable` — HTTP 502/503 ou falha de transporte; elegível a retry
- `ToolboxProviderExecutionFailed` — o provider foi alcançado e falhou nesta entrada (HTTP 502, `provider_execution_failed`); não sofre retry nem failover, e outras entradas ainda podem ser enviadas. No reconhecimento de fórmulas, só aquele recorte vai para o próximo leitor
- `ToolboxTimeout` — timeout; elegível a retry
- `ToolboxUnavailable` — todos os endpoints falharam; `causes` mantém cada causa tipada

Apenas `ToolboxTimeout` e `ToolboxProviderUnavailable` estão em `FAILOVER_ERRORS`
e são repetidos. Um 404 tipado de capacidade/provider não sofre failover na
execução de capacidade; o download de artefato o trata como os demais 404s
(ADR-0014). Cada par publicado `(status, código)` tem um mapeamento deliberado,
incluindo a decisão genérica de `ToolboxError` para erros de configuração.
`dataset_provider_error` continua como 502 `ToolboxProviderUnavailable` para
preservar retry/failover até a Toolbox separar falhas transitórias de
permanentes do provedor de dataset. A fixture também registra as classificações
por status (401, 415, 503, 504 e `invalid_input`). Um novo par precisa entrar na
fixture de contrato e no mapeamento do SDK antes de o teste de transporte
passar. A fixture registra o commit de origem da Toolbox. Download de artefato e
fallback por artifact-id tratam qualquer 404 tipado de recurso como ausente,
preservando a ADR-0014.

---

## 2. Tools locais vs. tools da Toolbox

### 2.1 Diferença arquitetural

| Aspecto | Biblioteca (`libs/docstruct`) | Capacidade da Toolbox |
|---|---|---|
| **Onde roda** | No processo do core (mesma máquina/container) | Serviço remoto HTTP (`TOOLBOX_BASE_URL`, porta 8002) |
| **Exemplos** | `libs/docstruct/` — `docstruct.fusion`, `docstruct.policy.FusionPolicy`, `docstruct.types.CanonicalBlock` | `document.structure.extract`, `document.layout.analyze`, `document.ocr`, `math.*`, `pdf.split` |
| **Interface** | Import Python direto (função/classe pura) | Clientes do SDK (`acessilia_sdk.toolbox.clients`) criados com `make_toolbox_client` → `POST /v1/capabilities/{capability}:execute` ou as rotas de artefatos e datasets |
| **Falha** | Exceção Python local | `ToolboxError` → subclasses tipadas |
| **Estado/cache** | Em memória / disco local | Artifact store (`/v1/artifacts`) + cache remoto (`cache_key` na provenance) |
| **Versionamento** | Acoplado ao repo do core (mesmo commit) | Independente (`provider_version` na provenance) |

### 2.2 Política de decisão

O guia completo está no [ADR-0002](adr/0002-component-responsibilities.pt-br.md#decisão).
Em resumo:

**Implementar na docstruct (`libs/docstruct`) quando:**

- É uma transformação pura e determinística sobre a estrutura do documento
  (fusão de blocos, agrupamento, ordem de leitura, validação), sem I/O e sem
  dependência pesada.
- Precisa de garantia determinística e de releases versionadas compartilhadas
  pelo core e pela Toolbox.

Rodar offline não é, por si só, motivo para executar uma ferramenta operacional
no core; isso é uma exceção que exige um ADR.

**Expor via Toolbox quando:**

- Exige modelo/infraestrutura pesada (GPU, motores de OCR, docling-serve, mineru-serve).
- Faz sentido compartilhar entre múltiplos consumidores (core, drbench, clientes futuros).
- Evolui em cadência própria (ex.: trocar a versão do MinerU sem tocar no core).

### 2.3 Sem fallback local

Capacidades operacionais rodam só na Toolbox: a política de produção é
`remote_only`, e o core não degrada para uma implementação local quando a
Toolbox está indisponível ([ADR-0003](adr/0003-remote-only-operational-capabilities.pt-br.md)).
A disponibilidade vem de réplicas da Toolbox atrás de um balanceador e dos
retries limitados do SDK ([ADR-0006](adr/0006-availability-and-failover.pt-br.md)).
Quando uma capacidade continua indisponível, o core faz a etapa falhar ou a
degrada de forma visível, como decisão de negócio, e registra a causa.

Os wrappers "Toolbox primeiro, fallback local" que ainda estão no código são
**desvios em remoção** na [#150](https://github.com/A11yDevs/acessilia/issues/150):
os dois structurers da Toolbox. As exportações DOCX e PDF/UA e o `media.inspect`
não têm mais fallback: rodam só na Toolbox, e o `toolbox_pdf_tools.py` foi removido. Não copie
esse padrão em código novo; um executor local ou offline precisa de um ADR
próprio.

---

## 3. Cenário A — Novo provider de uma capacidade existente

Quando a Toolbox expõe um **novo provider** para uma capacidade que o core já consome
(ex.: um novo serviço de `math.recognize`), **não é necessário tocar código no core**,
exceto em `document.structure.extract`: a extração roda antes do primeiro plano, então o
core só aceita `docling` e `mineru` ali, e outro provider é uma decisão de arquitetura
(`EXTRACTION_PROVIDERS` em `acessilia_core/config.py`). Basta:

1. **Registrar o provider na Toolbox** (repo externo): adicionar o serviço ao
   `providers-config.yaml` da Toolbox, mapeando o nome do provider ao endpoint do
   serviço (ex.: `docling-serve`, `mineru-serve`).
2. **Apontar o core para o novo provider** via variável de ambiente:

   ```bash
   # Provider principal de extração de estrutura
   TOOLBOX_PROVIDER=mineru

   # Para fusão dual (FUSION_MODE=dual), provider secundário
   FUSION_SECONDARY_PROVIDER=mineru
   FUSION_MODE=dual
   ```

3. **Validar** que a Toolbox conhece o provider:

   ```bash
   curl -s "$TOOLBOX_BASE_URL/v1/capabilities" | jq
   ```

### Verificação

- Unit: `libs/sdk/tests/clients/test_structure.py` (mock respx) — verifica que o provider é
  enviado no form e que os erros HTTP são mapeados para as exceções tipadas.
- E2E: `tests/test_toolbox_e2e.py` (marcador `e2e`) — contra `TOOLBOX_BASE_URL` real.

---

## 4. Cenário B — Nova capacidade (novo endpoint)

Quando a Toolbox expõe uma **capacidade nova** (ex.: `document.layout.analyze`), o core
precisa de um cliente especializado no SDK. Siga o padrão de
`libs/sdk/src/acessilia_sdk/toolbox/clients/layout.py`:

### 4.1 Registrar a capacidade e escrever um cliente fino

Toda chamada à Toolbox passa por `execute_capability`
(SDK, `libs/sdk`: `acessilia_sdk.toolbox.transport`), que recusa qualquer capacidade fora do
registro. Adicionar uma capacidade tem três passos.

**1. Declarar** em `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py`:

```python
ToolboxCapability(
    "<capability>", 1, "<Rótulo>",               # id, versão do manifesto, rótulo de erro
    provider_key="toolbox_<x>_provider",     # atributo do Settings / TOOLBOX_<X>_PROVIDER
    output_schema="<schema>@1",                  # output.schema do manifesto
),
```

Se a configuração de provider for nova, acrescente o default em
`PROVIDER_DEFAULTS` e o atributo correspondente em `Settings`
(`os.getenv("TOOLBOX_<X>_PROVIDER", provider_default("toolbox_<x>_provider"))`).

**2. Escrever o cliente** em `libs/sdk/src/acessilia_sdk/toolbox/clients/<x>.py`
e exportá-lo em `acessilia_sdk.toolbox.clients`. Ele não lê settings nem
registra logs. É uma subclasse de `ToolboxCapabilityClient`, que já
cuida das conexões, do header Bearer, de `health()`, `close()`, do mapeamento
de erros de timeout/rede, da validação do envelope de resposta, de retries
limitados e do failover entre endpoints independentes da Toolbox (ver
[o README do SDK](../libs/sdk/README.pt-br.md#disponibilidade-e-failover)).
Uma capacidade que retorna um artefato deve chamar `_execute_on` e baixá-lo
com `download_artifact` pelo cliente HTTP que ele devolve, e não por
`self._client`:

```python
"""Cliente da capacidade <capability> da Toolbox."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "<capability>"


class Toolbox<X>Client(ToolboxCapabilityClient):
    provider_key = "toolbox_<x>_provider"

    async def run(
        self,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        *,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        return await self._execute(
            CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            parameters={...},                      # opcional, enviado como JSON
            no_cache=use_remote_cache is False,
        )
```

**3. Criá-lo no core** com `make_toolbox_client` (`libs/core/src/acessilia_core/toolbox/toolbox_client.py`)
e a `ToolboxConfig` da execução (passo 3 da ADR-0016). Ela preenche os
endpoints, o provider que a config indica para o `provider_key`, o timeout, a
chave de API e um hook que registra os failovers no log; argumentos nomeados
os sobrescrevem. O core nunca cria um cliente a partir do `settings`: a função
que chama a capacidade recebe a `toolbox` da execução e a repassa.

```python
from acessilia_sdk.toolbox.clients import Toolbox<X>Client
from acessilia_core.toolbox.toolbox_client import make_toolbox_client

client = make_toolbox_client(Toolbox<X>Client, toolbox)
try:
    result = await client.run(file_path=path)
finally:
    await client.close()
```

Os testes do cliente ficam em `libs/sdk/tests/clients/` e criam o cliente com
um `base_url` explícito; testes de como o core o configura ficam em
`tests/test_toolbox_client_factory.py`.

Entradas de texto usam `upload=(nome, bytes, media_type)` no lugar de
`file_path` (veja `acessilia_sdk/toolbox/clients/math.py`). `scripts/check_capability_contract.py`
lê o registro, então o novo ID é conferido contra o catálogo da Toolbox sem
outras mudanças. Ele também confere se o provider padrão da capacidade
(`PROVIDER_DEFAULTS`) a atende na versão que o SDK envia.
`tests/test_toolbox_capability_registry.py` falha se um cliente
fixar uma rota `:execute` no código ou usar um ID não registrado.

### 4.2 Wrapper de tool Agno (opcional)

Para expor a capacidade a um agente, crie `libs/core/src/acessilia_core/toolbox/toolbox_<x>_tools.py`
chamando o cliente da seção 4.1 e convertendo `ToolboxError` no resultado de
falha da tool. Não acrescente uma implementação local por trás dele (veja 2.3).

### 4.3 Integração no pipeline (se aplicável)

- **Fusão dual** (`libs/core/src/acessilia_core/pipeline/fusion.py`): se a capacidade produz blocos
  canônicos, pode participar como provider em `extract_fused()`.
- **Método PDDL** (`libs/core/src/acessilia_core/planning/toolbox_gate.py`): se o handler de um
  método de planejamento chama a capacidade, declare-a:
  - em `METHOD_TOOLBOX_REQUIREMENTS` quando o método não roda sem ela: na
    falta dela, o método é excluído;
  - em `METHOD_OPTIONAL_CAPABILITIES` quando a falta dela só degrada o
    método por elemento (uma imagem sem recorte, uma fórmula lida pela
    alternativa de visão), então ela nunca o exclui (#848).

  Um método está num mapa ou no outro, nunca nos dois. Uma entrada
  obrigatória é uma função do `CoreConfig` da execução; uma entrada opcional
  é uma função do manifesto do documento e do `CoreConfig` da execução, então
  ela pode não devolver chamada quando o documento não a fará (#859). As duas
  devolvem as chamadas (capacidade e provider), para que o provider conferido
  seja o que a execução chama; um provider configurado vazio vira o padrão do
  registro, como no cliente:

  ```python
  # METHOD_TOOLBOX_REQUIREMENTS
  "meu-metodo": lambda config: [
      Requirement("minha.capacidade", config.toolbox.providers["toolbox_meu_provider"]),
  ],
  # METHOD_OPTIONAL_CAPABILITIES: sem chamada quando este documento não a fará
  "meu-outro-metodo": lambda manifest, config: [
      Requirement("pdf.render", config.toolbox.providers["toolbox_pdf_provider"]),
  ] if manifest is None or manifest.source.media_type == "application/pdf" else [],
  ```

  Coloque o predicado ao lado do passo em `pipeline/enrichment/` (como
  `pictures_need_crop`, `tables_for_enrichment`, `formula_recognition_calls`,
  `formula_regions_need_render`, `inline_math_reads_spans` e
  `table_enrichment_reads_spans` fazem) e chame-o tanto do passo quanto do
  gate, para que os dois nunca discordem sobre o que o documento fará (#859).

  O gate de disponibilidade passa a conferi-la contra o catálogo vivo antes de
  cada documento ser planejado (veja abaixo).

  Um método fora do `METHOD_TOOLBOX_REQUIREMENTS` nunca é excluído: ele
  continua executável qualquer que seja o catálogo (as chamadas opcionais
  dele ainda são conferidas, para o relatório de degradação). Por isso todo
  método, com custo ou handler, está declarado ali ou classificado ao lado
  dela em `planning/toolbox_gate.py`, e um teste falha para um que não esteja
  em nenhum dos dois (#789):
  - `LOCAL_METHODS` dá a cada método sem chamadas obrigatórias à Toolbox um
    papel e um motivo; ele ainda pode ter chamadas opcionais. O papel diz
    onde a implementação vive, uma dimensão separada das chamadas. `transitional` é computação documental ainda no Core: o estado
    atual, não uma autorização permanente. A ADR-0028 a leva para capacidades
    da Toolbox (#804), e o conjunto só encolhe. `validation` confere trabalho
    feito antes do planejamento, que vira uma ação planejada (ADR-0029).
    `symbolic` é uma decisão do workflow que fica no Core (`human-review`);
  - `NEVER_AVAILABLE_METHODS` lista métodos com custo mas sem handler.

#### Gate de disponibilidade

Antes de planejar um documento, o orquestrador tira um snapshot do catálogo
(`GET /v1/capabilities` + `/v1/providers`, em cache por
`TOOLBOX_CATALOG_REFRESH_SECONDS`, 10 s por requisição e sem retries) e confere cada método pedido que esteja em
`METHOD_TOOLBOX_REQUIREMENTS`: a capacidade precisa estar na allowlist do SDK, ser
publicada com a versão exata do contrato, e o provider configurado precisa estar
registrado e implementá-la. O catálogo só restringe; nunca torna um método
disponível.

Ele também confere as chamadas de cada método pedido que estão em
`METHOD_OPTIONAL_CAPABILITIES`. A falta de uma nunca remove o método: ela é
registrada, com os motivos, em `degraded_methods` (ao lado de `optional`) em
`canonical_metadata.pddl_toolbox_availability`, e o log diz que o método
*vai* rodar degradado. As chamadas são filtradas pelo documento (#859): uma
imagem de DOCX traz os próprios bytes e uma fórmula de DOCX não é renderizada,
então nenhuma das duas é listada; os spans da camada de texto só são lidos num
PDF com `INLINE_MATH_DETECTION=fonts`; uma tabela só é recortada quando é
lida de uma imagem e não é montada a partir do próprio texto. `optional` é a
mesma lista por documento, então um método sem chamada aparece com lista
vazia, e `document_filtered: true` diz que o relatório foi filtrado (a chave
fica ausente quando não foi). Cada passo é
dono do predicado que responde "este documento fará a chamada"
(`pictures_need_crop`, `tables_for_enrichment`, `formula_recognition_calls`,
`formula_regions_need_render`, `inline_math_reads_spans`,
`table_enrichment_reads_spans`), então o gate e o passo compartilham uma única
fonte de verdade. `evaluate` sem manifesto não tem documento para filtrar e
informa toda chamada opcional, com `document_filtered` falso e o log dizendo
*pode*.

O relatório entregue é cumulativo entre replans e retomadas (#996): um manifesto
posterior acrescenta chamadas, e uma entrada do primeiro plano nunca é
removida. A decisão congela `optional_evidence` a partir do snapshot do plano,
então atualizar o relatório não lê o catálogo nem a rede. Novas entradas
degradadas são logadas de forma incremental. Quando essa evidência não existe
(checkpoint anterior a 0.3.48, `TOOLBOX_AVAILABILITY_GATE=off` ou catálogo
indisponível), as novas chamadas ainda são listadas, mas não recebem veredito
de disponibilidade, e `report_partial_reason` nomeia a evidência ausente.
`document_filtered` descreve a decisão original; um relatório cumulativo pode
conter entradas por documento e por método, então é um limite superior, não um
registro de execução.

O snapshot é lido do endpoint primário dos clientes de capacidade: o primeiro
de `TOOLBOX_BASE_URLS`, ou então `TOOLBOX_BASE_URL`. Toda chamada de capacidade
vai primeiro para ele, e os clientes não o conferem por conta própria; eles
conferem o catálogo de um secundário antes de fazer failover para ele
(ADR-0006). A leitura do catálogo não tem failover: o snapshot de um secundário
admitiria métodos que a execução ainda manda para o primário. Quando o catálogo
do primário não pode ser lido, o gate falha fechado, como descrito abaixo.

O gate lê **somente** o catálogo do primário, de propósito. Endpoints
secundários são deploys independentes, não réplicas: o SDK confere o catálogo
de um secundário antes de fazer failover para ele na execução, mas o gate nunca
une os catálogos. Com `TOOLBOX_BASE_URLS` cujos deploys publicam conjuntos
diferentes de capacidade/provider, um método que o secundário poderia servir
ainda é descartado quando o primário não o publica. Essa é a política
conservadora já registrada em `toolbox_gate._catalog_endpoint` (#429). A
auditoria da #938 a manteve. Produção fixa `TOOLBOX_BASE_URL` e
`TOOLBOX_BASE_URLS` vazio. Staging usa por padrão a Toolbox local do host, mas
não sobrescreve a lista, então um `.env` herdado pode acrescentar secundários
independentes; um operador que dependa de primary-only precisa mantê-la vazia.
A arquitetura pretende réplicas compatíveis atrás de um balanceador
(ADR-0006), mas esses arquivos provam um endpoint por padrão, não o balanceador
nem o estado vivo dos servidores. Se a lista não estiver vazia, o gate continua
lendo o primeiro endpoint e a limitação documentada se aplica; um teste fixa
que uma capacidade do secundário não admite um método que o primário não
publica.

| `TOOLBOX_AVAILABILITY_GATE` | Efeito |
|---|---|
| `enforce` (padrão) | O snapshot decide o que o problema oferece. Métodos cujos requisitos ele não publica são descartados pelo planejador, e o mesmo vale para todo método com requisitos da Toolbox quando o catálogo não pode ser lido e o último snapshot válido tem mais de `TOOLBOX_CATALOG_STALE_SECONDS` (falha fechada). O gate só registra a decisão no log e em `canonical_metadata.pddl_toolbox_availability` |
| `off` | Sem verificação; interruptor de emergência. Todo método roda como se o catálogo oferecesse tudo |

O antigo modo `observe` foi removido quando o snapshot virou a entrada do
problema (#809). Uma execução ainda configurada com `observe` cai no padrão,
`enforce`. Qualquer outro valor, inclusive um erro de digitação, também cai em
`enforce` e é reportado uma vez por processo, para que um interruptor de
emergência digitado errado não desligue a verificação em silêncio.

Um checkpoint de plano mantém a decisão sob a qual foi criado. Um job retomado
de um plano criado sob o antigo `observe` mantém `offered: null` no metadado,
então seus replanejamentos continuam oferecendo todo requisito; apague o
checkpoint de plano para replanejar sob o snapshot. A retomada registra a
divergência entre o modo do checkpoint e o modo efetivo da execução.

Para reproduzir as evidências de produção exigidas antes de ativar `enforce`,
siga [toolbox_availability_validation.pt-br.md](toolbox_availability_validation.pt-br.md).

### 4.4 Tests

- **Unit** (mock respx): em `libs/sdk/tests/clients/`, como os testes de cliente existentes — verifica o
  mapeamento de erros HTTP para exceções tipadas e o envio do provider.
- **E2E** (marcador `e2e`): no estilo de `tests/test_toolbox_e2e.py` — contra
  `TOOLBOX_BASE_URL` real; é ignorado se a variável não estiver definida.

### 4.5 Exemplo concreto: `media.inspect`

A capacidade `media.inspect` (provider `pure-media-inspect`, PR
`A11yDevs/acessilia-toolbox#33`) é consumida no core com o padrão do Cenário B:

- **Cliente:** `acessilia_sdk.toolbox.clients.ToolboxMediaInspectClient`
  (`ToolboxMediaInspectClient` → `POST /v1/capabilities/media.inspect:execute`).
- **Wrapper no core:** `libs/core/src/acessilia_core/toolbox/media_inspect.py` (`inspect_source_media`)
  chama só a Toolbox; não há fallback local (ADR-0003, F3 da #150). Ele recebe
  a `ToolboxConfig` da execução: com `media_inspect_enabled` falso
  (`TOOLBOX_MEDIA_INSPECT_ENABLED=false`), devolve `None` sem chamar a Toolbox,
  e uma falha na Toolbox levanta `ToolboxError`.
- **Integração:** o `libs/core/src/acessilia_core/pipeline/preflight.py` (`_inspect_media`, que o
  `PddlAccessibilityOrchestrator.execute()` roda primeiro) chama `inspect_source_media()` **antes** da extração e usa três sinais:
  - `document_genre` (`pure-media-inspect` 1.1.0+): um PDF informado como
    `presentation` é extraído só pelo provider configurado (sem fusão dual) e
    estruturado slide a slide pela `document.structure.arrange@1`
    (`libs/core/src/acessilia_core/manifest/toolbox_structure_arrange.py`): um H1 para a
    apresentação, um H2 "Slide N de T: <título>" (ou "Slide N de T") por slide,
    ordem de leitura restrita a cada slide. Um slide cujas imagens cobrem ao
    menos `SLIDE_VISUAL_COVERAGE` (0,5) dele (a união delas, sem contar um fundo
    de página inteira) e cujo texto está sobre essas imagens (o texto ao lado
    cobre no máximo 5% do slide) vira uma imagem do slide inteiro, descrita com o
    prompt de página em vez de lida como texto; o texto substituído fica em
    `metadata.replaced_text`. Um slide do qual nada foi extraído também vira uma.
    Um elemento que o extrator leu atravessando dois slides é antes separado
    em um elemento por slide, nas posições de caractere da sua proveniência,
    antes do refinamento da ordem de leitura, de modo que cada parte é
    ordenada pela sua própria caixa no seu slide. Só elementos de texto sem
    filhos são separados, e só quando as posições cobrem todo o texto; caso
    contrário o elemento fica inteiro. Um slide cujo único texto, fora o
    título e os cabeçalhos e rodapés, veio dessa separação também é lido como
    uma imagem, com o texto separado guardado em `replaced_text`.
    Num slide lido como texto, um rótulo cujo centro está sobre uma imagem que
    cobre menos de 95% do slide (uma maior é o fundo) é incorporado a ela: sai
    do texto corrido, fica em `metadata.figure_labels` da imagem (ids em
    `metadata.figure_label_ids`) e a descrição da imagem o transcreve no lugar.
    Um rótulo é um parágrafo, cabeçalho ou título com no máximo três palavras de
    três letras ou mais que não se lê como frase (terminando em `.`, `!` ou `?`,
    ou com `: `); legendas, fórmulas, tabelas e itens de lista ficam. Um rótulo
    extraído como parágrafo a até 8% do slide em volta de uma imagem (de
    qualquer lado, medido da caixa original da imagem) também é incorporado, e
    a caixa da imagem cresce para cobri-lo, de modo que o recorte descrito pelo
    modelo de visão o mostra; um cabeçalho só é incorporado quando está sobre a
    imagem. Um rótulo ou legenda que atravessa várias imagens lado a lado (uma
    linha de legenda lida através das colunas delas) as funde na primeira
    (`metadata.merged_picture_ids`); uma frase fica. Uma legenda só é
    incorporada nesse caso, ou quando está sobre ou ao lado de uma imagem
    fundida e atravessa a largura dela (`SLIDE_FOLD_FIGURE_LABELS`). Se a
    imagem ficar sem descrição, seus rótulos voltam ao slide como parágrafos
    depois dela. O texto que uma imagem do slide inteiro substituiu volta do
    mesmo modo, independentemente dessa configuração. Em qualquer caso, o
    cabeçalho do slide fica fora do refinamento da ordem de leitura, para que
    nenhuma imagem passe à frente dele.
    Uma Toolbox sem o campo, ou uma inspeção que falhou, significa documento.
  - `requires_visual_inspection`, para injetar um elemento `picture` de página
    inteira quando a entrada é imagem isolada sem blocos visuais — garantindo a
    audiodescrição pelo VisionAgent.
  - `page_count` com `page_count_source` (`artifact/media-inspection@1`,
    `pure-media-inspect` 1.0.0+): um PDF cuja contagem veio do `pymupdf` e
    passa de `MAX_PAGES` é recusado antes da extração estrutural. Qualquer
    outra origem (`content_stream_scan`, `pillow`, `null`), um campo ausente ou
    uma inspeção que falhou pula essa checagem antecipada; o limite continua
    aplicado sobre o manifesto extraído.

  O sinal só alimenta essa heurística, então uma falha da etapa (qualquer
  exceção, não só `ToolboxError`) não derruba o job: o processamento segue sem
  ele, registra um aviso no log e grava o resultado em
  `manifest.extractor.configuration` (`media_inspection`: `toolbox`, `disabled`,
  `source_missing` ou `failed`, mais `media_inspection_error` com a causa, e os
  `media_facts` derivados: `document_artifact`, `scene_artifact` e a
  `artifact_nature` de uma página de documento). A inspeção bruta fica no
  checkpoint de mídia; o manifesto registra só os fatos derivados que o método
  planejado de imagens lê (#847), não a inspeção bruta. O status e o tipo
  do erro, sem a mensagem, também chegam ao documento em
  `canonical_metadata.pddl_media_inspection` (`{"status": ..., "error": ...,
  "document_genre": ..., "genre_signals": [...]}`).

  Uma execução degradada por falha **não é cacheada** (o payload leva
  `cacheable: false`): do contrário, uma indisponibilidade transitória da
  Toolbox repetiria uma imagem isolada sem audiodescrição depois que a Toolbox
  voltasse.

  O mesmo vale para as imagens e tabelas que uma falha deixou sem descrição ou
  sem leitura. Elas são contadas por motivo em
  `canonical_metadata.pddl_visual_failures`
  (`{"pictures": {"model_failed": 1, "crop_unavailable": 2}, "tables": {"model_failed": 1}}`,
  `null` quando nada falhou): `model_failed` quando o modelo de visão ou o
  agente de dados não respondeu, `crop_unavailable` quando a Toolbox não
  conseguiu renderizar o recorte. Uma imagem conta qualquer que seja o tipo do
  elemento, já que os placeholders de um documento majoritariamente visual
  também são descritos; o motivo fica em `metadata.vision_failure_reason`, e o
  de uma tabela em `metadata.table_read_failure`. O documento informa quantas
  imagens não puderam ser descritas e quantas tabelas não puderam ser lidas.
  Uma resposta vazia não é registrada como tal: o contrato de saída a rejeita
  antes de qualquer fold, então a tentativa vira `model_failed` como qualquer
  falha sem resposta, e conta. Uma leitura de tabela recusada por ser pior que
  a tabela é resposta do modelo, então não conta nem impede o cache. Uma
  entrada em cache que registra falha não é reaproveitada, e uma nova execução
  ainda degradada a descarta.

  Antes de uma imagem, uma tabela ou a conferência de uma região de fórmula ficar
  assim, o seu estágio tenta mais uma vez: depois de `VISION_RETRY_PASS_DELAY_SECONDS`
  (60), os objetos sem resposta utilizável são enviados de novo, um de cada vez. Não há
  espera quando todas as imagens ou regiões de fórmula tiveram resposta, só que inválida
  ou cortada, porque o modelo está no ar; as tabelas sempre esperam. Uma
  conferência de fórmula cuja resposta foi cortada não é. As regiões de fórmula que
  continuam sem conferência aparecem, com as páginas, nos `avisos` do job, no e-mail
  de resultado e no Telegram. Um provedor que
  continua falhando não é chamado para
  cada objeto: depois de `VISION_BREAKER_THRESHOLD` (3) chamadas seguidas sem
  resposta utilizável, as demais chamadas de imagem, fórmula e tabela do job
  são puladas e registradas como `model_failed`, com
  `metadata.vision_failure_detail` do elemento, no manifesto, informando que
  foram puladas (o documento entregue leva só `vision_failure_reason`). A primeira
  chamada da segunda passada passa mesmo assim, para testar se o provedor
  voltou.

Os predicados PDDL `media_inspected`/`media_profile_classified` pertencem ao
domínio da Toolbox; no core o sinal é consumido apenas como heurística de
enriquecimento e não entra no problema de planejamento.

---

## 5. Configuração (variáveis de ambiente)

Definidas em `backend/config/settings.py` e documentadas em `.env.example`:

Uma variável de provider vazia (por exemplo `TOOLBOX_PROVIDER=`) usa o padrão listado abaixo, em todas as `TOOLBOX_*_PROVIDER` e em `FUSION_SECONDARY_PROVIDER`.

| Variável | Padrão | Descrição |
|---|---|---|
| `TOOLBOX_BASE_URL` | `http://localhost:8002` | URL base do serviço; em produção, o balanceador na frente das réplicas (ADR-0006) |
| `TOOLBOX_BASE_URLS` | *(vazio)* | URLs, separadas por vírgula, de deploys independentes da Toolbox, tentadas em ordem pelos clientes de capacidade; o gate de disponibilidade lê o catálogo da primeira; vazio significa só `TOOLBOX_BASE_URL` |
| `TOOLBOX_PROVIDER` | `docling` | Provider principal de extração: `docling` ou `mineru`. O serviço não inicia com outro |
| `TOOLBOX_API_KEY` | *(vazio)* | Chave para `Authorization: Bearer` |
| `TOOLBOX_AVAILABILITY_GATE` | `enforce` | Gate de disponibilidade: `enforce` ou `off`; o removido `observe` cai em `enforce` (seção 4.3) |
| `TOOLBOX_CATALOG_REFRESH_SECONDS` | `60` | Por quanto tempo um snapshot do catálogo é reutilizado |
| `TOOLBOX_CATALOG_STALE_SECONDS` | `900` | Por quanto tempo o último snapshot válido é servido quando o catálogo não pode ser lido |
| `TOOLBOX_TIMEOUT_SECONDS` | `3600` | Timeout das requisições para os clientes de capacidade que não declaram o próprio |
| `TOOLBOX_STRUCTURE_TIMEOUT_SECONDS` | `600` | Timeout HTTP por tentativa do `document.structure.extract`; acompanha o timeout de 600 s dos providers da Toolbox |
| `TOOLBOX_EXTRACTION_TIMEOUT_SECONDS` | `1500` | Orçamento total de parede da etapa de extração: upload, retries, failover e os dois providers. Retries/failover não o estendem, e um job cancelado aguarda no máximo esse tempo pela thread de extração. No modo dual, depois que o primário respondeu, o secundário recebe só o tempo que sobra, menos uma reserva para a fusão (no máximo 60 s e no máximo um décimo do orçamento): um secundário que não responde nesse tempo degrada a extração para o primário em vez de falhá-la (#603). A fusão recebe então o tempo que sobra até o fim do orçamento, menos uma margem para gravar o resultado (no máximo 5 s e no máximo um centésimo do orçamento); uma fusão que o ultrapassa falha o job com um timeout tipado (#804) |
| `TOOLBOX_CANCEL_TIMEOUT_SECONDS` | `5` | Orçamento de parede do lote de cancelamentos remotos de melhor esforço quando um job é cancelado, incluindo o fechamento do cliente HTTP. Um cancelamento que falha ou atrasa é registrado como `failed`, sem retry indefinido |
| `JOB_RESUME_ON_RESTART` | `true` | Retoma um job interrompido por reinício a partir do último checkpoint durável do pipeline. Com `false`, ele é marcado como interrompido, exigindo reenvio, como antes da #407 |
| `LOGICAL_COMMITMENT_PILOT` | `false` | Experimental: um job novo grava cada reconhecimento de fórmula como compromisso lógico, sem a reserva pelo modelo de visão. Veja [o piloto](logical-commitment-pilot.pt-br.md) |
| `CORE_PLANNING_MANIFEST_WRITES` | `true` | Um job novo grava o manifesto de planejamento no contrato próprio do Core. Desligue antes de voltar a uma versão que não sabe lê-lo. Veja [o manifesto de planejamento do Core](core-planning-manifest.pt-br.md) |
| `TOOLBOX_RETRIES` | `1` | Novas tentativas no mesmo endpoint após timeout ou instância indisponível (502/503/504), nas capacidades que o contrato da Toolbox marca como idempotentes (todas menos `dataset.sample`); uma chamada não idempotente tem uma tentativa e nenhum failover (#406). `0` as desliga (ADR-0006). O timeout também é retentado, então o pior caso de uma chamada pendurada é `TOOLBOX_TIMEOUT_SECONDS × (TOOLBOX_RETRIES + 1)` por endpoint de `TOOLBOX_BASE_URLS` (2 h por endpoint com os padrões) |
| `TOOLBOX_RETRY_BACKOFF_SECONDS` | `0.5` | Base do backoff exponencial entre as tentativas, com jitter |
| `TOOLBOX_USE_ARTIFACT_STORE` | `true` | Envia o arquivo para `/v1/artifacts` antes de extrair, quando os clientes compartilham uma implantação. Com endpoints independentes em `TOOLBOX_BASE_URLS`, o arquivo vai diretamente em cada chamada (ADR-0013); uma falha transitória do upload (timeout, indisponibilidade) também recai no envio direto |
| `TOOLBOX_USE_REMOTE_CACHE` | `true` | Usa o cache remoto (`no_cache=false`) |
| `TOOLBOX_MEDIA_INSPECT_PROVIDER` | `pure-media-inspect` | Provider da capacidade `media.inspect` |
| `TOOLBOX_TEXT_NORMALIZE_PROVIDER` | `docstruct-text` | Provider de `document.text.normalize@1` para `norm-fix`, sem fallback local; ao mudar configuração no mesmo id/versão, incremente `PROCESSING_MODEL_REVISION` ([política](architecture/norm-fix-consumer.pt-br.md)) |
| `TOOLBOX_UNICODE_REPAIR_PROVIDER` | `docstruct-text` | Provider de `document.text.repair_unicode@1` para `unicode-repair`, sem fallback local (#1118); chave dedicada, não compartilhada com `TOOLBOX_TEXT_NORMALIZE_PROVIDER` |
| `TOOLBOX_MEDIA_INSPECT_ENABLED` | `true` | Executa `media.inspect` na Toolbox ou pula a etapa. Não há fallback local: com `false`, a etapa é pulada; uma falha na Toolbox é registrada no log e no manifesto, o processamento segue sem o sinal de imagem isolada e o resultado degradado não é cacheado |
| `SLIDE_VISUAL_COVERAGE` | `0.5` | Fração do slide que as imagens precisam cobrir para um slide de apresentação (`document_genre=presentation`) ser descrito como uma imagem em vez de lido como texto |
| `SLIDE_FOLD_FIGURE_LABELS` | `true` | Num slide de apresentação lido como texto, incorpora à imagem o texto curto sobre ela ou logo em volta (fundindo as imagens que uma linha de legenda atravessa), cuja descrição o transcreve no lugar |
| `TABLE_VISUAL_REVIEW` | `true` | Relê a partir da imagem uma tabela que voltou com a forma errada (linhas colapsadas em uma célula por coluna, ou todas as células duplicadas), ou que é só uma imagem (sem texto sob ela, no máximo 10 por documento), e usa a nova leitura quando ela é a mesma tabela mais bem lida |
| `OBJECT_MARKERS_ENABLED` | `false` | Envolve cada imagem descrita, tabela e fórmula dos formatos entregues (HTML, TXT e seu áudio, DOCX, PDF/UA) em parágrafos `[rótulo]` … `[/rótulo]`, com rótulos no locale do servidor; um job pode sobrescrever pelo campo `object_markers` do `POST /api/v1/jobs` |
| `TOOLBOX_PDF_UA_PROVIDER` | `pandoc-pdf-ua` | Provider da capacidade `document.export.pdf_ua@2` |
| `TOOLBOX_PDF_UA_ENABLED` | `true` | Renderiza o PDF/UA na Toolbox (Pandoc + TeX Live fixados) ou pula a etapa. Não há fallback local: com `false`, o worker pula o formato sem erro; uma falha na Toolbox é reportada como erro de exportação opcional |
| `TOOLBOX_PDF_UA_TIMEOUT_SECONDS` | `660` | Tempo máximo de espera pela Toolbox antes de reportar erro de exportação opcional. Uma requisição cobre todas as renderizações do PDF, que dividem 600 s na Toolbox: mantenha acima de 600, assim como o tempo de leitura de qualquer proxy no caminho |
| `TOOLBOX_PDF_UA_MATH_BISECT_BUDGET` | `8` | Renderizações que a Toolbox pode gastar, depois da primeira, para mostrar como texto só as fórmulas que o LaTeX recusa (no máximo 8; um valor maior conta como 8). `1` passa direto para todas as fórmulas em texto, e `0` falha a exportação quando uma fórmula é recusada |
| `TOOLBOX_PDF_VALIDATE_PROVIDER` | `verapdf` | Provider da capacidade `pdf.validate.pdf_ua` |
| `TOOLBOX_PDF_VALIDATE_ENABLED` | `true` | Audita o PDF/UA com o veraPDF (PDF/UA-1) na Toolbox. O e-mail de resultado resume as regras não atendidas e o relatório completo vai no pacote ZIP; com `false`, não há auditoria; uma falha na Toolbox não impede a entrega e o e-mail diz que a auditoria ficou indisponível |
| `TOOLBOX_PDF_VALIDATE_TIMEOUT_SECONDS` | `330` | Tempo máximo de espera pela validação, acima do `timeout_hint_seconds` da capacidade (300) |
| `PDF_UA_AUDIT_MAX_RULES` | `10` | Regras não atendidas listadas no e-mail; as demais ficam só no relatório do pacote |
| `TOOLBOX_DOCX_PROVIDER` | `pandoc-docx` | Provider da capacidade `document.export.docx@2` |
| `TOOLBOX_DOCX_ENABLED` | `true` | Renderiza o DOCX na Toolbox (Pandoc fixado) ou pula a etapa. Não há fallback local: com `false`, o worker pula o formato sem erro; uma falha da Toolbox é reportada como erro de exportação opcional |
| `TOOLBOX_DOCX_TIMEOUT_SECONDS` | `300` | Tempo máximo de espera pela renderização na Toolbox antes de reportar erro de exportação opcional |
| `TOOLBOX_CANONICAL_PREPARE_PROVIDER` | `docstruct-canonical` | Provider de `document.canonical.prepare@1`, que monta as páginas e o documento canônico. Todo job a chama e não há fallback local: uma falha falha o job, e o `/ready` exige esse provider |
| `TOOLBOX_CANONICAL_PREPARE_TIMEOUT_SECONDS` | `60` | Prazo de cada chamada de montagem; um documento usa uma ou duas |
| `TOOLBOX_CANONICAL_EXPORT_PROVIDER` | `docstruct-export` | Provider de `document.export.canonical@1`, que renderiza TXT e HTML. Os dois são sempre exportados e não há fallback local: uma falha falha o job, exceto um HTML grande demais para a requisição, que fica de fora com um aviso, e o `/ready` exige este provider e o armazenamento de artefatos do endpoint |
| `TOOLBOX_CANONICAL_EXPORT_TIMEOUT_SECONDS` | `120` | Tempo máximo de espera pela exportação TXT ou HTML antes de o job falhar. Uma requisição pode ocupar até 96 MiB: a do HTML leva as imagens embutidas e a do TXT não. Um documento acima disso é entregue sem o HTML |
| `FUSION_MODE` | `single` | `single` (um provider) ou `dual` (dois providers + fusão) |
| `FUSION_SECONDARY_PROVIDER` | `mineru` | Provider secundário para `FUSION_MODE=dual`: `docling` ou `mineru`, conferido na inicialização nos dois modos |
| `TOOLBOX_PAGE_OCR_PROVIDER` | `qwen3-vl-8b` | Transcrição VLM de página inteira (`document.ocr.page`) |
| `TOOLBOX_ADJUDICATE_PROVIDER` | `qwen3-vl-8b` | Juiz pareado / transcrição de região (`document.adjudicate.*`) |
| `TOOLBOX_TABLE_PROVIDER` | `qwen3-vl-8b` | Regeração de tabelas para o especialista de tabelas (`table.recognize`) |
| `TOOLBOX_ORIENTATION_PROVIDER` | `rapidocr-orient` | Detecção de rotação (`image.page.orient`) |
| `FUSION_JUDGE_MAX_PAGES` | `5` | Páginas por documento que o juiz VLM pode verificar em `FUSION_MODE=dual`: só as que o roteador determinístico não decide (os dois providers acharam tabela ou fórmula) e que divergem, das menos similares para as mais. O veredito é registrado, não aplicado; uma discordância é um aviso técnico. `0` desliga o juiz |
| `FUSION_APPLY_PAGE_ROUTES` | `true` | Em `FUSION_MODE=dual`, usa a página do provider secundário onde o roteador determinístico a prefere (tabelas, fórmulas, página primária quase vazia); o texto corrido fica com `TOOLBOX_PROVIDER`. `false` mantém todas as páginas do provider primário |
| `FUSION_CANDIDATE_TOOLBOX_ENABLED` | `false` | **Descontinuada, sem efeito** (#804); será removida numa versão futura. Com `FUSION_MODE=dual`, a fusão vem sempre de `document.fusion.candidate@1`, da Toolbox, e o Core não tem fusão local: uma Toolbox sem a capacidade, uma falha ou uma resposta fora do contrato encerra o job com erro tipado. O contrato aceita pedidos de até 8 MiB, com 20.000 elementos e 2.000 páginas por provedor. Defini-la como `false` registra um aviso na inicialização. Um job em modo duplo que uma versão anterior fundiu localmente refaz a extração quando é retomado; um reinício automático o suspende, porque não admite chamada nova |
| `TOOLBOX_FUSION_CANDIDATE_PROVIDER` | `docstruct-fusion` | Provider para a capacidade `document.fusion.candidate` |

> `TOOLBOX_USE_ARTIFACT_STORE` e `TOOLBOX_USE_REMOTE_CACHE` afetam diretamente o
> fluxo de extração: com o artifact store ativo e uma única implantação, o core
> envia o arquivo uma vez e reutiliza o `artifact_id`; com vários endpoints
> independentes, ou após uma falha transitória do upload, ele envia o arquivo em
> cada chamada de extração, então o `artifact_id` fica `null` e as etapas
> seguintes (fusão, text spans) reenviam o arquivo. Com o cache remoto ativo, a
> Toolbox pode responder a partir do `cache_key` sem reprocessar.
>
> Quando a Toolbox responde `ToolboxArtifactNotFound` para um `artifact_id`
> armazenado (expirado, ou armazenado por outra implantação), o extrator envia
> o arquivo-fonte novamente a esse provider, primário ou secundário, em vez de
> falhar ou degradar, como faz a fusão dual do SDK. Os providers que precisaram
> disso ficam na configuração da execução como `artifact_fallbacks` (#902).
>
> No piloto verificado (`TOOLBOX_VERIFY_AUTHORITY=true`) nenhum dos dois caminhos
> reenvia o arquivo-fonte: um artifact ausente faz aquele provider falhar ou
> degradar em vez de enviar o arquivo, e a fusão recusa rodar sem `artifact_id`
> (#1202, #1203).
>
> Em `FUSION_MODE=dual`, uma falha de provider de qualquer um dos dois degrada
> a extração para o outro: timeout, indisponibilidade, um erro HTTP não mapeado
> (como 500) ou uma violação de contrato. A violação de contrato é específica do
> provider nas duas formas: a levantada pelo transporte (HTTP 422, JSON
> inválido, `status` diferente de `succeeded`) e a levantada pela validação do
> envelope no core (resposta que não é objeto, com `status` diferente de
> `succeeded`, sem objeto `document` ou com `provenance` que não seja objeto).
> É a mesma classificação que o `extract_dual_payloads` do core aplica. O documento
> degradado leva um aviso técnico (`extraction_degraded`,
> `extraction_failures`) e não é cacheado. Uma recusa do próprio documento que
> nenhum provider resolveria (por exemplo, mídia não suportada, entrada
> inválida ou autenticação) é permanente: pelo primário, derruba o job. Pelo
> secundário, degrada quando o resultado do primário está em mãos; quando o
> primário falhou, ela é levantada com a falha do primário como causa. Um
> primário permanente falha antes de o secundário ser tentado. Se as duas
> falhas forem de provider, o core levanta um `ToolboxUnavailable` com as duas
> causas. Quando ao menos uma causa não for exclusivamente timeout ou
> indisponibilidade (uma violação de contrato, um erro HTTP não mapeado como
> 500, ou uma recusa de capacidade/catálogo), a mensagem compartilhada do SDK
> diz que nenhum provider completou a requisição em vez de afirmar que nenhum
> endpoint estava disponível (#700). A mensagem não afirma que o provider
> executou a capacidade; as causas tipadas mantêm essa distinção. O contexto do
> core é a extração, mas a exceção é genérica e usada por outras operações.
>
> O caso de `status` é o que um cliente injetado ou duck-typed pode produzir; o
> transporte real rejeita uma resposta com `status` diferente de `succeeded`
> antes de chegar ao guard do core, como uma violação de contrato própria.

---

## 6. Fluxo completo (core → Toolbox)

```
service.py: _build_orchestrator()
  └─ PddlAccessibilityOrchestrator(extractor_backend="toolbox")
       └─ ToolboxManifestExtractor (libs/core/src/acessilia_core/manifest/toolbox_extractor.py)
            ├─ [artifact store, uma implantação] upload_artifact() → /v1/artifacts
            │    (falha transitória → envio direto)
            ├─ extract_structure(artifact_id=... | file_path=..., use_remote_cache=...)
            └─ [dual] extract_structure() secundário → fusão, ou degrada para um provider
                 → POST /v1/capabilities/document.structure.extract:execute
                 → ToolboxExtraction (configuration: toolbox_base_url, provider, artifact_id, cache_key)
       └─ InformationalStructuralAgent.process() → manifest
       └─ PlannerAgent → ExecutorAgent (MethodRegistry)
```

---

## 7. Referências de código

- `libs/sdk/src/acessilia_sdk/toolbox/` — registro de capacidades, transporte, classe base dos clientes, failover, artefatos e hierarquia de exceções (SDK)
- `libs/sdk/src/acessilia_sdk/toolbox/clients/` — um cliente por família de capacidades; `layout.py` é o modelo do Cenário B
- `libs/core/src/acessilia_core/toolbox/toolbox_client.py` — `make_toolbox_client` (clientes do SDK configurados a partir da `ToolboxConfig` da execução); erros, clientes e transporte são importados diretamente de `acessilia_sdk.toolbox`
- `clients/structure.py`, `clients/artifact.py`, `clients/dataset.py` — extração de estrutura, armazenamento de artefatos e as rotas de datasets
- `libs/core/src/acessilia_core/toolbox/toolbox_math_tools.py` — a política do core sobre o cliente de matemática: uma entrada rejeitada dá resultado vazio, uma capacidade indisponível levanta `MathCapabilityUnavailable` (ADR-0007); ler os dois formatos de documento do `math.recognize@1` é o `clients.math.recognized_formulas` do SDK
- `libs/core/src/acessilia_core/toolbox/media_inspect.py`, `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py`, `libs/core/src/acessilia_core/export/canonical_export.py` (`export_canonical`) — quando chamar `media.inspect`, `pdf.validate.pdf_ua` e as exportações (flags de habilitação, cache remoto), logs e o resumo do e-mail; cada chamada é um método de cliente do SDK
- `clients/page_ocr.py` — `document.ocr.page` (VLM de página inteira)
- `clients/adjudicate.py` — `document.adjudicate.page` / `.region`
- `clients/orientation.py` — `image.page.orient`
- `libs/core/src/acessilia_core/manifest/toolbox_extractor.py` — `ToolboxManifestExtractor`
- `libs/core/src/acessilia_core/pipeline/fusion.py` — `extract_fused()` (fusão dual)
- `backend/config/settings.py` — configuração da Toolbox
- `docs/drbench.pt-br.md` — benchmark de providers (Docling vs MinerU)

### 7.1 Capacidades adicionadas para o Dr.DocBench (PR #125)

| Capacidade | Cliente | Providers | Finalidade |
|---|---|---|---|
| `document.ocr.page` | `ToolboxPageOcrClient` | `qwen3-vl-8b` | Transcrição VLM de página inteira — a fonte B do híbrido de página |
| `document.adjudicate.page` | `ToolboxAdjudicateClient` | `qwen3-vl-8b` | Juiz pareado entre duas transcrições candidatas (as duas ordens, debiasing de posição); usado pelo método `vlm-pairwise-judge` |
| `document.adjudicate.region` | `ToolboxAdjudicateClient` | `qwen3-vl-8b` | Transcrição exata de um recorte de região, convertida em decisão do differ |
| `table.recognize` | `ToolboxTableClient` | `qwen3-vl-8b` | Gerações HTML (greedy e com semente) de um recorte de tabela, para o especialista de tabelas |
| `image.page.orient` | `ToolboxOrientationClient` | `rapidocr-orient` | Detecção de rotação 0/90/180/270 |

Os registros de provider vivem no repositório da Toolbox; a configuração de job
do Dr.DocBench que os espelha é
`scripts/bench/slurm/providers-config-vlm.yaml`.

O `mineru-hyb` (MinerU 3.x, `backend=hybrid-engine`) está registrado como
provider de `document.structure.extract` / `document.layout.analyze` /
`document.ocr`. É a fonte B da melhor submissão dentro do método do artigo
(`differ-v15-hyb`, EvalAI 70.37): o ganho real no test veio da ordem de leitura
(+16.4) com essa fonte, não do TEDS.

O serviço não o aceita mais, nem como primário nem como secundário
([#1262](https://github.com/A11yDevs/acessilia/issues/1262)): ele transcreve a
página com um modelo de visão, e reconhecer conteúdo exige um plano. Uma execução
nova do benchmark pelo serviço com `mineru-hyb` exige uma versão anterior. A tag
[`drbench-2026-snapshot`](https://github.com/A11yDevs/acessilia/tree/drbench-2026-snapshot)
tem o código e a configuração de providers do resultado publicado; o que não foi
fixado na época, como os pesos dos modelos, está listado em
[scripts/drbench/VERSIONS.md](../scripts/drbench/VERSIONS.md).

## Cancelamento durante a extração remota

O cancelamento pela API continua cooperativo: `run_blocking` aguarda a thread
em execução antes de remover arquivos que ela ainda pode usar. Enquanto o job
está em `cancelling`, o upload permanece protegido e o estado terminal aguarda
o fim da operação bloqueante. A fila pode iniciar um substituto sem aguardar essa
thread. A concorrência normal mantém o valor configurado N (um por padrão).
Durante a conclusão do trabalho cancelado, um substituto pode executar, mas o
total de callbacks ativos, incluindo os em cancelamento, nunca ultrapassa N+1.
O callback adicional pode ser um substituto normal, não necessariamente um job
cancelado. Ao atingir N+1, novos trabalhos aguardam um callback terminar,
mesmo que outro job seja cancelado. O ambiente deve reservar memória para essa
sobreposição limitada.

`GET /api/v1/jobs/{task_id}` informa `cancellation_requested_at` (segundos Unix),
`cancellation_elapsed_seconds` durante a espera, `remote_cancellation` com o
resultado de melhor esforço da Toolbox e uma etapa localizada que
explica o motivo. A página web mostra essa etapa na atualização normal.
A API persiste `cancelling` e o instante da solicitação antes de confirmar o
cancelamento; após reiniciar, a recuperação marca esse registro durável como
`cancelled` e preserva o timestamp. O contador é derivado na leitura e removido
para jobs terminais. O helper síncrono interno altera apenas a memória; seu
chamador é responsável pela persistência. Uma queda antes da confirmação da
API não está coberta por essa garantia.
Cancelar agora também pede à Toolbox para parar as operações ativas do job
(ADR-0019). O upload, a extração primária e a secundária carregam
`X-Acessilia-Task-Id`, `X-Acessilia-Operation-Id` e `X-Acessilia-Attempt-Id`; o
SDK mantém o id da operação entre retries/failover e dá um novo id de tentativa
a cada requisição HTTP. O SDK pede o cancelamento a todos os endpoints
configurados, pois um failover pode ter deixado a operação executando em outro
deployment, e a API agrega as respostas em um valor de melhor esforço
`remote_cancellation`: `none` (nenhuma operação ativa), `requested` (ao menos um
cancelamento aceito), `finished` (só trabalho que já tinha terminado),
`not_found` (todos os endpoints responderam que não conheciam a operação) ou
`failed` (uma resposta foi inconclusiva — timeout, `5xx`, orçamento esgotado —
ou o lote excedeu `TOOLBOX_CANCEL_TIMEOUT_SECONDS`, incluindo o fechamento do
cliente HTTP). Uma falha nunca é escondida pelo sucesso de outro endpoint ou de
outra operação, e um cancelamento que falha nunca vira erro do job, retry,
failover ou reenvio da entrada.

`requested` não é confirmação de que o provider parou de calcular. O registro
da Toolbox é em memória e por processo; um reinício, um endpoint independente
ou um balanceador que encaminhe o cancelamento para outra réplica podem
produzir `not_found`. Um retry idempotente mantém o id da operação, mas uma
Toolbox que rejeitou a operação antes da execução — por exemplo `503` por falta
de slot — o libera, para que o retry seja admitido quando houver capacidade; um
retry só se junta a uma operação que pode ter executado ou cujo resultado é
incerto. `cancelled` continua significando que o job local terminou. Trabalho
que um provider não consegue interromper pode continuar até terminar. Se o
cancelamento prevalecer na transição terminal do registro da Toolbox, nenhum
resultado de sucesso da operação é retido ou devolvido; gravações de
artefatos/cache já iniciadas podem permanecer e não são desfeitas. Cancelar não
é uma garantia de exclusão de dados. Consulte a
[ADR-0035](adr/0035-cancellation-publication-boundary.pt-br.md) e o
[guia mesclado de publicação](https://github.com/A11yDevs/acessilia-toolbox/blob/ddd6f8308cbe30cc0631f7d3c39b15031ddda7fc/docs/operation-identity.pt-br.md#artifact-publication-and-cancellation).
O resultado REST do dono/retries depende da identidade correspondente da
requisição, da réplica proprietária e da retenção da entrada. A correção do
consumidor SDK/Core está na [#1003](https://github.com/A11yDevs/acessilia/issues/1003):
a resposta remota de cancelamento ainda não é tipada, embora o registro local
do serviço já recuse novas operações para um job marcado como cancelado.

A thread de extração continua limitada por
`TOOLBOX_EXTRACTION_TIMEOUT_SECONDS` (padrão 1500 s), com
`TOOLBOX_STRUCTURE_TIMEOUT_SECONDS` (padrão 600 s) como timeout HTTP por
tentativa. O encerramento da fila aguarda operações ativas; o slot permanece
ocupado até o worker terminar e o resultado lógico cancelado não é entregue.
Isso não desfaz artefatos/cache persistidos. A checagem antecipada de
`MAX_PAGES` não muda.

Um reinício não perde mais um job que chegou a um checkpoint do pipeline. O core
grava checkpoints versionados e com hash da inspeção de mídia, do manifesto
extraído e enriquecido, do plano e de cada passo executado do plano em
`DATA_DIR/jobs/<task_id>/checkpoints`. A recuperação recoloca na fila um job em
`processing` com checkpoint utilizável e o orchestrator continua da última fase,
restaurando a etapa e o progresso que o usuário via e sem reenviar o e-mail de
confirmação; um job sem checkpoint ainda falha com a etapa em que estava. As
operações que o core já nomeia mantêm seu `operation_id` no diário SQLite, de
modo que uma fase reexecutada chega à Toolbox como a mesma operação e a Toolbox
se junta a ela em vez de executar o provider de novo. Um desligamento gracioso
mantém o job retomável: a API marca o desligamento antes de parar a fila, de
modo que o registro, o upload, os checkpoints e os ids de operação sobrevivem, e
um job recuperado esperando na fila ainda pode ser cancelado. Checkpoints e
linhas do diário são removidos quando o job termina e varridos após sete dias nos
demais casos. A ADR-0020 registra a decisão; `JOB_RESUME_ON_RESTART=false`
mantém o comportamento antigo.
