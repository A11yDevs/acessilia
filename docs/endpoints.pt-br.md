# Endpoints e APIs

O projeto expõe HTTP por **três servidores separados**, que sobem de formas diferentes. Confundi-los é o que mais gera dúvida, então a primeira coisa é separá-los:

| Servidor | O que é | Como sobe | Host/porta |
|----------|---------|-----------|------------|
| **API REST** | A API JSON principal do produto (enviar documento, consultar status, baixar resultado, histórico). Escrita por nós, em FastAPI. | Parte do `run.py` quando `ENABLED_INTERFACES` inclui `api`; ou isolada via `backend/api/run.py`. | `0.0.0.0:8000` |
| **Painel Web** | Interface HTML para humanos. Hoje é um **cliente fino** da API REST: renderiza as páginas e delega upload/status/download para a API. | Parte do `run.py` quando `ENABLED_INTERFACES` inclui `web`. | `0.0.0.0:8001` |
| **AgentOS** | Vitrine de inspeção dos agentes de IA. As rotas são **geradas automaticamente pelo Agno** — nós não escrevemos nenhuma. | Runtime separado: `python -m frontend.agent_os`. Não roda o pipeline. | `localhost:7777` |

`ENABLED_INTERFACES` (padrão `api,telegram,web`) controla o que sobe junto no `run.py`. O Telegram e o Painel Web são **clientes** da API REST (via `frontend/clients/api_client.py`); a API é a fonte da verdade.

---

## Parte 1 — API REST (backend/api, JSON)

Definida em [backend/api/app.py](../backend/api/app.py), com as rotas em [backend/api/routes/](../backend/api/routes/). É a API JSON de verdade: recebe `multipart/form-data` no upload e devolve **JSON** em tudo. Todas as rotas ficam sob o prefixo **`/api/v1`** e têm limite de requisições por IP. O processamento é **assíncrono**: o upload enfileira e responde na hora com um `task_id`; você acompanha por polling.

### Jobs (envio e acompanhamento)

| Método | Rota | O que faz | Retorno | Limite |
|--------|------|-----------|---------|--------|
| POST | `/api/v1/jobs` | Envia um documento para processar. Campos do form: `document_file`, `mode` (`detalhado`, `medio`, `normal`, `baixo` ou `ocr`; padrão `normal`), `custom_prompt` (deve ser vazio), `thinking_mode` (deve ser falso), `email`, `source`, `object_markers` (booleano opcional: envolve cada imagem descrita, tabela e fórmula dos formatos entregues em parágrafos `[rótulo]` … `[/rótulo]`; omitido, vale `OBJECT_MARKERS_ENABLED`). Valida extensão/tamanho e enfileira. | `202` com `task_id`, `job_token`, `position` e mensagem. `400` para entrada inválida; `422` para opções não suportadas. | 5/min |
| GET | `/api/v1/jobs/{task_id}` | Consulta o estado de um job. Requer `X-Job-Token`. | JSON `JobStatus`: `task_id`, `arquivo`, `status`, `progresso` (0–1), `etapa_atual`, `erros[]` (o erro fatal ou, em um job entregue, os formatos que faltam no pacote e a falta da auditoria), `avisos[]` (o que conferir em um documento entregue, como no e-mail de resultado), `download_url` (quando pronto), `email_delivery`, `criado_em`, `fim`, `cancellation_requested_at`, `cancellation_elapsed_seconds`, `remote_cancellation` (quando cancelado). | 60/min |
| POST | `/api/v1/jobs/{task_id}/cancel` | Solicita o cancelamento do job e um cancelamento de melhor esforço, com prazo curto, das operações ativas na Toolbox. Requer `X-Job-Token`. | JSON `{task_id, status, remote_cancellation}`; `remote_cancellation` é `none`, `requested`, `finished`, `not_found` ou `failed`. | 10/min |

### Download (resultado pronto)

| Método | Rota | O que faz | Retorno | Limite |
|--------|------|-----------|---------|--------|
| GET | `/api/v1/download/{token}` | Metadados do resultado de uma tarefa concluída. O `token` sai no `download_url` do job. | JSON `DownloadInfo`: `filename`, `stem`, `criado_em`, `formats[]` (cada um com `ext`, `label`, `size`, `url`). `404` se o token for inválido/expirado. | 10/min |
| GET | `/api/v1/download/{token}/{format}` | Baixa de fato um formato: `txt`, `docx`, `pdf`, `pdf_ua`, `html`, `mp3` ou `zip` (o pacote com tudo). | O arquivo em si. `400` formato inválido, `404` token/arquivo inexistente. | 20/min |

