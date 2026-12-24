# acessilia-sdk

Acesso uniforme às capacidades do Acessilia.

> Também disponível em **inglês (EUA)**: [English version](README.md) — versão autoritativa.

## Camadas

```
core (backend)  →  acessilia-sdk  →  contrato HTTP da Toolbox
                         │
                         └──────→  acessilia-docstruct (algoritmos puros, no próprio processo)
```

- **O core decide o que fazer e quando; o SDK define como acessar uma
  operação; a Toolbox fornece onde e com quais recursos ela roda.**
- O SDK depende da Toolbox apenas pelo **contrato publicado** (IDs de
  capacidade, versões de manifesto, schemas de saída). Ele nunca importa
  `acessilia_toolbox`, e a Toolbox não depende do SDK.
- O SDK nunca importa o core (`backend`) e não lê settings nem variáveis de
  ambiente: a configuração é passada por quem o usa.
- O SDK não tem executores locais: capacidades operacionais rodam só na
  Toolbox ([ADR-0003](../../docs/adr/0003-remote-only-operational-capabilities.pt-br.md)).
  Ele pode chamar os algoritmos puros da docstruct no próprio processo.

## Instalação

O SDK depende do `httpx`, do Babel e do `acessilia-docstruct`, os algoritmos
puros do repositório ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.pt-br.md)).
`httpx` e Babel vêm de um índice de pacotes. O SDK e o docstruct não estão
publicados num índice: instale os dois a partir deste repositório, ou dos
wheels de release, **o docstruct primeiro**, porque o pip não consegue
resolvê-lo sozinho. Dentro do repositório, o uv o resolve pelo caminho.

```bash
pip install ./libs/docstruct ./libs/sdk
```

Publicar o SDK num índice exigiria publicar o docstruct nele antes.

## API pública

O `__all__` de cada módulo é a API pública do SDK ([ADR-0018](../../docs/adr/0018-core-uses-sdk-public-api.pt-br.md)); um nome fora dele é interno e pode mudar em qualquer release. Esta tabela o resume, e o `tests/test_public_api.py` a confere contra o `__all__` e confere que as tabelas em inglês e em português coincidem.

