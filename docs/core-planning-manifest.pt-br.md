# O manifesto de planejamento do Core

Você também pode ler esta documentação em **inglês**: [English](core-planning-manifest.md).

Os checkpoints de um job guardam o manifesto a partir do qual o Core planeja e
executa. Ele tem dois contratos, com os mesmos campos e identidades diferentes
([#908](https://github.com/A11yDevs/acessilia/issues/908)):

| Contrato | `$schema` | `schema_version` | Schema |
|---|---|---|---|
| Histórico | `urn:a11y-devs:schema:processing-manifest:1.1.0` | `1.1.0` | `schemas/processing_manifest.schema.json` |
| Próprio do Core | `urn:a11y-devs:schema:core-planning-manifest:1.0.0` | `1.0.0` | `schemas/core_planning_manifest.schema.json` |

A Toolbox publica um schema diferente com a identidade histórica, que é a exceção
da [ADR-0031](adr/0031-job-goals-and-plan-selection.pt-br.md). O contrato próprio do
Core acaba com essa ambiguidade para os jobs que o usam.

Desde o Core 0.3.88, os jobs **novos** gravam o contrato próprio do Core:
`CORE_PLANNING_MANIFEST_WRITES` é `true` por padrão. Com `false`, os jobs novos gravam o
histórico e voltam a depender daquela exceção.

## Quando a opção vale

Ela vale uma vez, quando o manifesto do job é extraído pela primeira vez.

- Um job que já tem um checkpoint de manifesto mantém o seu contrato até terminar,
  qualquer que seja o valor da opção depois. Isso também vale quando outra configuração
  mudou e o documento é extraído de novo.
- Um job que parou antes de salvar o primeiro manifesto ainda não tem contrato.
  Por isso, segue a opção quando é retomado.
- Mudar a opção não invalida nenhum checkpoint e não repete nenhum passo.

A identidade faz parte do hash do manifesto, e o plano é vinculado a esse hash. Por
isso, um manifesto salvo nunca é reescrito de um contrato para o outro.

## Quando um job é suspenso

Um job cujos checkpoints declaram um contrato desconhecido, ou dois contratos
diferentes, não continua e não recomeça. Ele é suspenso com
`recovery_required: planning_manifest_contract`. O upload, os checkpoints e o
diário de operações são mantidos, com a limpeza de sempre
([Recuperação automática](f9-automatic-recovery.md)).

Um job retomado confere isso primeiro, em todos os seus checkpoints de manifesto,
enriquecimento, plano e execução. Isso inclui os que ele descartaria, como a execução
de outro plano. O checkpoint causal, experimental, mantém a própria verificação de
integridade.

## Como atualizar

Todos os processos que executam ou retomam jobs precisam **ler** os dois contratos antes
que algum deles grave o novo. O Core 0.3.68 e as versões mais novas leem os dois.

- **A partir da 0.3.68 ou mais nova,** atualize como de costume. Um
  `CORE_PLANNING_MANIFEST_WRITES=false` deixado no ambiente mantém a opção desligada:
  retire-o ou mude para `true`.
- **A partir de uma versão mais antiga, com mais de um processo,** defina antes a opção
  como `false`, atualize todos os processos, confira que não resta nenhum antigo e só
  então retire a definição e reinicie. Na ordem contrária, um processo antigo pode pegar
  um job que não consegue ler.

A opção também funciona com o perfil causal, experimental
(`PDDL_PLANNING_PROFILE=causal@1`). Um checkpoint causal cujo manifesto tem um contrato
desconhecido ou diferente é recusado e guardado para diagnóstico; ele não é reiniciado
pela política `incompatible`. A etapa causal então recorre à entrega do
`obligations@2.4`.

## Como voltar

**Desligar a opção** é seguro a qualquer momento. Os jobs novos usam o contrato
histórico, e os já iniciados terminam no contrato que têm.

**Voltar para uma versão que lê os dois contratos** também é seguro, mesmo que ela
não saiba gravar o novo.

**Voltar para uma versão que só lê o contrato histórico** exige drenar antes. Essa
versão recusa o registro novo, falha o job e **apaga os checkpoints dele**. Por isso:

1. Desligue a opção e reinicie os processos.
2. Espere até que todos os jobs no contrato novo terminem. Este comando lista os jobs
   que ainda têm arquivos nele:

   ```bash
   grep -rl "core-planning-manifest" "$DATA_DIR"/jobs/*/checkpoints/
   ```

3. Recuse os jobs que restarem. Cancele os que estão na fila ou em execução e peça um
   novo envio. Nenhuma versão retoma sozinha um job suspenso, então ele não impede a
   troca; os arquivos dele saem na limpeza de sempre.
4. Só então troque a versão.

Drenar ou recusar, **nunca retomar uma cópia mais antiga**. Não restaure um backup dos
checkpoints de um job, e não edite a identidade à mão para que uma versão antiga os
aceite. As operações remotas e as decisões do job podem já estar à frente dessa
cópia.