### Histórico e saúde

| Método | Rota | O que faz | Retorno | Limite |
|--------|------|-----------|---------|--------|
| GET | `/api/v1/history?limit=20` | Lista as últimas conversões (limit 1–100). Requer o token Bearer de observabilidade. | JSON `HistoryItem[]`: `task_id`, `arquivo`, `extensao`, `status`, `modo`, `pipeline`, `erro`, `resultado_resumo`, `tempo_segundos`, datas. | 30/min |
| GET | `/api/v1/stats` | Estatísticas agregadas. Requer o token Bearer de observabilidade. | JSON `{total, sucesso, erros, tempo_medio_segundos}`. | 30/min |
| GET | `/api/v1/metrics` | Métricas de admissão, retry, degradação e fila de chamadas de modelo; veja a [ADR-0034](adr/0034-model-call-admission-metrics.pt-br.md). Requer o token Bearer de observabilidade. | JSON `{model_calls, admission, queue, capacity}`. Contadores são por processo e zeram no restart. | 60/min |
| GET | `/api/v1/health` | Checagem de saúde e conectividade do modelo. | JSON `{status, model_client, model_name, model_reachable, queue_size}`. | 30/min |
| GET | `/api/v1/logs` | Lista os arquivos de log retidos pela aplicação. Requer `Authorization: Bearer <OBSERVABILITY_API_TOKEN>`. | JSON `{files: [{name, size_bytes}]}`. | 30/min |
| GET | `/api/v1/logs/{filename}` | Baixa um arquivo de log completo, inclusive arquivos `.zip` de dias anteriores. Requer o mesmo token. | Arquivo para download; `404` se não existir. | 30/min |
| POST | `/api/v1/cache/clear` | Remove as entradas publicadas do cache de processamento. Requer `Authorization: Bearer <OPERATIONS_API_TOKEN>`. | JSON `{removed}`. | 10/min |
| GET | `/api/v1/audit/jobs/{task_id}/configuration` | A última tentativa do job, agrupada em `processing`, `operational` e `environment`, com `secrets_omitted` nomeando as credenciais deixadas de fora e `provenance` com a origem do resultado e as fases reaproveitadas. `current` indica se é a tentativa atual do job. Requer `Authorization: Bearer <AUDIT_API_TOKEN>`. | Registro JSON; `404` se o job ou seu registro não existir. | 60/min |
| GET | `/api/v1/audit/jobs/{task_id}/configuration/attempts` | Todas as tentativas do job, da mais antiga para a mais recente, com a configuração imutável, estado, origem e fases reaproveitadas. Requer o mesmo token de auditoria. | JSON `{current_attempt_id, attempts}`. | 30/min |

`/metrics` é um snapshot somente leitura e nunca inicia ou substitui o executor de chamadas de modelo: antes do startup informa zeros com `closed=true`. Os contadores são por processo e zeram no restart; `model_calls.uptime_seconds` identifica a substituição do owner. O grupo `queue` conta desfechos de callback (`completed`, `failed`, `cancelled`, `interrupted`) e itens cancelados antes de começar (`cancelled_queued`); `interrupted` é um shutdown gracioso preservado para retomada, não um cancelamento do usuário. Os grupos são coletados separadamente, então não precisam descrever o mesmo instante.

`OBSERVABILITY_API_TOKEN` é uma senha de leitura definida no `.env` para histórico, estatísticas, métricas e logs; vazio, elas ficam desabilitadas. Envie-a no cabeçalho, por exemplo: `curl -H "Authorization: Bearer SEU_TOKEN" http://localhost:8000/api/v1/logs`. Use HTTPS ou uma rede privada para não expor a senha e o conteúdo. As rotas de logs servem apenas arquivos `bot_*` em `LOGS_DIR`, dentro da retenção configurada pelo logger (30 dias). Ferramentas de análise podem baixar os arquivos e processá-los sem depender de uma stack específica. Os logs de acesso do Uvicorn continuam disponíveis em `docker compose logs`.

