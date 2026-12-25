# Tarefa 20: desenho proposto (24/12, antes do código)

**Ideia central.** Marcar a cópia, não a restauração. E marcar no registro do job, que a recuperação já respeita.

1. **Marca.** Em `api_jobs`, todo job do piloto (`commitment_scope` no pedido) em `queued` ou `processing` passa a `error`, com `recovery_required = "database_restored"`. A recuperação só busca `queued`, `processing` e `cancelling`, e o banco recusa a volta de `error`. O job nunca chega a `enroll_job`.
   - Cobre também o job do piloto ainda na fila, que não tem linhagem para marcar.
   - Não muda as tabelas do compromisso lógico: um campo novo nelas exigiria outra versão do esquema, que hoje recusa qualquer outra.
   - `cancelling` fica como está: a recuperação só termina o cancelamento.
   - Linhagem, decisões, efeitos e diário não são tocados. A limpeza periódica continua.
2. **Comando de backup**, com o serviço rodando ou parado: copia `history.db` pela API de backup do SQLite para um arquivo novo e aplica a marca **na cópia**, antes de lhe dar o nome final. Uma cópia feita assim já nasce segura: restaurá-la não depende de ninguém lembrar de um passo.
3. **Comando de marcação**, para cópia feita de outro modo (snapshot da máquina, `cp`): mesma função, no banco restaurado, com o serviço parado. Recusa rodar se o serviço detém `runtime_lease`. Repetir não muda nada. Os dois informam quantos jobs marcaram.
4. **Guia** nos dois idiomas: backup, parar, restaurar (e remover os arquivos `-wal` e `-shm` antigos), marcar se a cópia não veio do comando, iniciar.

**Percepção automática pelo Core.** Não achei modo confiável sem outro diário. Comparar o arquivo (inode) falha quando a cópia é escrita por cima. Um contador fora do banco só detecta se for gravado a cada envio. Fica o limite: restauração de cópia alheia ao comando, sem o passo 3, não é percebida.

**Diferença em relação à tarefa:** não há leitura da marca em `enroll_job` (item 2 dela), porque o job não é mais enfileirado.

**Testes:** os da tarefa, mais job do piloto na fila, cópia do comando restaurada sem passo extra e a origem do backup intacta.

## Aprovado em 24/12, 20:53 UTC, com estas condições
1. Na transação da marca, encerrar a tentativa aberta do job como `interrupted`.
2. Cópia final num arquivo só, sem depender de `-wal` ou `-shm`, com permissão só do dono. Não sobrescreve arquivo existente; falha no meio não deixa arquivo com o nome final.
3. O comando de marcação segura a `runtime_lease` até terminar e age só no banco configurado do serviço.
4. Testes: job restaurado em `cancelling` termina o cancelamento sem operação nova; as linhas de diário dos jobs marcados saem na limpeza normal e não ocupam para sempre o limite de operações pendentes.
5. O guia diz que a regra vale só para jobs do piloto; os comuns seguem a recuperação de hoje. Declarar o limite da cópia feita fora do comando e sem marcação.

## Estado em 24/12, 21:20 UTC
Código pronto em `patches/tarefa-20-banco-restaurado.patch`, sobre a PR B; suíte do serviço passando localmente. Abre depois da B.
Na descrição da PR: não testado em contêiner nem com job real (caso 18 da tarefa 21 cobre).