| Módulo | Símbolos |
|---|---|
| `acessilia_sdk.toolbox.capabilities` | `TOOLBOX_CAPABILITIES`, `ToolboxCapability`, `PROVIDER_DEFAULTS`, `ROUTE_PROVIDER_DEFAULTS`, `provider_default` — allowlist dos contratos da Toolbox e os providers padrão (só dados) |
| `acessilia_sdk.toolbox.transport` | `execute_capability` — único caminho para `POST /v1/capabilities/{id}:execute`; `require_capability`, `raise_for_error`, `auth_headers`, `media_type_for` |
| `acessilia_sdk.toolbox.client` | `ToolboxCapabilityClient` — base dos clientes por capacidade (conexões, header Bearer, provider, failover, `health`, `close`); `FailoverHook` |
| `acessilia_sdk.toolbox.config` | `ToolboxClientConfig`, `make_client` — toda a configuração de um cliente como valores explícitos (endpoints, chave de API, timeouts, retries, providers por `provider_key`, timeouts de exportação por `timeout_key`, hook de failover) e a factory que monta um cliente a partir dela |
| `acessilia_sdk.toolbox.clients` | `ToolboxAdjudicateClient`, `ToolboxArtifactClient`, `ToolboxAudioClient`, `ToolboxDatasetClient`, `ToolboxDocxClient`, `ToolboxDurableClient`, `ToolboxFusionCandidateClient`, `ToolboxLayoutClient`, `ToolboxMathClient`, `ToolboxMediaInspectClient`, `ToolboxOcrClient`, `ToolboxOperationClient`, `ToolboxOrientationClient`, `ToolboxPageOcrClient`, `ToolboxPdfClient`, `ToolboxPdfUaClient`, `ToolboxPdfValidateClient`, `ToolboxStructureClient`, `ToolboxTableClient`, `ToolboxTextNormalizeClient` — um cliente por família de capacidades; sem settings e sem logs; `client_timeout_keys` lista os timeouts próprios dos clientes para quem monta um ToolboxClientConfig |
| `acessilia_sdk.toolbox.text_normalization` | `TextTarget`, `TextObservation`, `NormalizationBatch`, `NormalizedBatch`, `NormalizationProvenance`, `normalization_batches`, `read_normalization`, `target_fingerprint`, `canonical_json`, `fingerprint`, `CAPABILITY`, `PROVIDER_VERSION`, `DOCSTRUCT_VERSION`, `SUPPORTED_RUNTIMES`, `MAX_TARGETS`, `MAX_PAYLOAD_BYTES` — DTOs imutáveis, lotes delimitados da requisição original, fingerprints do protocolo e validação estrita de observações/proveniência |
| `acessilia_sdk.toolbox.clients.adjudicate` | `page_judgement_probability` — o `pB` de uma resposta do `document.adjudicate.page`, ou `None` quando ausente ou fora de [0, 1] |
| `acessilia_sdk.toolbox.endpoints` | `ToolboxEndpoint`, `parse_endpoints`, `FAILOVER_ERRORS` — as instâncias da Toolbox que um cliente tenta, em ordem |
| `acessilia_sdk.toolbox.clients.pdf` | `RenderedPage` (o PNG de `ToolboxPdfClient.render` — ausente quando o render nada aplicou —, o recorte aplicado e o documento de resultado: `image@2` para `pdf.render@2`, o ramo aplicado ou no-op de `image@3` para `pdf.render@3`), `ClipOrigin`, `RENDER_MEDIA_TYPES` (as entradas que o `pdf.render` abre: PDF, PNG, JPEG), `RENDER_V2_VERSION`/`RENDER_V3_VERSION`, `check_renderable` (pré-valida um arquivo de entrada contra `RENDER_MEDIA_TYPES`), `validate_shrink_to` (se um número é um limite shrink_to utilizável: finito, maior que 0 e menor que 1), `raster_suffix` (o sufixo de upload de bytes PNG/JPEG), `downscale_image` (limita um PNG/JPEG via shrink_to do `pdf.render@3`, sem ler cabeçalho de imagem nem importar biblioteca de imagem); `ToolboxPdfClient.render` chama `pdf.render@2` a menos que receba shrink_to, raw_clip, clip_min_side ou clip_policy, que são do `pdf.render@3`; `ToolboxPdfClient.text_spans_by_page` lê as páginas `text-spans@1` de qualquer número de páginas, em chamadas de no máximo `TEXT_SPANS_MAX_PAGES` |
| `acessilia_sdk.toolbox.artifacts` | `ArtifactRef`, `download_artifact`, `read_artifact` — artefatos endereçados por conteúdo, seu download verificado e atômico para um arquivo e sua leitura verificada, com tamanho limitado, para a memória; `parse_reference` lê um documento `artifact/reference@1`; `artifact_endpoint_urls` e `one_artifact_endpoint` dizem se um id de artefato pode ser compartilhado entre clientes (só dentro de uma implantação, ADR-0013) |
| `acessilia_sdk.toolbox.reference` | `ArtifactReference`, `SCHEMA_ID`, `REQUIRED` — o `artifact/reference@1` publicado (ADR-0015), **gerado** a partir do schema da Toolbox pelo `scripts/generate_sdk_bindings.py` do core; nunca editado à mão |
| `acessilia_sdk.toolbox.catalog` | `fetch_catalog`, `read_catalog`, `CatalogSnapshot`, `Requirement`, `missing_requirements`, `CatalogCache` — o catálogo publicado, as verificações contra ele (que só restringem) e o cache do último snapshot válido |
| `acessilia_sdk.toolbox.vlm` | `vlm_gateway_base_url`, `vlm_provider_healthy`, `VLM_GATEWAY_PATH` — o gateway VLM da Toolbox, uma rota de chat compatível com OpenAI que não é capacidade, e a saúde do seu provider ([ADR-0012](../../docs/adr/0012-agents-reach-the-vlm-through-the-toolbox.pt-br.md)) |
| `acessilia_sdk.toolbox.errors` | `ToolboxError` e subclasses, incluindo `ToolboxUnavailable` (todos os endpoints falharam; `causes` lista cada falha) |
| `acessilia_sdk.operations.formula` | **Alias descontinuado** ([veja abaixo](#alias-descontinuado-da-cadeia-de-fórmulas)). `formula_chain` — recorta a caixa de uma fórmula (raw_clip do `pdf.render@3` com clip_min_side, nunca a página inteira), reconhece (`math.recognize@2` por referência de artefato, candidatos ordenados pela Toolbox), converte e verbaliza o candidato escolhido; cada passo é uma função própria (`crop_formula_region`, `recognize_formula`, `convert_formula`, `verbalize_formula`, e `speak_formula` para os dois) que informa um `Step` (capacidade, provider, parâmetros) e levanta os erros tipados sem alteração; `FormulaCrop`, `FormulaRecognition`, `FormulaText`, `FormulaSpeech`, `FormulaChain`, `raw_clip`, `FORMULA_CROP_DPI`, `FORMULA_CROP_MIN_SIDE` ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.pt-br.md)) |
| `acessilia_sdk.operations.page_judge` | **Alias descontinuado** ([veja abaixo](#alias-descontinuado-do-juiz-de-página)). `page_judgement` — renderiza uma página inteira para o juiz (`pdf.render`, 144 dpi, lado maior de 1600 px) e pergunta ao `document.adjudicate.page` qual de duas transcrições ela contém, lendo a resposta; cada passo é uma função própria (`render_judge_page`, `judge_page`) que informa um passo (capacidade, provider, parâmetros) e levanta os erros tipados sem alteração; uma resposta sem probabilidade válida é um julgamento cujo `p_b` é None, não uma decisão; `JudgePage`, `PageJudgement`, `PageJudgementChain`, `JUDGE_PAGE_DPI`, `JUDGE_PAGE_MAX_SIDE` ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.pt-br.md)) |
| `acessilia_sdk.toolbox.clients.fusion_candidate` | `ToolboxFusionCandidateClient` -- o cliente de `document.fusion.candidate@1`, usado pela fusão dual |
| `acessilia_sdk.operations.fusion` | `extract_dual_payloads` — executa dois clientes `document.structure.extract` em paralelo (reutilizando id de artefato com fallback para upload quando ausente) e devolve os dois payloads sem fusão (`DualExtraction`); `extract_dual_fused` é um alias descontinuado que os envia a `document.fusion.candidate@1` por um cliente de candidato de fusão e devolve `DualFusionResult` (`payload`, `fused`, `failures`, `artifact_fallbacks`, `steps`) ou levanta `DualFusionUnavailable` com os erros dos dois provedores quando nenhum tem sucesso. Um cancelamento de qualquer provedor nunca degrada nem se combina em `DualFusionUnavailable`: sempre se propaga inalterado, cancelando ou aguardando antes a tarefa da chamada irmã ([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.pt-br.md), #1003) |
| `acessilia_sdk.runtime` | `run_sync` — executa uma coroutine a partir de código síncrono, dentro ou fora de um event loop, preservando contextvars na worker thread |
| `acessilia_sdk.i18n` | `parse_locales`, `normalize_locale` — parsing e normalização de listas de locales compartilhados entre componentes; o core mantém catálogos e políticas (#712) |
| `acessilia_sdk.i18n.context` | `request_locale`, `set_request_locale`, `reset_request_locale` — override de locale por tarefa compartilhado entre componentes; o core o compõe com o locale do servidor (#712) |
| `acessilia_sdk.i18n.negotiation` | `expand_locale_candidates`, `shell_locale_candidates`, `negotiate_locale`, `negotiate_server_locale` — negociação genérica de ambiente/candidatos; quem chama fornece os locales disponíveis e o default (#712) |
| `acessilia_sdk.i18n.translation` | `compile_catalog`, `catalog_for`, `gettext`, `ngettext` — compila um `.po` em memória, cai para o locale default/identidade em inglês e faz lookup gettext/plural; o dono fornece o diretório de catálogos e a política de locale (#712); `resolve_findings` formata findings estruturados `(msgid, kwargs)` por um lookup de locale fornecido pelo chamador (#656) |
| `acessilia_sdk.cli` | `main` — a linha de comando, `python -m acessilia_sdk` (veja [Linha de comando](#linha-de-comando)); `formula_document`, o JSON que o comando formula imprime; `judge_document`, o JSON que o comando judge imprime |

### Alias descontinuado do juiz de página

`acessilia_sdk.operations.page_judge` é um alias descontinuado sobre duas
capacidades publicadas (#1136, decisão D-F3-5, opção A). `render_judge_page`,
`judge_page` e `page_judgement` se comportam como antes e emitem um
`DeprecationWarning` quando aguardadas (`await`). Nenhuma capacidade composta
as substitui.

| Descontinuada | Chame no lugar |
|---|---|
| `render_judge_page` | `ToolboxPdfClient.render` (`pdf.render@2`), com `dpi=144` e `max_side=1600` |
| `judge_page` | `ToolboxAdjudicateClient.judge_page` (`document.adjudicate.page`) com a imagem em um arquivo, lendo `pB` com `page_judgement_probability` |
| `page_judgement` | as duas chamadas acima, nessa ordem |

- **Consumidores conhecidos:** `python -m acessilia_sdk judge`, que roda a mesma
  composição e imprime o próprio aviso de descontinuação, e os testes do alias
  neste repositório. O core chama
  os dois clientes por conta própria. Não se conhecem consumidores fora do
  repositório.
- **Critério de saída:** o alias é removido quando não restar nenhum chamador do
  próprio projeto e pelo menos uma versão minor do SDK tiver sido lançada com a
  descontinuação, ou na próxima versão major do SDK, o que ocorrer primeiro. A
  remoção é anunciada no [changelog](CHANGELOG.pt-br.md).

### Alias descontinuado da cadeia de fórmulas

`acessilia_sdk.operations.formula` é um alias descontinuado sobre quatro
capacidades publicadas (#1136, decisão D-F3-5, opção A). As seis funções se
comportam como antes e emitem um `DeprecationWarning` quando aguardadas
(`await`). Nenhuma capacidade composta as substitui.

| Descontinuada | Chame no lugar |
|---|---|
| `crop_formula_region` | `ToolboxPdfClient.render` (`pdf.render@3`), com a caixa como `raw_clip`, `clip_min_side` e `clip_policy="best_effort"` |
| `recognize_formula` | `ToolboxMathClient.recognize_v2_result` (`math.recognize@2`) |
| `convert_formula` | `ToolboxMathClient.convert` (`math.convert`), lida com `conversion_text` |
| `verbalize_formula` | `ToolboxMathClient.verbalize` (`math.verbalize`), lida com `verbalization_text` |
| `speak_formula` | `convert_formula` e depois `verbalize_formula` |
| `formula_chain` | as quatro chamadas acima, nessa ordem |

- **Consumidores conhecidos:** `python -m acessilia_sdk formula`, que roda a
  mesma composição e imprime o próprio aviso de descontinuação, e os testes do
  alias neste repositório. O
  harness de benchmark (`scripts/bench/formula_chain.py`) e o core chamam os
  clientes e leitores por conta própria, cada um com os próprios tipos de
  resultado. Não se conhecem consumidores fora do repositório.
- **Critério de saída:** o alias é removido quando não restar nenhum chamador do
  próprio projeto e pelo menos uma versão minor do SDK tiver sido lançada com a
  descontinuação, ou na próxima versão major do SDK, o que ocorrer primeiro.
  `FormulaCrop` e `Step` são removidos com ele. A remoção é anunciada
  no [changelog](CHANGELOG.pt-br.md).

### Comandos descontinuados

Os comandos `formula` e `judge` do `python -m acessilia_sdk` estão
descontinuados (#639, #804). Cada um mantém a saída JSON e os códigos de saída e
imprime na saída de erro uma linha com as capacidades a chamar no lugar, também
quando os argumentos são inválidos.

| Descontinuado | Capacidades | Clientes a chamar |
|---|---|---|
| `formula` | `pdf.render@3`, `math.recognize@2`, `math.convert`, `math.verbalize` | as quatro chamadas em [Alias descontinuado da cadeia de fórmulas](#alias-descontinuado-da-cadeia-de-fórmulas) |
| `judge` | `pdf.render@2`, `document.adjudicate.page` | as duas chamadas em [Alias descontinuado do juiz de página](#alias-descontinuado-do-juiz-de-página) |

Migre para os clientes Python. O comando `run` não os substitui: ele recebe o id
da capacidade sem versão e chama a versão do registro do SDK, que é
`pdf.render@2` e `math.recognize@1`, enquanto o `formula` precisa de
`pdf.render@3` e `math.recognize@2`.

Eles saem em dois passos, que não precisam acontecer na mesma versão:

1. **A composição local.** Os dois comandos ainda compõem as chamadas dentro do
   SDK. Nenhuma composição operacional de `acessilia_sdk.operations`, essas duas
   ou a de `fusion`, pode restar no SDK distribuído quando o gate G04 da release
   0.3.0 do Core for aceito ([AEP-0001](../../docs/aep/AEP-0001-client-sdk.md)).
   Ela sai depois que ao menos uma versão minor do SDK tiver sido lançada com a
   descontinuação, e antes dessa release do Core. O G04 fica aberto até lá.
2. **Os comandos.** Os nomes são removidos na próxima versão principal do SDK.
   Entre os dois passos, os comandos não chamam a Toolbox: informam o que chamar
   no lugar e terminam com código diferente de zero, para que nenhum script tome
   o aviso por resultado.

A linha de comando imprime em inglês: não há opção para outro idioma, e um
programa que chama `acessilia_sdk.cli.main` o define com
`acessilia_sdk.i18n.context`. A ajuda dos argumentos existe só em inglês.

## Configurar um cliente

Quem chama monta um `ToolboxClientConfig` a partir da própria fonte de
configuração e o passa para `make_client`. O SDK não lê settings nem o
ambiente, então um script não precisa de nada do core:

```python
from pathlib import Path

from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import ToolboxClientConfig, make_client
from acessilia_sdk.toolbox.clients import ToolboxMediaInspectClient

config = ToolboxClientConfig(
    endpoints="https://toolbox.example.org",   # ou uma lista de deploys independentes
    api_key="...",
    timeout_seconds=600,
    providers={"toolbox_media_inspect_provider": "pure-media-inspect"},
)

async def main():
    client = make_client(ToolboxMediaInspectClient, config)
    try:
        return await client.inspect(Path("input.pdf"))
    finally:
        await client.close()

print(run_sync(main()))
```

`providers` liga a `provider_key` de um cliente a um ID de provider, e uma
chave ausente mantém o padrão de `PROVIDER_DEFAULTS`. `timeouts` liga a
`timeout_key` de um cliente de exportação ao timeout próprio dele; sem ela,
vale o `timeout_seconds` compartilhado. Argumentos nomeados de `make_client`
sobrepõem a configuração; `None` é ignorado, e `base_url` substitui os
endpoints configurados. O core monta o mesmo objeto a partir dos seus
`settings` (`libs/core/src/acessilia_core/toolbox/toolbox_client.py`).

## Disponibilidade e failover

A forma principal de manter a disponibilidade é **um** `base_url` apontando
para um balanceador na frente de réplicas stateless da Toolbox que compartilham
o armazenamento de artefatos (MinIO) e o cache (Valkey): os ids de artefato
continuam válidos qualquer que seja a réplica que responda. As operações nunca
caem para execução local. Um `base_url` precisa ser uma URL `http(s)`
absoluta que o `httpx` consiga interpretar, com porta entre 0 e 65535 quando ela
for informada; qualquer outra coisa levanta `ValueError` na criação do endpoint
ou do cliente, em vez de parecer uma indisponibilidade depois.

Além disso, o cliente oferece:

- **`retries`**: reenvia a requisição ao mesmo endpoint após `ToolboxTimeout`
  ou `ToolboxProviderUnavailable` (erro de rede, 502, 503, 504), esperando
  `retry_backoff_seconds * 2**attempt` com jitter. Desligado por padrão.
- **Só capacidades idempotentes** (ADR-0006, #406): retries e failover para
  outro endpoint valem só para capacidades que o registro marca como
  `idempotent`. Após `ToolboxTimeout` ou `ToolboxProviderUnavailable`, uma
  chamada a qualquer outra capacidade (`dataset.sample`) não é reenviada, nem
  ali nem em outro endpoint, e o erro dessa tentativa sobe como está: o
  cliente não sabe se a operação já rodou. A política é decidida por chamada,
  então uma mesma instância atende os dois tipos.
- **`endpoints=`** (mecanismo secundário): para deploys *independentes* da
  Toolbox, tentados em ordem. Aceita objetos `ToolboxEndpoint`, URLs ou uma
  string separada por vírgulas. Um endpoint secundário só é usado se o
  catálogo dele publicar a capacidade na versão de contrato esperada, para o
  provider do cliente; `catalog_refresh_seconds` e `catalog_stale_seconds`
  ajustam esses catálogos e não têm efeito com um único endpoint. Outros erros
  (4xx, violação de contrato) são iguais em todas as instâncias e são
  levantados na hora.
- **Erros**: quando só um endpoint foi tentado, o erro dele é levantado. A
  partir de dois com falha, `ToolboxUnavailable` traz todas as causas (um
  secundário pulado aparece como `ToolboxIncompatibleEndpoint`).
- **`resend_file_on_missing_artifact`**: desligado por padrão, para que um
  `artifact_id` desconhecido por uma instância seja reportado, e não
  reenviado silenciosamente. Só vale para chamadas que passam **ao mesmo
  tempo** o `artifact_id` e o arquivo (`file_path` ou `upload`).
- **`health()`** também faz failover e chama o hook, mas nunca repete.

`on_failover(endpoint, error)` permite que quem chama registre cada failover;
não é chamado quando há um único endpoint. `self._client` e `self.base_url`
apontam só para o endpoint primário: capacidades que retornam um artefato
devem usar `_execute_on`, que também devolve o cliente HTTP do endpoint que
atendeu a chamada, e obter o artefato por ele: `download_artifact` grava em
um arquivo, `read_artifact` lê um artefato pequeno para a memória (como faz
`ToolboxPdfClient.render` com o PNG da página). Os dois leem o corpo em
streaming e o conferem contra o SHA-256 (e um prefixo mágico opcional). O
download é sincronizado em disco e renomeado de forma atômica, e erros do
sistema de arquivos local se propagam como `OSError`; a leitura recusa um corpo
acima de `max_bytes` (por padrão `READ_ARTIFACT_MAX_BYTES`, 64 MiB).

### Referências de artefato

`ArtifactReference` é o `artifact/reference@1` publicado (ADR-0015): o
`artifact_id` canônico, seu `digest`, `media_type`, `size` e `store`.
`parse_reference` lê uma referência: o modelo gerado confere o schema,
ignorando campos desconhecidos para que uma versão posterior que só acrescente
campos continue sendo lida, e o `parse_reference` acrescenta a regra que o
schema não consegue expressar, `digest == artifact_id`. Um documento que não é
um `reference@1` levanta `ToolboxContractViolation`; campos ausentes nunca são
inventados. `ArtifactRef.parse` continua como o helper de quem só tem um id,
com ou sem o prefixo `sha256:`.

| SDK | Toolbox | Comportamento |
|---|---|---|
| esta versão | responde `POST /v1/artifacts` com `reference@1` (acessilia-toolbox#151) | `upload()` devolve o id; `upload_reference()` devolve o `ArtifactReference` |
| esta versão | anterior, responde com o registro guardado | `upload()` devolve o id; `upload_reference()` levanta `ToolboxContractViolation` dizendo que a Toolbox é anterior ao `reference@1` |
| anterior | qualquer uma | `upload()` só lê o id, então continua funcionando |

Ids já guardados, pelo core ou em documentos, são ids simples: continuam
passando pelo `ArtifactRef.parse` e pelo download verificado.

## Linha de comando

`python -m acessilia_sdk` alcança a Toolbox só com o SDK: sem core, sem
settings, sem ambiente. Todo valor é um argumento (ADR-0002); a chave de API é
lida de um arquivo, ou da entrada padrão com `-`, para nunca aparecer na lista
de processos.

```bash
TB="--endpoint https://toolbox.example --api-key-file key.txt"

# O catálogo do primeiro endpoint, em JSON (revisão, capacidades, providers)
python -m acessilia_sdk $TB catalog

# Chamar uma capacidade do registro; imprime o envelope da resposta
python -m acessilia_sdk $TB run media.inspect --file doc.pdf
python -m acessilia_sdk $TB run pdf.render --file doc.pdf --parameters '{"page_number": 2, "max_side": 1024}'
python -m acessilia_sdk $TB run math.verbalize --file formula.txt --language pt-BR

# Armazenar um arquivo uma vez e chamar capacidades sobre ele pelo id
ID=$(python -m acessilia_sdk $TB upload doc.pdf)
python -m acessilia_sdk $TB run document.structure.extract --artifact "$ID" --provider mineru

# Um artefato armazenado (o de uma exportação, por exemplo), conferido contra o digest
python -m acessilia_sdk $TB download sha256:<64 hex> out.pdf

# As rotas de datasets
python -m acessilia_sdk $TB dataset list
python -m acessilia_sdk $TB dataset items dr-docbench dev --all --limit 50
python -m acessilia_sdk $TB dataset artifact dr-docbench dev <item> images/page_1.jpg page_1.jpg

# A cadeia de fórmula numa caixa da página 3: recorte, reconhecimento, conversão, verbalização
python -m acessilia_sdk $TB formula --file doc.pdf --page 3 --box 72,410,310,438 --crop-output crop.png

# O juiz de página na página 2: renderiza a página e compara duas transcrições
python -m acessilia_sdk $TB judge --file doc.pdf --page 2 --candidate-a-file a.md --candidate-b-file b.md --page-output page2.png
```

**O `formula` e o `judge` estão descontinuados** e serão removidos na próxima
versão principal do SDK. Até lá, os dois ainda rodam a composição aqui, mantêm a
saída JSON e os códigos de saída e imprimem na saída de erro uma linha com as
capacidades a chamar no lugar: `pdf.render@3`, `math.recognize@2`,
`math.convert` e `math.verbalize` para o `formula`; `pdf.render@2` e
`document.adjudicate.page` para o `judge`.

**O `formula` roda a composição do `acessilia_sdk.operations.formula`**
(`formula_chain`, descontinuada como função)
([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.pt-br.md)) e
imprime cada passo em JSON: o recorte (página, recorte aplicado, tamanho, ou
por que não há recorte), os candidatos ordenados, o LaTeX escolhido
(`--candidate`, a partir de 1), o MathML e o texto falado dele, e a
capacidade, o provider e os parâmetros de cada passo. O `--box` é
`ESQUERDA,TOPO,DIREITA,BASE` em unidades da página, com `--origin` ou uma
origem inferida das bordas. Uma caixa inutilizável não gera recorte nem
requisição, e nunca vira a página inteira. `--recognize-provider` e
`--transform-provider` substituem os providers do registro.

**O `judge` roda a composição do `acessilia_sdk.operations.page_judge.page_judgement`**
([ADR-0017](../../docs/adr/0017-operational-sdk-and-agentic-core.pt-br.md)) e
imprime o resumo da página renderizada (número da página e tamanho do PNG),
`p_b` (probabilidade de o candidato B ser mais fiel, ou `null` quando ausente
ou fora de `[0, 1]`), `p_b_ab`, `p_a_ba`, `model`, o objeto `document` bruto e
a capacidade, o provider e os parâmetros de cada passo. Cada candidato vem de texto direto (`--candidate-a`,
`--candidate-b`) ou de arquivo UTF-8 (`--candidate-a-file`,
`--candidate-b-file`). `--provider` e `--render-provider` substituem os
providers do registro, `--prompt` escolhe a variante de prompt, `--dpi` e
`--max-side` limitam a renderização e `--page-output` grava o PNG renderizado.
O comando informa `p_b` sem aplicar um limiar de decisão.

**`run` despacha pelo transporte.** Chama as capacidades `execute` do registro
por `POST /v1/capabilities/{id}:execute`, com o provider e a versão de contrato
do registro, a menos que `--provider` diga outro. As capacidades `rest` têm
rotas e argumentos próprios, então cada uma tem um comando, e `run` aponta
para ele: `artifact.store` e `artifact.retrieve` são `upload` e `download`;
`dataset.list`, `.describe`, `.list_splits`, `.list_items`, `.get_item`,
`.get_artifact`, `.sample` e `.sync` são `dataset list`, `describe`, `splits`,
`items` (`--limit`, `--offset`, ou `--all` para percorrer o split), `item`,
`artifact` (gravado de forma atômica num arquivo), `sample` (`--n`; uma
tentativa, porque não é idempotente) e `sync` (`--split`). Uma capacidade fora
do registro é recusada: o SDK só chama os contratos para os quais foi
escrito. `--file` envia o arquivo com o tipo de mídia da extensão;
`--artifact` envia um id que a Toolbox já armazena.

**Endpoints e timeouts.** Repita `--endpoint` para implantações independentes:
`catalog` lê o primeiro; os outros comandos os tentam em ordem, como os
clientes, e informam na saída de erro, numa linha `warning:`, cada endpoint
que deixam para trás, mesmo quando um seguinte dá certo (ADR-0006).
`--timeout` define o timeout por requisição; sem ele, `catalog` usa 10 s e os
outros comandos o padrão dos clientes, porque uma capacidade pode rodar por
minutos.

**Código de saída:** 0 em sucesso; 1 quando a Toolbox ou o sistema de arquivos
falha, com o erro tipado (como `ToolboxTimeout`) na saída de erro; 2 para
argumentos inválidos, conferidos antes de qualquer requisição (uma URL de
endpoint que o cliente HTTP não aceita, uma capacidade desconhecida ou `rest`
em `run`, um id malformado, um arquivo de entrada ausente, `--parameters` que
não é um objeto JSON).

## Bindings de resultados gerados

`ArtifactReference` é atualmente o único modelo de resultado gerado. O
[inventário de schemas consumidos](../../docs/sdk-result-bindings.pt-br.md)
mapeia todas as saídas de capacidades selecionadas para seus leitores no
SDK/core, distingue bindings operacionais dos tipos canônicos da docstruct
e de descritores binários, e registra o escopo por etapas da #213, contratos
ausentes da Toolbox e o fluxo de atualização por snapshot imutável.
Revisar esse escopo antes de acrescentar schemas a `MODELS` e
`SDK_MODEL_SCHEMAS`; um schema publicado, sozinho, não seleciona uma
capacidade nem altera o tipo de retorno de um cliente.

## Adicionar uma capacidade

1. Selecioná-la em `_CAPABILITIES` com `_selected(id, versão, rótulo,
   transport=..., provider_key=...)`: essas são as escolhas próprias do SDK.
   Depois, rodar `python scripts/generate_sdk_bindings.py` no core, que escreve
   o schema de saída e o `idempotent` da capacidade, a partir do contrato
   publicado pela Toolbox (`tests/fixtures/toolbox-contract.json`, atualizado
   com o SHA de 40 caracteres de um commit revisado por meio de
   `scripts/capture_toolbox_contract.py --ref <immutable-toolbox-sha>`), no bloco gerado de
   `capabilities.py`. Esse bloco nunca é editado à mão (ADR-0004, #213); um
   teste falha enquanto ele estiver desatualizado ou quando o contrato não
   publicar a versão selecionada. Uma chave de provider nova também precisa de
   uma entrada em `PROVIDER_DEFAULTS`.
2. Acrescentar um cliente em `acessilia_sdk/toolbox/clients/`: subclasse de
   `ToolboxCapabilityClient`, com `provider_key` definido, chamando
   `self._execute(capability_id, ...)` (ou `_execute_on` quando o resultado é um
   artefato). Uma capacidade alcançada por uma rota REST dedicada
   (`transport="rest"`) usa `self._request_on(method, path, capability_id=...)`
   e deixa `provider_key` sem valor. Os dois caminhos seguem as mesmas regras de
   failover e retry. Exportar o cliente em `acessilia_sdk.toolbox.clients` e
   testá-lo em `tests/clients/` com um `base_url` explícito.
3. No core, criá-lo com `acessilia_core.toolbox.toolbox_client.make_toolbox_client`, que
   repassa a `ToolboxConfig` da execução.

## Testes

```bash
cd libs/sdk && python -m pytest
```

Downloads por identificador também procuram no próximo endpoint compatível após
um 404, incluindo o 404 tipado de `capability_not_found`/`provider_not_found` na
rota de artefato. Essa exceção vale somente para
`ToolboxArtifactClient.download`: outros erros 4xx e chamadas de capacidade
mantêm seu comportamento, e a execução de capacidade não sofre failover pelos
404 tipados de configuração. Se todos retornarem artefato inexistente, o SDK
lança `ToolboxArtifactNotFound`; respostas mistas mantêm cada causa tipada.
Falhas de integridade não são repetidas.

## Normalização de texto

Use `normalization_batches([TextTarget(id="p1", text="ﬁrst  text")])` e
aguarde `client.normalize(batch)` para cada lote retornado, usando um
`ToolboxTextNormalizeClient` configurado por `make_client`. Sua chave de provider é
`toolbox_text_normalize_provider` (padrão `docstruct-text`). Preserve os lotes
originais entre tentativas; aplique os resultados somente após conferir o contexto
atual do chamador. Um alvo que ultrapasse o limite de requisição de 1 MiB é
rejeitado, nunca dividido. Consulte os limites de retomada e compatibilidade no
[relatório do consumidor](../../docs/architecture/norm-fix-consumer.pt-br.md).

## Reparo de Unicode

`ToolboxUnicodeRepairClient.repair(request, *, use_remote_cache=True)` executa
`document.text.repair_unicode@1` (chave de provider `toolbox_unicode_repair_provider`,
padrão `docstruct-text`, não compartilhada com `toolbox_text_normalize_provider`).
Requisição e resposta permanecem dicionários brutos, como em
`document.fusion.candidate`: ambos os esquemas são estruturalmente complexos
demais (elementos/sobreposições/resultados aninhados) para o gerador de
modelos tipados (`MODELS`/`SDK_MODEL_SCHEMAS` cobrem apenas esquemas escalares
simples). O core monta a requisição a partir de `ManifestElement` e aplica a
resposta em `acessilia_core.manifest.toolbox_unicode_repair` e
`acessilia_core.pipeline.handlers.unicode_repair` (#1118).