`OPERATIONS_API_TOKEN` é uma senha com permissão de escrita definida no `.env` para operações privilegiadas; vazio, as rotas ficam desabilitadas. Credenciais inválidas ou ausentes retornam 401. O bot do Telegram chama a rota de cache apenas para os operadores listados em `TELEGRAM_ADMIN_IDS` (veja [telegram.pt-br.md](telegram.pt-br.md#23-comandos)).

`AUDIT_API_TOKEN` é uma senha somente leitura para as rotas de auditoria; vazio, elas ficam desabilitadas (503), e credenciais inválidas retornam 401. O token de operações não é aceito de propósito: um auditor lê a configuração sem o privilégio de limpar o cache (#946). Ele precisa ser diferente de `OPERATIONS_API_TOKEN` e `OBSERVABILITY_API_TOKEN` quando configurado; valores iguais são recusados na inicialização.

**Migração a partir da #942:** a rota antiga `/api/v1/operations/jobs/{task_id}/configuration` foi removida. Configure `AUDIT_API_TOKEN` e use `/api/v1/audit/jobs/{task_id}/configuration`; o token de operações não lê mais essa rota. O snapshot persistido mantém o schema `acessilia/effective-configuration@2`; a resposta de auditoria acrescenta `attempt.state`, `attempt.finished_at`, `provenance.result_origin`, `provenance.reused_phases`, `provenance.retired_obligations` e `current`.

A rota de configuração devolve a última tentativa persistida; a rota de tentativas devolve o histórico append-only. `attempt` identifica cada tentativa (`id`, `captured_at`, `resumed`, `state`). `provenance.result_origin` é `produced`, `cache`, `resumed` ou `unknown`, e `provenance.reused_phases` nomeia os checkpoints reaproveitados numa retomada. `provenance.retired_obligations` é `null` quando nenhuma obrigação aposentada foi removida durante a tentativa (e em registros legados ou anteriores à #979 cujo histórico de aposentadoria nunca foi registrado); quando `retire_obligations()` remove obrigações aposentadas, registra `{policy_version, removed_ids, obligations}` com a versão ativa da política de aposentadoria (`retired-obligations@1`), os identificadores removidos e, para cada obrigação removida, `id`, `kind`, `status`, `attempts` minimizados (`method` e `status`, sem mensagens em texto livre) e `phase`, distinguindo a limpeza do estado ativo da perda de histórico de execução (#979). A origem descreve como o documento canônico foi obtido; é `unknown` quando nenhum documento canônico foi obtido, enquanto `attempt.state` registra o desfecho terminal (uma falha de entrega após o resultado canônico pode deixar origem conhecida e estado failed). O snapshot de configuração não afirma a origem sozinho. `current` é verdadeiro quando a última tentativa persistida é a atual do job, falso quando uma tentativa posterior começou mas seu snapshot não pôde ser gravado, e nulo para um registro legado anterior aos snapshots por tentativa. O registro é minimizado para auditoria: userinfo, query e fragmento das URLs são removidos, enquanto esquema, host, porta e caminho são mantidos para distinguir deployments. Uma credencial colocada em um segmento do caminho não é detectada, então os deployments não devem embutir credenciais ou identificadores sensíveis nos caminhos dos endpoints; verifique `TOOLBOX_BASE_URL(S)`, `OLLAMA_BASE_URL`, `OPENROUTER_BASE_URL`, `API_BASE_URL` e `WEB_BASE_URL` antes de implantar. No snapshot de auditoria, um prompt personalizado é gravado como fingerprint SHA-256 e contagem de caracteres, nunca literalmente; a solicitação durável do job pode manter o prompt original para uma retomada. Um fingerprint é minimização, não anonimização: um prompt curto e conhecido pode ser confirmado pela comparação de hashes. `secrets_omitted` e `not_recorded` listam, respectivamente, as credenciais deixadas de fora e as configurações fora do run com seus motivos. As tentativas acompanham o ciclo de vida do registro do job: apagar o registro (o caminho `delete_request`, também usado quando uma submissão é desfeita) remove as tentativas. Não há expiração automática separada do registro do job, então um deployment que mantém as linhas de job indefinidamente também mantém suas tentativas; backups herdam a mesma política. Em repouso, o registro fica no mesmo arquivo SQLite do histórico de jobs e herda suas permissões de arquivo, proteção de disco e política de backup. As respostas vão com `Cache-Control: no-store`.

Observações:

- **Erros sempre em JSON** (`{"detail": "..."}`): `400` validação, `404` não encontrado, `429` rate limit, `500` erro interno. Há um limite global por IP além dos por rota.
- O campo `pipeline` no histórico registra o cliente de IA e o motor que rodou o job, no formato `<ai_client>-<engine>` (por exemplo `ollama-pddl`). O motor é `pddl` em todo job atual, mas os jobs enviados pela API gravam o valor bruto de `PIPELINE_ENGINE`, então o alias `pmv` aparece como `ollama-pmv`; `legacy` só aparece em registros de antes de esse motor ser desativado (veja `PIPELINE_ENGINE` em [architecture.pt-br.md](architecture.pt-br.md)).
- Documentação interativa padrão do FastAPI em `GET /docs` e `GET /openapi.json`.

**Fronteiras de armazenamento e recuperação:** A migração aditiva do SQLite,
incluindo a preservação do JSON original da configuração do #942 e a adição da
coluna anulável `job_attempts.retired_obligations` (#979), é consolidada
sob a trava de migração antes de entregar a conexão ao leitor/escritor. A marca
de sucesso em memória só é definida depois do commit; falhas permitem nova
tentativa. A leitura de auditoria abre sua própria transação consistente. A
proveniência do checkpoint só é marcada depois do aceite efetivo do conteúdo:
a execução exige validar `ProcessingManifest`/`ExecutionStepResult` e construir
`ExecutionResume` e passar pelas verificações existentes de ordem/quantidade
de resultados do executor, além de conferir o id do plano. A conversão da configuração
de mídia também precisa concluir.

Após a publicação do download, a tentativa concluída e o status `done` do job,
incluindo o link, compartilham uma transação SQLite. Shutdown cooperativo após
essa fronteira preserva arquivos e status terminal, sem torná-los trabalho
retomável. Falha da auditoria ou ausência do snapshot aciona a persistência best
effort do status terminal; nenhuma delas pode apagar um resultado publicado.
Um crash abrupto antes de consolidar esse status permanece indeterminado:
a recuperação segue a política existente de checkpoint/reenvio. Uma linha de
auditoria concluída, sozinha, não prova arquivo/token de entrega válido; registros
antigos inconsistentes não fazem a recuperação inventar um download nem
sobrescrever uma tentativa terminal. Não há transação entre SQLite, filesystem,
serviço de downloads e e-mail, nem garantia de entrega exatamente uma vez.
Identidade do produtor e retenção operacional permanecem separadas nas #957/#958.

### Acesso aos jobs, opções de processamento e recuperação

- `POST /api/v1/jobs` aceita submissões sem login e devolve `job_token` além de `task_id`/`position`. Guarde o token: `GET /api/v1/jobs/{task_id}` e `POST /api/v1/jobs/{task_id}/cancel` exigem `X-Job-Token: <job_token>`. Token ausente/incorreto retorna 404 sem revelar se o job existe. Jobs sem credencial de autorização persistida não podem ser acessados; reenvie o documento se o token do job estiver indisponível.
- Histórico e estatísticas globais exigem `Authorization: Bearer <OBSERVABILITY_API_TOKEN>`, assim como logs. Sem configuração retornam 503; sem credencial válida, 401. Esse token é somente leitura e não substitui o token de job.
- O cliente `ApiClient` guarda automaticamente tokens das submissões feitas por sua instância. Um novo cliente pode passar `job_token` explicitamente a `get_job_status`/`cancel_job`. Para histórico/estatísticas, instancie com `observability_token`. Guarde o token devolvido se precisar reconectar após reinício do cliente.
- Cancelamento ativo sinaliza `cancelling` enquanto termina a limpeza; `cancelled` indica o encerramento. Operações assíncronas são interrompidas. Threads já iniciadas são aguardadas antes de remover seus arquivos; cancelar não mata uma thread nem encerra remotamente o provider. Trabalho síncrono continua limitado pelos timeouts configurados dos providers.
- A persistência SQLite executa fora do loop assíncrono. Falha ao enfileirar remove a solicitação persistida e o upload; gravações atrasadas não substituem estados terminais. No reinício, `cancelling` é finalizado como `cancelled`.
- O painel redireciona o envio para `/jobs/{task_id}` e mantém o token em cookie HttpOnly, SameSite=Lax, limitado àquela página, com Secure em HTTPS. A página não coloca o token em URLs ou HTML, não usa cache e permite acompanhar/baixar o resultado mesmo se o e-mail falhar. O cookie dura sete dias; o link salvo exige o mesmo navegador e cookie. `email_delivery` informa `pending`, `sent`, `failed` ou `unknown` (entrega não confirmada após reinício) tanto para o e-mail de resultado quanto para o e-mail de falha enviado quando um job termina em `error`.
- `custom_prompt` não vazio e `thinking_mode=true` retornam 422 no pipeline ativo. Valores vazios/falsos ainda são aceitos apenas para clientes externos da API; nenhum cliente deste repositório envia esses campos, e a remoção está prevista para a 0.3.0.
- Pedidos pendentes são persistidos antes do 202 em `DATA_DIR/history.db`. No reinício, jobs enfileirados com upload disponível voltam à fila e um job em processamento continua do seu último checkpoint do pipeline (`JOB_RESUME_ON_RESTART`, ligado por padrão); um job em processamento sem checkpoint utilizável é marcado como interrompido, exigindo reenvio. Jobs concluídos mantêm seu status/link persistido; os downloads continuam sujeitos à expiração normal. Upload ausente produz erro explícito.
- Use um único worker de API por `DATA_DIR`, em armazenamento local persistente. A trava `api-worker.lock` impede inicialização concorrente no mesmo diretório; não há suporte a réplicas com filas independentes nem a uma fila distribuída. O Compose usa o volume persistente existente em `var/`.
- Plano/dry-run PDDL não é certificado de acessibilidade: metadados incluem `pddl_validation_only=true` e `accessibility_verified=false`. Métodos sem implementação não declaram sucesso real. Os enriquecimentos e exportadores executam fora dessa simulação.

---

## Parte 2 — Painel Web (frontend/web, HTML)

Definido em [frontend/web/app.py](../frontend/web/app.py). É um app **renderizado no servidor** (templates Jinja2) que serve páginas HTML e, por baixo, chama a API REST. Não tem lógica de processamento própria: as rotas de upload e download apenas encaminham para `/api/v1`.

| Método | Rota | O que faz | Retorno |
|--------|------|-----------|---------|
| GET | `/` | Página inicial com o formulário de envio. | HTML. |
| GET | `/advanced`, `/advanced/process` | Painel avançado descontinuado; redireciona favoritos antigos para `/` até a 0.3.0. | `303` para `/`. |
| GET | `/advanced`, `/advanced/process` | Painel avançado descontinuado; redireciona favoritos antigos para `/` até a 0.3.0. | `303` para `/`. |
| POST | `/process` | Recebe o formulário e repassa o upload para `POST /api/v1/jobs`. | `303` para `/jobs/{task_id}` com cookie privado; HTML em caso de erro. |
| GET | `/jobs/{task_id}` | Acompanha o job e permite recuperar seus arquivos. Exige o cookie privado da submissão. | HTML com atualização automática enquanto pendente; `404` sem autorização, `503` se a API estiver indisponível. |
| GET | `/download/{token}` | Página de download; consulta a API e monta os links para `/api/v1/download/...`. | HTML listando os formatos. `404` se o token expirou. |
| — | `/static/*` | Arquivos estáticos (CSS, JS, imagens). | O arquivo. |

Ou seja: o Painel Web é a **cara** para humanos, a API REST é o **motor**. Um app de terminal, o Telegram ou um script externo falam direto com a API sem passar pelo painel.

---

## Parte 3 — AgentOS (gerado pelo Agno)

Ao instanciar o `AgentOS(...)` em [frontend/agent_os.py](../frontend/agent_os.py), o Agno **monta sozinho uma centena de rotas REST em JSON** — o painel do Agno (os.agno.com) e o agent-ui consomem essas rotas. Nós não escrevemos nenhuma; vêm de brinde. A lista exata varia com a versão do Agno e com o que está registrado, então a fonte da verdade é o `openapi.json` do runtime (veja "Como conferir você mesmo", no fim). Ele é ferramenta de **desenvolvimento/inspeção**: serve para conversar com cada agente isolado e ver sessões, memória, métricas e traces. **Não roda o pipeline** de acessibilidade.

O ponto importante: muitas dessas rotas existem sempre, mas só respondem algo útil se o recurso correspondente estiver configurado. No nosso setup registramos **dois agentes** (`VisionAgent` e `DataAgent`), com um SQLite de sessões (`agentos.db`), e nada de teams, workflows ou base de conhecimento. Daí quatro grupos:

- **Valem para o nosso setup** — `/agents/*` (falar com Vision/Data e ver execuções), `/sessions`, `/memories`, `/metrics` (os gráficos), `/traces`, além de `/health`, `/config`, `/info`, `/models`.
- **Existem mas vêm vazias** — `/teams`, `/workflows`, `/knowledge`, `/learnings`, `/eval-runs` (não registramos esses recursos). O pipeline hoje roda **fora** do AgentOS, então `/workflows` não mostra nada.
- **Presentes porém desligadas** — `/approvals`, `/components`, `/schedules`, `/service-accounts` (o próprio Agno marca "Disabled").
- **Utilitárias** — `GET /docs` (Swagger), `GET /redoc`, `GET /openapi.json`.

### Como conferir você mesmo

As rotas do AgentOS saem do que você registra; para ver a verdade atual, suba o runtime e consulte a especificação:

```bash
python -m frontend.agent_os            # sobe em localhost:7777
curl http://localhost:7777/openapi.json   # todas as rotas, geradas na hora
```

Se um dia registrarmos um Team, um Workflow ou uma base de conhecimento no `agent_os.py`, as rotas que hoje vêm vazias passam a responder — sem escrever endpoint nenhum.
