# PR do `container-tests` (depois da PR B, antes do G10)

Condições acordadas com a arquitetura em 24/12/2026.

1. A primeira frase da PR diz que ela afrouxa uma regra do CI (hoje: zero testes pulados), para Marcelo decidir na revisão.
2. Lista fechada por ID do teste e motivo exato. O job reprova se um teste fora da lista for pulado e se um da lista deixar de existir ou de ser pulado.
3. Só entra na lista teste que roda de verdade em outro job do `ci.yml`. Confirmar nos logs os 17 (9 `test_profile_comparison`, 6 `test_dataset_references`, 2 `test_benchmark_adapter_smoke`) e citar o job de cada grupo. O que não rodar em lugar nenhum fica fora, e a arquitetura é avisada.
4. Sem instalação editável. A suíte roda com os pacotes da imagem. Um segundo comando roda só `test_runtime_of_this_checkout_is_accepted` e `test_comparator_starts_as_a_script_without_repository_on_pythonpath`, com PYTHONPATH em `libs/*/src`; ambos contam no relatório. `procps` entra no passo de teste.
5. Falhas novas nas suítes de docstruct, SDK e Core nessa imagem: corrigir a causa. Defeito da imagem de produção: avisar a arquitetura antes.
