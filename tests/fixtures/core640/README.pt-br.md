# Fixtures do journal da Core #640, versão 1

[English](README.md)

`v1/journal.json` registra cenários sintéticos de falha do journal existente do
Core, nas revisões e referência de contrato candidato indicadas no arquivo.
Cobre falhas de leitura SQL e COMMIT antes da reserva, após a reserva e após
possível admissão com resposta perdida (`unresolved`). Os oráculos exigem nenhuma
chamada durante a falha, rollback sem alterar registro existente, `unknown` em
vez de ausência comprovada na consulta falha e recuperação da mesma operação e
autoridade em um registry novo quando já existe correlação.

`tests/test_core640_journal_fixtures.py` exercita as transações SQLite e o registry
reais. Só a instrução SQL escolhida falha; o banco é temporário e o registro
preexistente de outra tarefa precisa sobreviver. Como nos testes unitários já
existentes do journal, `tests/conftest.py` pressupõe um build SQLite qualificado.
São testes da lógica, sem certificar SQLite do host, queda de energia, HTTP real
ou providers.

`math.recognize@1` é um rótulo opaco de correlação, sem aprovação de capacidade
ou provider final. Slots estáveis por chamada/alvo e consumo lógico de PL-02
dependem de entregáveis #632/#639. Não há journal novo, contrato público de
transporte, chave de consumo ou protocolo de compromisso. Defaults de verificação
e durabilidade permanecem iguais e nenhum gate de release é declarado.

Veja as [fixtures da biblioteca e dependências](../../../libs/core/tests/fixtures/core640/README.pt-br.md).
Preserve v1 e suas identidades de origem; use outra versão para contratos alterados.

```sh
test-heavy python -m pytest -n 0 tests/test_core640_journal_fixtures.py
```
