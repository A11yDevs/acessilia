# Contribuindo para acessilia

Obrigado por considerar contribuir! Este documento define as diretrizes do projeto baseadas em um **Git Flow simplificado**, pensado para manter a agilidade típica de projetos open source. Você também pode ler estas diretrizes em **inglês**: [English](CONTRIBUTING.md)

## Modelo de branches

```
main  ──────────────●──────────────────●──  (versões estáveis)
   \              /  \                /
    develop ─────●─── release/x.y.z ─●────  (integração / BHS)
        \        /  \       |       /
         feat/* ──   fix/* ─┴──────
```

### Branches eternas

| Branch | Finalidade |
|--------|------------|
| `main` | **Produção.** Código estável e revisado. Apenas merges vindos de `develop` ou `hotfix/*`. |
| `develop` | **Integração.** Onde as funcionalidades em desenvolvimento se encontram. Branch padrão para colaboração. |

### Papéis e permissões

| Papel | Quem | Permissões |
|-------|------|------------|
| **Mantenedores** | [@marceloakira](https://github.com/marceloakira), [@jhonata192](https://github.com/jhonata192) e [@fragaeduardo](https://github.com/fragaeduardo) | Únicos autorizados a mesclar branches de release na `main` e criar releases. |
| **Colaboradores** | Todos os demais | Podem abrir PRs para `develop` e revisar. |

> **Importante:** branches temporárias devem ser deletadas após o merge.

### Branches temporárias

| Prefixo | Finalidade | Nasce de | Mergeia em |
|---------|------------|----------|------------|
| `feat/*` | Nova funcionalidade | `develop` | `develop` |
| `fix/*` | Correção de bug | `develop` | `develop` (ou `release/*` durante o BHS, ver [seção 5.1](#51-bug-huntingsquashing-bhs)) |
| `docs/*` | Documentação | `develop` | `develop` |
| `refactor/*` | Refatoração | `develop` | `develop` |
| `chore/*` | Manutenção (deps, CI, config) | `develop` | `develop` |
| `release/*` | Estabilização de uma release (ciclo de BHS) | `develop` | `main` e `develop` |
| `hotfix/*` | Correção crítica em produção | `main` | `main` e `develop` |

> **Importante:** Branches temporárias devem ser deletadas após o merge.

## Executar localmente com Docker

Para instruções detalhadas sobre como subir a Acessília com Docker — tanto com
build local quanto com imagens pré-publicadas do GHCR (sem precisar do código-fonte) —
consulte o guia dedicado:

📄 [`docs/docker-compose.md`](docs/docker-compose.md)

## Fluxo de trabalho diário

### 1. Iniciar uma tarefa

```bash
# Sincronizar com a develop
git checkout develop
git pull

# Criar branch para a tarefa
git checkout -b feat/minha-feature
```

### 2. Desenvolver

Antes de mudar responsabilidades ou dependências entre o core, o SDK, a
docstruct e a Toolbox, consulte a
[constituição](docs/constitution.pt-br.md#7-princípios-arquiteturais-do-ecossistema)
e os [Registros de Decisão Arquitetural](docs/adr/README.pt-br.md). Uma mudança
desse tipo, um novo contrato público ou uma exceção a um princípio exige um ADR.

Faça commits atômicos seguindo a [convenção de commits](#convenção-de-commits).

```bash
git add .
git commit -m "feat(api): adiciona endpoint de exportação EPUB"
```

### 3. Manter sincronizado

Sempre faça rebase com a `develop` para evitar conflitos grandes:

```bash
git fetch origin
git rebase origin/develop
```

### 4. Enviar para revisão

Antes de abrir o Pull Request, execute o lint, a verificação de tipos e a suíte completa de testes:

```bash
make lint
make typecheck
make test-all
```

- `make lint` executa o **Ruff** (regras `F`, `I` e `E` exceto `E501`) via `scripts/check_ruff_baseline.py` contra a baseline em `tests/fixtures/ruff_baseline.json`, que só pode diminuir. Qualquer violação nova falha a verificação; ao corrigir violações preexistentes em um arquivo, reduza a baseline com `uv run python scripts/check_ruff_baseline.py --update`. A ordenação de imports é aplicada diretamente (`uv run ruff check --select I --fix` corrige um arquivo).
- `make typecheck` executa o **Mypy** em todos os módulos do escopo configurado de `docstruct`, `acessilia_sdk`, `acessilia_core` e `backend` no `pyproject.toml`, incluindo corpos de funções sem anotação; não há overrides de módulos adiados.
- Opcional localmente (roda automaticamente no CI): `make coverage` executa as quatro suítes com cobertura de desvios (*branch coverage* via `pytest-cov`), grava relatórios XML, JSON e HTML separados em `var/coverage/{app,core,sdk,docstruct}/` e exige os pisos por componente: aplicação 85%, docstruct 86%, SDK 96% e core 82%.

Durante o desenvolvimento, `make test-file F=tests/test_example.py` executa um
arquivo ou node id e `make test-failed` reexecuta os testes que falharam na
última vez. [docs/testing.pt-br.md](docs/testing.pt-br.md) descreve o fluxo, os
tempos de linha de base e as regras de timeout.

A esteira de CI rodará automaticamente os testes no GitHub. O PR só poderá ser revisado se **todos os testes estiverem verdes**.

```bash
# Opção A — via GitHub (recomendado)
git push origin feat/minha-feature
# Abra um Pull Request de feat/minha-feature → develop

# Opção B — merge local (para mudanças simples)
git checkout develop
git merge feat/minha-feature
git push origin develop
git branch -d feat/minha-feature
```

### 5. Homologação (QA)

Após o merge de um PR na `develop`, a **esteira de CD** (`.github/workflows/delivery.yml`)
constrói automaticamente uma imagem Docker e a publica no GHCR com as tags
`develop` e `sha-<commit>`.

O servidor de homologação roda a partir de um clone deste repositório e de um user timer
do systemd (`acessilia-staging-update.timer`) que consulta a branch rastreada a cada
5 minutos e atualiza o container quando a imagem de um commit novo está no GHCR. O
`scripts/ops.sh` instala e opera esse ambiente; veja
[docs/homologacao-systemd.pt-br.md](docs/homologacao-systemd.pt-br.md).

- `docker-compose.staging.yml` — define o container
- `scripts/ops.sh` — `auto-update setup|status|start|migrate`, `track` e os comandos de BHS
- `scripts/staging-update.sh` — a atualização em si, rodada pelo `ops.sh auto-update start`

```bash
# Consultar qual imagem está no ar (via API de health)
curl http://homologacao:8000/api/v1/health | jq .

# Ou, no servidor, o quadro completo
./scripts/ops.sh auto-update status
```

### 5.1 Bug Hunting/Squashing (BHS)

Antes de cada release, há um ciclo de **Bug Hunting/Squashing (BHS)**: um período em
que o staging testa exatamente o candidato a release, sem misturar features ainda
em desenvolvimento. Para isso, derivamos da `develop` uma branch efêmera
`release/x.y.z`, que passa a ser a candidata a substituir a `main`.

A acessilia e o [Toolbox](https://github.com/A11yDevs/acessilia-toolbox) fazem o
BHS juntos, com a mesma versão. **Corte o Toolbox primeiro**: o CI confere uma
`release/x.y.z` contra o contrato de capabilities da `release/x.y.z` do Toolbox.

1. **Cut** — no início do BHS:

   ```bash
   ./scripts/ops.sh bhs start 0.2.0
   ```

   O script deriva `release/0.2.0` de `origin/develop`, faz nela o commit do
   aumento de versão (`pyproject.toml` e `uv.lock`) e a publica, num worktree
   temporário: o seu checkout não é tocado. Ele recusa uma versão cuja branch
   ou tag `v` já existe e avisa quando o CI da `develop` não passou.

2. **Durante o BHS**:
   - PRs `fix/*` (ou `hotfix/*`) que corrigem bugs encontrados no staging vão
     para `release/0.2.0` (em vez de `develop`). O job de CI `release-scope`
     rejeita PRs de qualquer outra branch.
   - PRs `feat/*`, `refactor/*` e demais continuam mirando `develop`
     normalmente — a `develop` nunca é bloqueada, pois o escopo da release já
     foi travado no cut.
   - A **esteira de CI** (`ci.yml`) roda os mesmos testes em PRs para `release/**`.
   - A **esteira de CD** (`delivery.yml`) publica a imagem da `release/0.2.0` no
     GHCR com as tags `release-0.2.0` e `sha-<commit>`.

3. **Staging aponta para a release** — no servidor de homologação, dentro do
   clone (o Toolbox primeiro):

   ```bash
   ./scripts/ops.sh track release/0.2.0
   ```

   Ele faz checkout e pull da `release/0.2.0`, grava `TRACK_BRANCH` (e
   `TRACK_TAG`) no `.env`, atualiza e espera os serviços responderem; o staging
   passa a rodar a imagem
   `release-0.2.0`. Rode `./scripts/ops.sh bhs status` na sua máquina para ver
   o CI, a imagem e os PRs da release.

4. **Fechamento do BHS** — quando a release estiver estável (feche o Toolbox
   primeiro: o CI da `main` confere o contrato da `main` do Toolbox):

   ```bash
   ./scripts/ops.sh bhs finish 0.2.0            # abre release/0.2.0 → main e chore/sync-release-0.2.0 → develop
   # revise e mescle OS DOIS PRs com "Create a merge commit" (sem squash/rebase)
   # na homologação, depois do merge da sync: ./scripts/ops.sh track develop
   ./scripts/ops.sh bhs finish 0.2.0 --cleanup  # cria a tag v0.2.0 no merge da main e apaga as branches
   ```

   As correções chegam à `develop` por `chore/sync-release-0.2.0`, derivada da
   release: resolva os conflitos com a `develop` nela, nunca em
   `release/0.2.0`, que vai para a `main`. Rodar o script de novo leva para a
   sync os fixes mesclados depois.

   Os dois PRs usam **Create a merge commit**, nunca squash ou rebase: `main` e
   `develop` precisam compartilhar os commits da release e a ancestralidade
   deles. Mescle os últimos fixes da release antes do PR de sync, ou rode
   `bhs finish` de novo e revise/mescle o PR de sync atualizado. O cleanup se
   recusa a criar a tag ou apagar branches enquanto o head atual da release não
   estiver contido na `develop`, na `main` e no merge registrado da `main`; dois
   PRs mesclados antes não bastam. Ele também recusa uma tag `v0.2.0` que aponte
   para outro commit que não esse merge. Uma release que não recebeu correção não
   tem o que levar de volta: o `bhs finish` abre então só o PR para a `main`.

   Antes do cleanup, no servidor de homologação, `./scripts/ops.sh track develop`
   volta a rastrear a `develop` (só depois do merge do PR de sync: o `track`
   recusa uma branch sem `scripts/ops.sh`). Confirme que a homologação
   atualizou e só então faça o cleanup: ele apaga a branch de release que a
   homologação rastreava. A produção continua fixada; veja
   [Preparação e ativação da produção](docs/production-systemd.pt-br.md).

### 5.2 Bibliotecas em `libs/` (docstruct e SDK)

`libs/docstruct` (algoritmos puros de estrutura de documentos) e `libs/sdk`
(acesso à Toolbox pelo contrato HTTP) são pacotes separados que vivem neste
repositório. Eles seguem as camadas descritas em
[architecture.pt-br.md](docs/architecture.pt-br.md#bibliotecas-e-a-toolbox-libs):

- **Nada de imports para cima.** A `docstruct` não importa nada de `backend`, do
  SDK nem de `acessilia_toolbox`; o SDK não importa `backend` nem
  `acessilia_toolbox`. O `tests/test_purity.py` de cada biblioteca garante isso, e
  o `tests/test_architecture_layers.py` impede o `backend` de importar o pacote da
  Toolbox.
- **Rode as suítes delas**, que o CI também roda:
  `cd libs/docstruct && uv run --extra dev pytest` e
  `cd libs/sdk && uv run --extra dev pytest`. Esses comandos usam o lock de cada
  biblioteca, para construí-la e testá-la isoladamente; o gate da aplicação roda
  as três suítes no ambiente raiz, a partir do `uv.lock` da raiz (seção
  “Integração contínua”).
- **Mantenha os READMEs nos dois idiomas.** O
  `tests/test_docstruct_readme_sync.py` confere o par da docstruct.
- **A docstruct é publicada para outros repositórios.** Uma mudança que a
  Toolbox deve receber precisa aumentar a versão e criar a tag
  `docstruct-vX.Y.Z` depois do merge; veja
  [Releases](libs/docstruct/README.pt-br.md#releases). A Toolbox passa para a
  versão nova num PR próprio. O release da aplicação (seção 6) não publica a
  docstruct, e um release da docstruct não mexe na aplicação.

### 6. Release (`release/*` → `main`)

Apenas mantenedores ([@marceloakira](https://github.com/marceloakira),
[@jhonata192](https://github.com/jhonata192) e
[@fragaeduardo](https://github.com/fragaeduardo)) podem mesclar uma release na `main`.

1. **QA homologou o BHS?** → siga em frente.
2. Rode `./scripts/ops.sh bhs finish x.y.z`, que abre o Pull Request de
   `release/x.y.z` para `main`.
3. Solicite revisão de outro mantenedor.
4. Após aprovação, faça o merge com **"Create a merge commit"**: a release
   substitui a `main`, e squash ou rebase descartariam a história dela.
5. A **esteira de CD** na `main` publica as tags `main`, `latest` e `sha-<commit>`.
6. O merge e a tag não promovem a produção: promova-a manualmente, com o
   digest de imagem aprovado, conforme [docs/production-systemd.pt-br.md](docs/production-systemd.pt-br.md).

A versão já foi atualizada na branch de release no cut. Para criar a
**Release oficial** com versão semântica:

```bash
# 1. Crie a tag no merge da main (também apaga release/x.y.z e a branch de sync)
./scripts/ops.sh bhs finish 0.2.0 --cleanup

# 2. O workflow Release (release.yml) builda e publica 0.2.0, 0.2 e 0
#    no GHCR, e cria a GitHub Release com changelog automático
```

Depois do release, mergeie `main` de volta para `develop`:

```bash
git checkout develop
git merge main
git push origin develop
```

### 7. Hotfix (correção crítica)

Hotfixes seguem o mesmo fluxo de PR, não push direto. A CI cria a tag e release automaticamente.

```bash
git checkout main
git checkout -b hotfix/crash-upload
# faz a correção
git commit -m "fix: corrige crash ao fazer upload de PDF corrompido"
git push origin hotfix/crash-upload
# Abra um Pull Request de hotfix/crash-upload → main no GitHub
# Após aprovação e merge, a CI cria a imagem main + sha-xxx

# Se for crítica a ponto de merecer release imediata:
git tag v0.3.1 && git push origin v0.3.1

# Propaga para develop
git checkout develop
git merge main
git push origin develop
git branch -d hotfix/crash-upload
```

## Convenção de commits

Usamos [Conventional Commits](https://www.conventionalcommits.org/):

```
<tipo>(<escopo opcional>): <descrição>

[corpo opcional]
```

### Tipos

| Tipo | Uso |
|------|-----|
| `feat` | Nova funcionalidade |
| `fix` | Correção de bug |
| `docs` | Documentação |
| `refactor` | Refatoração sem mudar comportamento |
| `test` | Testes |
| `chore` | Manutenção (deps, CI, config) |
| `style` | Formatação, lint |
| `perf` | Melhoria de performance |

### Exemplos

```
feat(api): adiciona endpoint de exportação em EPUB
fix(telegram): corrige timeout em arquivos grandes (>10MB)
docs(readme): atualiza exemplos de uso da API
refactor(agents): extrai lógica de OCR para serviço separado
test(pipeline): adiciona teste para fluxo PDDL com Docling
chore(deps): atualiza fastapi para 0.115
perf(ocr): reduz uso de memória no RapidOCR
```

## Versionamento

Seguimos [Semantic Versioning](https://semver.org/):

```
vMAJOR.MINOR.PATCH
```

- **MAJOR**: mudança incompatível na API pública
- **MINOR**: nova funcionalidade compatível com versões anteriores
- **PATCH**: correção de bug compatível

## Regras do time

1. **Nunca commitar direto na `main`** — sempre usar branches + PR.
2. **Nunca commitar direto na `develop`** — exceto merges de branches temporárias.
3. **Sempre fazer rebase** antes do merge para manter histórico linear.
4. **Branches são temporárias** — duram apenas o necessário para a tarefa.
5. **PRs pequenos e focados** — mais fáceis de revisar e com menos conflitos.
6. **Commits atômicos** — um commit = uma mudança lógica completa.
7. **Testes obrigatórios** — toda `feat` ou `fix` deve incluir ou atualizar testes.
8. **Rodar `make test-all` antes do push** — garantir que nada está quebrado.

## Responsáveis por código (revisão automática)

O `.github/CODEOWNERS` solicita os mantenedores para mudanças na governança do
repositório (`.github/`), nos contratos compartilhados (`schemas/`), nas
bibliotecas de componentes (`libs/core/`, `libs/sdk/`, `libs/docstruct/`) e nas
decisões arquiteturais (`docs/adr/`). Ele é a lista operacional de
responsáveis; não repita os nomes neste documento.

A solicitação é automática, mas a aprovação não é obrigatória: se uma revisão
bloqueia o merge depende dos rulesets de branch, e este arquivo não adiciona
essa exigência. Mudanças que alteram responsabilidades, dependências,
configuração de execução ou contrato público continuam exigindo o ADR descrito
em [Desenvolver](#2-desenvolver). Atualize o `CODEOWNERS` por pull request, com
concordância dos mantenedores, sempre que o time ou a responsabilidade por um
componente mudar.

## Atualizações de dependências

O Dependabot lê o `.github/dependabot.yml` da **branch padrão** (`main`), então
mudanças de configuração passam a valer primeiro nela, pelo fluxo de release ou
hotfix. Atualizações regulares apontam para `develop`. Atualizações de
segurança sempre apontam para a branch padrão (`main`), independentemente de
`target-branch`, e seguem o fluxo de hotfix como qualquer mudança que chega à
produção fora de uma release.

## Rulesets (proteção de branches)

O repositório utiliza **GitHub Rulesets** para proteger a `main` contra deleção, force-push e merges sem revisão, e para exigir o gate de CI na `main` e na `develop`. Rulesets são configurados **via API REST**, não por arquivos no repositório.

Os arquivos `.github/rulesets/main.json.example` e `.github/rulesets/develop.json.example` contêm os modelos, e ambos estão aplicados nos rulesets vivos. Os dois exigem os nomes reais dos checks, `tests (Python 3.12)` e `SDK alone (Python 3.12)`, fixados no app GitHub Actions (`integration_id` 15368). A `main` também exige pull request revisado e a política estrita de "up to date". A `develop` exige os mesmos dois checks sem a política estrita, para que pull requests paralelos não invalidem uns aos outros; ela intencionalmente não adiciona exigência de revisão, e a regra do time de que mudanças chegam à `develop` por pull request continua valendo. Alterar um ruleset é uma decisão do mantenedor: edite primeiro o modelo e depois reaplique-o, para que o modelo e o ruleset vivo continuem idênticos. Para aplicar um modelo, copie-o primeiro para o nome `.json`; o script aplica todos os `.json` do diretório e apenas imprime os `.json.example`:

```bash
cp .github/rulesets/main.json.example .github/rulesets/main.json
# Opcional: cp .github/rulesets/develop.json.example .github/rulesets/develop.json

# Apenas visualiza o payload sem modificar nada
DRY_RUN=1 ./scripts/setup-rulesets.sh

# Aplica/atualiza os rulesets via GitHub API
./scripts/setup-rulesets.sh

# Mantém o repositório apenas com os modelos
rm .github/rulesets/main.json
# Opcional: rm .github/rulesets/develop.json
```

> **Importante:** O ruleset permite bypass para administradores do repositório (`RepositoryRole`), para que mantenedores possam gerenciar a branch sem bloqueios.

## Setup do ambiente

```bash
# Clone e instale as versões do uv.lock (CI e imagem usam o mesmo lock)
git clone git@github.com:A11yDevs/acessilia.git
cd acessilia
uv lock --check                    # falha quando pyproject.toml precisa de lock novo
uv sync --locked --extra dev       # usa o Python 3.12 fixado em .python-version

# Configure as variáveis de ambiente
cp .env.example .env

# Execute os testes para verificar se está tudo ok
make test-all
```

O `uv.lock` é a fonte única das versões de dependência para desenvolvedores, CI
e imagem. O CI roda `uv lock --check` e `uv sync --locked --extra dev`; a imagem
roda `uv sync --locked --no-dev --no-editable` num estágio de build, então
carrega as mesmas versões de runtime sem as ferramentas de teste. Uma mudança de
dependência em `pyproject.toml` precisa vir com o `uv.lock` no mesmo pull
request, senão o CI falha; `uv lock` o atualiza.

## Triagem de issues

Ao reportar um defeito, use o [formulário de relato de bug](https://github.com/A11yDevs/acessilia/issues/new?template=bug_report.yml) para incluir os campos mínimos de reprodução (versões, flags de ambiente, entrada, comando e tecnologia assistiva quando aplicável); novas funcionalidades para usuários podem usar o [formulário de solicitação de funcionalidade](https://github.com/A11yDevs/acessilia/issues/new?template=feature_request.yml), e issues em branco continuam disponíveis no [seletor de issues](https://github.com/A11yDevs/acessilia/issues/new/choose) para melhorias internas, planos arquiteturais e discussões.

Toda issue aberta tem um **tipo** de issue e exatamente um rótulo de **categoria** e um de **urgência**. O tipo diz que espécie de issue ela é; os dois rótulos dizem o que ela melhora e em quanto tempo importa.

| Tipo | Use para | Rótulo correspondente |
|------|----------|-----------------------|
| Bug | Algo que não funciona como documentado ou esperado | `bug` |
| Feature | Uma capacidade nova para o usuário: algo que o sistema não fazia antes | `feature` |
| Task | Todo o resto: refatoração, engenharia interna, documentação, pesquisa | `enhancement`, `documentation` ou nenhum |

Defina o tipo na barra lateral da issue; Bug, Feature e Task são os tipos de issue da organização, comuns a todos os repositórios do Acessilia. Os rótulos `bug`, `feature` e `enhancement` espelham o tipo para buscas e ferramentas que não leem tipos de issue, então mantenha-os de acordo com ele. `enhancement` indica melhoria de um comportamento existente ou de engenharia interna; `feature` indica uma capacidade nova. O tipo não substitui a categoria: uma feature nova também recebe a categoria do que ela melhora, geralmente `accessibility`.

| Categoria | Use para |
|-----------|----------|
| `architecture` | Fronteiras entre componentes, duplicação, contratos, estrutura de módulos |
| `performance` | Latência, vazão, uso de recursos |
| `security` | Vulnerabilidades, segredos, proteção de dependências e da cadeia de suprimentos |
| `reliability` | Timeouts, cancelamento, degradação, tratamento de falhas, monitoramento |
| `code-quality` | Legibilidade, testes, lint, benchmark e ferramentas de desenvolvimento |
| `documentation` | Guias, ADRs, a constituição |
| `process` | Fluxos de trabalho, governança, templates de issue e PR |
| `ci-cd` | Pipelines, imagens, versões de runtime e de build |
| `accessibility` | O que pessoas com deficiência recebem: os documentos gerados e as interfaces |

| Urgência | Critério | Quando |
|----------|----------|--------|
| `urgency:critical` | Produção fora do ar, perda de dados ou falha explorável | Interrompe o trabalho em andamento |
| `urgency:high` | Bloqueia outro trabalho ou traz risco real sem contorno | Primeiro no ciclo |
| `urgency:medium` | Custo real, mas com contorno | Dentro do ciclo |
| `urgency:low` | Sem pressão de prazo | Quando for conveniente; pode ir para o próximo ciclo |

Escolha a categoria pelo efeito principal da mudança. Avalie a urgência pelo que acontece se a issue esperar, não pelo tamanho nem pela importância dela. Quando uma issue abranger várias categorias ou um plano longo, divida-a para que cada parte possa ser classificada sozinha.

Durante um ciclo de refatoração, `is:open -type:Feature` mostra o backlog do ciclo e `is:open label:urgency:high` mostra o que vem primeiro. `is:open type:Feature` lista as capacidades novas deixadas para um ciclo posterior.

## Pull Requests

1. Certifique-se de que sua branch está atualizada com a `develop` (`git rebase origin/develop`).
2. Execute `uv run pytest` e veja se todos os testes passam. Código, documentação e o PR são escritos em inglês (constituição, princípio 2.8): o `tests/test_no_portuguese.py` falha com texto novo em português em qualquer ponto do repositório. Português intencional (strings para o usuário, padrões de detecção, espelhos `*.pt-br.md`) recebe uma isenção nesse teste. Ao limpar um arquivo listado em `tests/fixtures/portuguese_allowlist.json`, reduza a contagem dele ali.
3. Preencha o [template de pull request](.github/pull_request_template.md): por que, o que muda, como você verificou e o **checklist de conformidade arquitetural** (princípios P1–P9 da [constituição](docs/constitution.pt-br.md)).
4. Referencie as issues relacionadas. `Closes #42` só fecha a issue quando o PR é mesclado na `main`, a branch padrão; num PR para a `develop`, feche a issue à mão depois do merge.
5. Aguarde a revisão e ajuste se necessário.

## Integração contínua (CI/CD)

A esteira de CI/CD está definida em três workflows:

- **`.github/workflows/ci.yml`** — em todo PR para `main`, `develop` ou `release/**`, e após pushes nessas branches, instala o ambiente raiz a partir do `uv.lock` (`uv lock --check` + `uv sync --locked --extra dev`), executa a verificação da baseline do Ruff e o Mypy no escopo configurado de `docstruct`/SDK/core/backend, roda as suítes principal, da docstruct, do SDK e do core no Python 3.12 com cobertura de desvios por componente, exige os limites de cobertura e publica os relatórios no artefato `coverage-reports-py*`, e rejeita testes pulados inesperados.
- **`.github/workflows/delivery.yml`** — depois que o CI passa num push, constrói a imagem, roda um smoke test de saúde e uma verificação de tamanho, e a publica no GHCR.
- **`.github/workflows/release.yml`** — quando um mantenedor cria uma tag `v*`, builda, publica e cria a GitHub Release.

| Workflow | Evento | Ação |
|----------|--------|------|
| **CI** | PR para `main`, `develop` ou `release/**` | Suítes de teste do core, da docstruct e do SDK |
| **CI** | Push na `main`, `develop` ou `release/**` | As mesmas suítes, e depois a Delivery |
| **Delivery** | CI concluído na `main` | Build, smoke test + push: `main`, `latest`, `sha-xxx` |
| **Delivery** | CI concluído na `develop` | Build, smoke test + push: `develop`, `sha-xxx` |
| **Delivery** | CI concluído na `release/x.y.z` | Build, smoke test + push: `release-x.y.z`, `sha-xxx` |
| **Release** | Tag `v*` criada no git | Build, smoke test + push: `X.Y.Z`, `X.Y`, `X` + GitHub Release |

São publicadas as seguintes referências no `ghcr.io/a11ydevs/acessilia`:

| Tag | Branch de origem | Finalidade |
|-----|-----------------|------------|
| `develop` | `develop` | Homologação (atualizada via systemd timer) |
| `main` | `main` | Produção (CD) |
| `latest` | `main` | Produção (aponta pro último) |
| `sha-<commit>` | `main` ou `develop` | Referência imutável |
| `X.Y.Z` | Tag git `v*` | Release oficial versionada |
| `X.Y`, `X` | Tag git `v*` | Alias semântico da release mais recente nessa linha |

## Dúvidas?

Abra uma [issue](https://github.com/A11yDevs/acessilia/issues) ou inicie uma [discussão](https://github.com/A11yDevs/acessilia/discussions).

