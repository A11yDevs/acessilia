# Piloto de compromisso lógico para fórmulas

Você também pode ler esta documentação em **inglês**: [English](logical-commitment-pilot.md).

`LOGICAL_COMMITMENT_PILOT` (padrão `false`) faz um job **novo** gravar cada
reconhecimento de fórmula como um compromisso lógico: a decisão, o efeito e o
progresso, em uma só transação SQLite
([ADR-0041](adr/0041-pilot-logical-commitment.md), #1068). É experimental.
Não ligue em produção.

## O que é preciso

- Uma Toolbox que aceite envio durável de `math.recognize@2`: armazenamento
  durável configurado e opção assíncrona ligada. Sem isso, o job é recusado antes
  de qualquer gravação ou envio.
- O provider de `TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER` (padrão `pp-formulanet`) atendido
  por essa Toolbox na versão 2, o que para o padrão exige a
  A11yDevs/acessilia-toolbox#339. O job é recusado do mesmo modo, tanto na criação
  quanto antes de reservar chamadas novas. Se a Toolbox deixar de atender o provider
  depois de as chamadas serem reservadas, o job é suspenso.
- `TOOLBOX_TIMEOUT_SECONDS` acima de 30. Com menos, nenhum envio começaria, então o
  job é recusado do mesmo modo.
- `PDDL_PLANNING_PROFILE=obligations@2.4`. O serviço não inicia com a opção e
  outro perfil.
- `PDDL_EXECUTE_DRY_RUN=false`. O padrão é `true`, que apenas simula o plano: o job
  terminaria como concluído sem reconhecer nenhuma fórmula. O serviço não inicia com
  a opção e a simulação ligadas, nem com um valor vazio ou desconhecido aqui, com o
  piloto ou sem ele.
- `TOOLBOX_VERIFY_AUTHORITY=true`. O padrão é `false`, e com ele não seria possível ler o
  resultado de uma chamada enviada antes de uma interrupção. O serviço não inicia com a
  opção do piloto ligada e esta desligada. Não a desligue com um job em andamento: um
  job fora do piloto, ao ser retomado, deixaria de conferir a Toolbox nas operações
  novas (#1281).

## Quando a opção vale

Ela é lida uma vez, na criação do job. Depois, o registro do job guarda o modo.

- Desligar a opção não muda um job que já a tem.
- Ligar a opção não inscreve um job antigo nem retomado.
- Um job do piloto precisa de `PDDL_PLANNING_PROFILE=obligations@2.4` até terminar,
  mesmo com a opção desligada. Se for retomado com outro perfil, ele é suspenso antes
  de o pipeline começar (`commitment_planning_profile`), porque esse perfil grava
  LaTeX sem compromisso.
- Ele também precisa de `PDDL_EXECUTE_DRY_RUN=false` até terminar. Se for retomado em
  simulação, ele é suspenso antes de o pipeline começar (`commitment_dry_run`): nenhuma
  operação nova na Toolbox e nenhum efeito novo. O
  mesmo vale para `TOOLBOX_VERIFY_AUTHORITY=true` (`commitment_verify_authority`).
- Corrigir a configuração não traz de volta um job suspenso. Ele mantém o arquivo
  enviado, os checkpoints e o diário pelo prazo normal, e termina com o status
  `error`. Uma nova execução é uma
  [nova submissão](f9-automatic-recovery.md#recovery-and-a-new-execution). Antes de
  reiniciar, confira as três opções se houver um job do piloto em andamento.
- O motivo de uma suspensão fica no log do serviço e no registro do job, no campo
  `recovery_required`. A API de jobs não o mostra. A suspensão também grava o status
  do job e a tentativa interrompida.
- Um job do piloto que não pode seguir falha ou é suspenso, com o motivo. Ele
  nunca passa para o caminho comum.

## O que garante

- Cada fórmula tem no máximo um efeito, mesmo que o processo termine em qualquer
  ponto, a resposta de uma gravação se perca ou o job seja retomado.
- O manifesto e o checkpoint nunca contêm um LaTeX do piloto que não esteja
  gravado. O checkpoint pode estar atrasado; a retomada aplica de novo o efeito
  **gravado**.
- Mudar o provedor ou o limiar de concordância antes da retomada não cria um
  segundo efeito.
- A leitura de uma fórmula que mudou nesse intervalo é recusada.
- Um job interrompido depois do primeiro checkpoint segue sozinho até a entrega, com os
  limites da seção seguinte. Ele faz só as
  chamadas que prova nunca ter enviado e as que podem ser repetidas. Nada que já foi
  enviado é enviado de novo com outra identidade.
- Um job cancelado antes da última conferência da transação não grava decisão, efeito
  nem progresso, mesmo que a operação já tenha terminado. Um pedido que chega depois
  dessa conferência perdeu a corrida: aquele efeito fica gravado. Nos dois casos, nada
  é entregue.
- A fórmula é identificada pelo lugar e pelo conteúdo no documento, não pelo ID que o
  job lhe dá. A mesma fórmula com outro ID não recebe um segundo efeito.
- Um efeito aceito que muda uma fórmula deixa o resto do documento para um novo
  plano, dentro de `PDDL_MAX_DISCOVERY_REPLANS`. É o mesmo limite que as descobertas do
  documento gastam. Sem replanejamento disponível, só o replanejamento termina: o plano
  atual segue, e o job também. Quando não resta nenhum objetivo, não há o que planejar
  e o job é concluído.

## O que não garante

- **Não há reserva pelo modelo de visão.** O caminho comum consulta o modelo de
  visão quando `math.recognize` não dá uma leitura aproveitável. Esse modelo não
  tem operação identificada, então o job do piloto não o consulta: a fórmula fica
  com o texto e o motivo. **Um job do piloto pode entregar menos fórmulas com
  LaTeX.**
- Uma fórmula sem caixa na página (`bbox`) não é enviada, porque nada identificaria o
  seu lugar com segurança. Ela fica com o texto e o motivo `region_unavailable`.
- Cobre só o LaTeX das fórmulas. Os demais passos funcionam como antes.
- Uma recusa definitiva (por exemplo, um conflito ou a janela expirada) faz o job
  falhar. Nada é entregue pelo caminho comum.
- Não é execução exatamente única no provedor. Um job cujo envio não pode ser
  provado é suspenso (`recovery_required`) em vez de enviar de novo. É o que acontece
  quando o processo termina durante uma chamada e a Toolbox já não tem o resultado,
  informa que ela falhou ou não a conhece.
- Um job que ainda estava na fila quando o serviço parou é suspenso, como qualquer
  outro.
- A prova não vale para um job do piloto criado por uma versão que ainda não guardava o
  journal de operações até o fim da janela: ele pode ter perdido as linhas quando o
  pipeline terminou. Atualize para esta versão sem nenhum job do piloto em andamento.
- A janela de recuperação é de sete dias a partir da criação da linhagem do job.
  Depois dela, a retomada recebe `expired` e nada é aplicado.
- Um job do piloto não terminado nunca é retomado a partir de um backup do banco; veja
  [Backup e restauração](#backup-e-restauração).

## Backup e restauração

Um backup de `history.db` não diz o que foi enviado depois dele: num banco restaurado, a
falta de uma linha do diário deixa de significar que a chamada nunca foi enviada. Por
isso, um job do piloto não terminado fica com o status `error`
(`recovery_required: database_restored`), e o documento precisa ser enviado de novo. As
decisões, os efeitos e o diário ficam para consulta até a limpeza periódica. Isso vale
**só para jobs do piloto**: os outros seguem a
[recuperação automática](f9-automatic-recovery.md) como antes.

1. **Faça o backup**, com o serviço rodando ou parado:

   ```bash
   docker compose exec acessilia \
     python -m backend.database_backup backup /app/var/data/history-2026-12-24.db
   ```

   Não copie `history.db` com o serviço rodando: parte dos dados ainda está no arquivo
   `-wal`. O comando grava um arquivo único e completo, legível só pelo dono, e nunca
   substitui um existente; o sistema de arquivos do destino precisa aceitar hard links.
   Não é uma cópia idêntica: ela já sai pronta para ser restaurada. Os jobs do piloto não terminados já ficam encerrados na cópia;
   o banco do serviço não muda. A cópia contém pedidos de jobs e hashes de token, então
   guarde-a em lugar privado. Leve-a para outra máquina: no mesmo volume, ela não protege
   contra a perda do disco.
2. **Restaure**: pare o serviço, tire do lugar `history.db`, `history.db-wal` e
   `history.db-shm` e ponha a cópia no lugar de `history.db`. Mantenha o dono do arquivo
   original.
3. **Se a cópia não veio do comando** (snapshot da máquina, arquivo copiado), marque-a
   antes de iniciar o serviço:

   ```bash
   docker compose run --rm acessilia python -m backend.database_backup mark-restored
   ```

   O comando se recusa a rodar com o serviço ativo e pode ser repetido.
4. **Inicie** o serviço.

**O que é garantido.** O piloto só repete uma chamada com prova de que ela nunca foi enviada,
ou de que pode ser repetida. Quando a prova se perde, como numa restauração, o job para. É uma
regra cautelosa sobre o que o serviço consegue provar, não uma promessa sobre o que o
provedor executou.

**Limite.** O serviço não percebe sozinho uma restauração
([#1291](https://github.com/A11yDevs/acessilia/issues/1291)). Se a cópia veio de outro lugar
e o passo 3 for pulado, um job do piloto pode ser retomado com uma prova que não vale
mais. Em homologação e produção, informe o arquivo do compose com `-f`.

## O tempo que o job declara

Antes do primeiro envio, o trabalho que falta precisa caber na janela. O passo
declara o maior tempo que os limites configurados permitem:

```text
teto(fórmulas / VISION_CONCURRENCY) x (2 x (TOOLBOX_RETRIES + 1) + 1) x TOOLBOX_TIMEOUT_SECONDS
```

Cada fórmula pode usar todas as tentativas de gerar o recorte, todas as de
armazená-lo e uma espera pela operação. A espera já inclui armazenar o recorte;
a conta é, de propósito, um limite superior. Com os padrões (2, 1 e 3600 s), uma
obrigação de até 66 fórmulas cabe em sete dias. Uma maior é recusada com
`window_exceeded`; reduza `TOOLBOX_TIMEOUT_SECONDS` para aceitá-la.

A retomada refaz a conta para as fórmulas ainda sem decisão, com o tempo que resta na
janela. Por isso, pode recusar um job que foi aceito quando começou.

## Os limites aprovados para a 0.3.0

A AEP-0002 e a AEP-0003 foram aceitas com quatro pontos para decidir depois. O
mantenedor os aprovou em 2026-12-26, como esta página os descreve
([#PRNUM](https://github.com/A11yDevs/acessilia/pull/PRNUM)):

| Ponto | Aprovado para a 0.3.0 |
| --- | --- |
| Significado do resultado | Um reconhecimento aceito grava uma decisão, um efeito e um progresso da sua fórmula, em uma transação |
| Combinação suportada | Um servidor, `obligations@2.4` e `math.recognize@2` servida pelo `pp-formulanet` |
| Limites numéricos | Janela de sete dias e a conta da seção anterior: até 66 fórmulas em uma obrigação com os valores padrão |
| Ligar e voltar atrás | Só para jobs novos, desligado por padrão, não para produção. Um job inscrito mantém o modo até terminar e não é retomado de um banco restaurado |

O reinício do servidor e a queda de energia ficam fora da garantia
([ADR-0044](adr/0044-recoverable-identified-operations.pt-br.md)). Esta aprovação não liga
nada nem declara critério cumprido. Mudar um valor daqui exige nova decisão e repete a
corrida integrada, se ela já tiver começado.

## Outros efeitos

- O job não lê nem grava o cache do documento inteiro, porque um acerto de cache
  não prova uma decisão.
- O journal de operações do job é mantido até o fim dos seus sete dias, mesmo que o job
  termine ou seja cancelado.
- A limpeza periódica remove o conteúdo das linhagens expiradas. Ela só apaga o
  ponteiro de um job quando a linhagem foi recolhida e não há registro do job nem
  checkpoint. Não libera capacidade na Toolbox.

O tratamento de cada operação remota na retomada está em
[Automatic recovery](f9-automatic-recovery.md), em inglês.
