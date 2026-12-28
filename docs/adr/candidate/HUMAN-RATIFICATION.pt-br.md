# Registro de Ratificação Humana — Escopo do Piloto Single-Host (Operações Identificadas Recuperáveis)

Inglês: [versão em inglês](HUMAN-RATIFICATION.md).

- **ADR principal:** [ADR-0044](../0044-recoverable-identified-operations.pt-br.md) ([versão em inglês](../0044-recoverable-identified-operations.md))
- **Status da ADR candidata:** `Proposta (Proposed)` quando este registro foi escrito (PR #1083); aceita em 2026-12-28 para o piloto em um único servidor
- **Escopo da ratificação:** Apenas piloto single-host (`0.3.0`)
- **Data:** 2026-12-06
- **Issues relacionadas:** Toolbox [#255](https://github.com/A11yDevs/acessilia-toolbox/issues/255); Core [#632](https://github.com/A11yDevs/acessilia/issues/632), [#639](https://github.com/A11yDevs/acessilia/issues/639), [#640](https://github.com/A11yDevs/acessilia/issues/640), [#735](https://github.com/A11yDevs/acessilia/issues/735), [#908](https://github.com/A11yDevs/acessilia/issues/908), [#1068](https://github.com/A11yDevs/acessilia/issues/1068)
- **Pacote de suporte:** [package/README.md](package/README.md) ([provenance.json](package/provenance.json), [experimental-evidence-summary.md](package/experimental-evidence-summary.md), [decision-register.md](package/decision-register.md))

> **FRONTEIRA EXPLÍCITA DESTA RATIFICAÇÃO:**
>
> - Esta ratificação humana aplica-se **exclusivamente ao escopo do piloto single-host**.
> - Ela **NÃO é aprovação integral da ADR candidata**; a ADR candidata permanece estritamente **`Proposta (Proposed)`** com **identificador não alocado** e **NÃO está `Accepted`**.
> - Registrar a ratificação **não** obriga o merge, que requer aprovação do mantenedor (a adoção da rota é estabelecida pela Decision 3, G07/G08/P3, 2026-12-12); ela **NÃO autoriza implantação em produção**, **NÃO declara gates de release** e **NÃO publica branches candidatas U1/U2/U4 ou de experimentos**.

## 1. Doze Decisões Ratificadas (Escopo do Piloto Single-Host)

1. **SQLite WAL como persistência operacional preferencial:** Adotar SQLite em modo WAL como persistência operacional preferencial tanto no Core quanto na Toolbox, em **bancos independentes**, preservando estritamente a propriedade de estado de cada componente (o Core detém seu estado lógico/journal; a Toolbox detém seu registro operacional; nenhum banco compartilhado entre componentes).
2. **Política SQLite-first:** **Não** introduzir PostgreSQL, Redis/Valkey ou brokers externos sem evidência empírica de limitação material **e** aprovação humana específica.
3. **Piso upstream de SQLite `>= 3.51.3`:** Exigir piso upstream **`>= 3.51.3`**, com build de container corrigida e fixada com proveniência verificável, acompanhada de **guarda obrigatório de startup sobre a biblioteca efetivamente carregada** (`sqlite3.sqlite_version_info`). Eventual uso de backports em vez do piso upstream `>= 3.51.3` exige aprovação humana específica.
4. **Deduplicação limitada por janela; sem `UUIDv7`/watermark nesta release:** Manter a deduplicação explicitamente limitada pela janela de retenção, preservar compatibilidade legada e proibir replay automático após expiração. **NÃO implementar `UUIDv7` nem watermark de retenção nesta release (`0.3.0`).**
5. **Autoridade e intenção persistentes antes da 1ª submissão (fail-closed):** Persistir autoridade operacional e intenção de submissão **antes** da primeira submissão remota, operar em modo **fail-closed** sob incerteza de persistência ou consulta e bloquear estritamente o failover silencioso entre autoridades sob incerteza.
6. **Topologia single-host da Toolbox em armazenamento POSIX local compartilhado:** Executar a Toolbox em topologia single-host sobre armazenamento POSIX local persistente compartilhado, com verificação explícita de locking e coerência WAL/SHM (`-wal`/`-shm` em filesystem POSIX local; nunca NFS/SMB/EFS ou armazenamento compartilhado multi-host).
7. **Aquisição direta pelo registro transacional durável (`DO-01`), sem broker:** Adquirir trabalho operacional diretamente pelo registro operacional transacional durável, sem introduzir broker independente (`DO-01`).
8. **Ratificar `DO-08`:** Ratificar `DO-08` — registro explícito de garantias, limitações, exclusões, riscos residuais e condições de implantação.
9. **Exigir correção de `DO-03`:** Exigir correção de `DO-03` de modo que a expiração de deadline ou lease **não** confirme encerramento físico sem evidência; as reservas de capacidade física devem permanecer conservadoras (contabilizando trabalho possivelmente ativo até confirmação ou reconciliação do encerramento).
10. **Políticas explícitas de retenção e recuperação:** Definir políticas explícitas de retenção e recuperação distinguindo claramente (a) payloads de resultado, (b) marcadores de deduplicação (tombstones), (c) artefatos vivos de entrada/saída e (d) estados operacionais.
11. **Observabilidade mínima:** Exigir observabilidade mínima cobrindo contenção de escrita/locks, latência de transações, crescimento do WAL, progresso/travamentos de checkpoints, uso/folga de disco, leases de workers e estados operacionais incertos/não resolvidos.
12. **Separar qualificação de crash de processo da de reinício de host/perda de energia:** Manter a qualificação de crash de processo (`SIGKILL` / `os._exit(137)`) estritamente separada da qualificação de reinício de host e perda de energia; experimentos isolados (`W1`/`W2`) **não certificam durabilidade de produção**.

## 2. Autorização de Continuidade e Governança de Execução

- **Continuidade paralela de `#255` e `#639`:** Fica autorizada a continuidade de implementação da Toolbox `#255` e do Core `#639` em paralelo **quando satisfeitas as dependências contratuais**, respeitando o limite local (`<= 2` workers locais).
- **Sequenciamento de `#640`:** Core `#640` prossegue após satisfeitas suas dependências.
- **Modo de validação da ADR-0040:** Manter `observe` como padrão de implantação ([ADR-0040](../0040-provider-output-validation.pt-br.md)); a ativação de `enforce` exige autorização explícita e evidência separadas.
- **Separação de estágios:** Manter separação rigorosa entre **experimento -> implementação -> homologação -> produção**.
- **Revisão, rastreabilidade e disciplina de merge:** Todas as implementações exigem **revisão arquitetural** e **rastreabilidade** completa. **Sem merge automático** e **sem gates prematuros**.

## 3. Princípio Evolutivo

- **Substituição orientada por evidência:** Substituir o SQLite **somente** com evidência empírica mensurável de limitação material que o SQLite WAL não consiga atender.
- **Abstrações orientadas ao domínio:** Manter abstrações de persistência orientadas ao domínio, sem adaptadores prematuros multi-banco ou camadas especulativas de repositório.
- **Princípios norteadores:** Preservar **KISS**, **YAGNI**, **autonomia de componentes**, **recuperabilidade** e **evolução por evidência**.

## 4. Condições Pendentes (Bloqueantes Antes de Adoção Integral da ADR ou Promoção a Produção)

Esta ratificação **não** encerra nenhuma das condições abaixo, que permanecem pendentes:

1. **Build SQLite `>= 3.51.3` qualificada + guarda de startup:** Build de container reproduzível e fixada com proveniência verificável entregando SQLite efetivo `>= 3.51.3` (ou backport com aprovação humana específica), mais guarda obrigatório de startup sobre a biblioteca efetiva.
2. **Política explícita de retenção e recuperação:** Política documentada e verificada distinguindo payloads de resultado, marcadores de deduplicação, artefatos vivos e estados operacionais.
3. **Observabilidade mínima:** Instrumentação implementada e verificada para contenção, latência, crescimento do WAL, checkpoints, folga de disco, leases e estados operacionais incertos.
4. **Correção de `DO-03`:** Reservas conservadoras de capacidade física garantindo que expiração de deadline/lease não confirme encerramento físico sem evidência.
5. **Qualificação de reinício de host e perda de energia:** Qualificação dedicada de durabilidade no armazenamento POSIX local alvo, separada dos testes de crash de processo.
6. **Autorização separada de `enforce`:** Decisão e evidência próprias antes de ativar o modo `enforce` da ADR-0040 (mantendo `observe` como padrão).
7. **Revisão arquitetural das implementações:** Revisão arquitetural formal das implementações de `#255`, `#639` e `#640` antes de qualquer aceite da ADR, merge ou declaração de gates.
