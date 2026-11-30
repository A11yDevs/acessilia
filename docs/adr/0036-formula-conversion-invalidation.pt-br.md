# 0036. Conversões de fórmula são invalidadas seletivamente e regeneradas fora do plano

- **Status:** Aceito
- **Data:** 2026-11-29
- **Componentes:** core
- **Issues:** #871, #640, #867, #840

Inglês, versão normativa: [English version](0036-formula-conversion-invalidation.md)

## Contexto

A matemática inline da prosa roda dentro do plano como a obrigação
`mark-inline-math` do documento (#640, M4b). As conversões de fórmula
(`verbalize-formula`) leem as variáveis que o documento inteiro usa para marcar
produtos implícitos: `h(12 + h)` só é falado como "h vezes" quando o documento
mostra `h` como variável. Um bloco que o plano acrescenta pode trazer evidência
de variável depois de uma conversão já ter rodado.

Até a #871 o passo reagia descartando `metadata["mathml"]` e
`metadata["verbalization"]` de toda fórmula não vazia e deixando a construção
canônica regenerá-las (`_enrich_math_blocks`). O descarte global trazia dois
problemas: uma fórmula que nenhuma variável nova afeta era convertida de novo,
e uma conversão fornecida pelo extrator não podia ser distinguida de uma que o
core produziu. O teste de evidência também procurava o caractere `$`, que uma
moeda (`R$ 10,00`) tem embora não seja um trecho de matemática inline.

Reabrir a obrigação `verbalize-formula` em vez disso colocaria a regeneração de
volta no plano, com seus providers, falhas e validação. Essa é a direção de
manutenção de verdade da #619 e da #852, não o que a conversão precisa aqui: a
construção canônica recalcula uma função determinística da fórmula e das
variáveis finais do documento.

## Decisão

1. **A regeneração continua uma projeção fora do plano.** Uma nova marca de
   matemática inline não reabre `verbalize-formula`; a obrigação continua
   `satisfied` porque seu método rodou e sua evidência vale. O construtor do
   payload roda a invalidação seletiva mais uma vez contra o manifesto final
   antes de projetar o documento, então evidência que um passo planejado
   posterior acrescenta também é pesada. O que não pode ser garantido é
   descartado, e a construção canônica o recalcula a partir do manifesto final.
2. **A invalidação é seletiva.** Uma conversão só é descartada quando as
   variáveis do manifesto final mudam o LaTeX que a conversão enviou
   (`mark_implicit_products` da fórmula normalizada). Uma fórmula que nenhuma
   variável nova afeta mantém seu resultado.
3. **Uma conversão carrega sua proveniência.** `mathml` e `verbalization` são
   registrados com as variáveis que usaram e um digest do valor produzido
   (`metadata["formula_conversion"]`). Um resultado sem essa proveniência veio
   do extrator e deve ser preservado; um resultado cujo digest não confere mais
   foi corrigido por outro passo e também deve ser preservado. O core invalida
   só o que ele escreveu e pode provar que está obsoleto.
4. **A evidência é o trecho reconhecido.** O passo pesa um elemento pelos
   trechos que `docstruct.text.math_spans` identifica, não pela presença de `$`.
   Moeda e um delimitador solto não são evidência de variável.
5. **Só os resultados dependentes de variável são invalidados.** `mathml` e
   `verbalization` dependem das variáveis do documento. O LaTeX e um
   `latex_normalized` legado não dependem e ficam.

## Consequências

- Um replanejamento que acrescenta evidência de variável não reconverte mais
  toda fórmula: conversões preservadas evitam chamadas à Toolbox, e só as
  afetadas são regeneradas pela construção canônica.
- Uma conversão do extrator, ou uma corrigida fora do plano, sobrevive ao
  passo. O manifesto carrega uma chave derivada,
  `metadata.formula_conversion`, com as variáveis e digests; é proveniência
  para a execução, não um campo canônico novo: o construtor do payload a
  filtra, então o documento entregue não a expõe.
- Uma conversão feita por um core anterior a este ADR não tem proveniência e é
  preservada. É a escolha conservadora: o core não pode provar que ela está
  obsoleta. Conversões posteriores registram o suficiente para decidir.
- A política vive em
  `acessilia_core/pipeline/formula_conversions.py`; a construção canônica não
  muda. `libs/core/tests/test_formula_conversions.py` e
  `libs/core/tests/test_inline_math_method.py` cobrem os casos afetado, não
  afetado, fornecido pelo extrator, corrigido externamente, checkpoint e moeda.
- Reabrir obrigações continua sendo a opção quando um passo precisa de seus
  providers, falhas e validação no plano. Isso é acompanhado pela pesquisa de
  manutenção de verdade (#619, #852), não por esta decisão.
