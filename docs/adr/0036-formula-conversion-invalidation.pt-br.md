# 0036. Conversões de fórmula são invalidadas seletivamente e regeneradas fora do plano

- **Status:** Aceito
- **Data:** 2026-11-29
- **Componentes:** core, docstruct
- **Issues:** #871, #640, #867, #840
- **Emenda proposta:** [ADR-0037](0037-causal-planning-profile.pt-br.md) (Proposta; prospectiva e só para o perfil causal: a regeneração passa a ser ações planejadas). Esta ADR vale como está escrita para o perfil 2.4.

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
   payload é a única fronteira de invalidação seletiva, contra o contexto das
   páginas que vai entregar, não apenas contra o manifesto; o passo de inline
   math só marca. `docstruct.canonical.payload_math_variables` lê os mesmos
   blocos projetados que a construção canônica lê, então evidência excluída do
   payload também não é usada. O que não pode ser garantido é
   descartado, e a construção canônica o recalcula a partir dessa projeção.
2. **A invalidação é seletiva.** Uma conversão só é descartada quando as
   variáveis do contexto entregue mudam o LaTeX que a conversão enviou
   (`mark_implicit_products` da fórmula normalizada). Uma fórmula que nenhuma
   variável nova afeta mantém seu resultado.
3. **Uma conversão carrega sua proveniência.** `mathml` e `verbalization` são
   registrados com as variáveis que usaram e um digest do valor produzido
   (`metadata["formula_conversion"]`). Um resultado cujo digest não confere mais
   foi corrigido por outro passo e é preservado sem a atribuição obsoleta. Um
   resultado sem essa proveniência tem origem desconhecida: pode vir do extrator
   ou de um checkpoint escrito antes deste ADR. O core o preserva
   conservadoramente porque não pode provar que está obsoleto; não inventa
   proveniência retrospectiva.
4. **A evidência é o trecho reconhecido.** O passo pesa um elemento pelos
   trechos que `docstruct.text.math_spans` identifica, não pela presença de `$`.
   Moeda e um delimitador solto não são evidência de variável.
5. **Só os resultados dependentes de variável são invalidados.** `mathml` e
   `verbalization` dependem das variáveis do documento. O LaTeX e um
   `latex_normalized` legado não dependem e ficam.
6. **A invalidação é determinística; a regeneração é operacional.** A
   invalidação só remove resultados e não precisa de provider. Regerá-los chama
   a Toolbox (`math.convert`, `math.verbalize`); quando a capacidade está
   indisponível ou rejeita uma fórmula, vale a política de degradação existente:
   a fórmula mantém o LaTeX, a execução registra o aviso técnico e a obrigação
   `verbalize-formula` não é reaberta retroativamente. Este ADR não afirma que a
   regeneração sempre tem sucesso.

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
  preservada como origem desconhecida. É a escolha conservadora: o core não pode
  provar que ela está obsoleta. Conversões posteriores registram o suficiente
  para decidir.
- A política vive em
  `acessilia_core/pipeline/formula_conversions.py`; `payload_math_variables`
  vive em `docstruct.canonical`, para a invalidação e o enriquecimento
  compartilharem o mesmo contexto projetado. `libs/core/tests/test_formula_conversions.py` e
  `libs/core/tests/test_inline_math_method.py` cobrem os casos afetado, não
  afetado, origem desconhecida, corrigido externamente, checkpoint, payload e
  moeda.
- Reabrir obrigações continua sendo a opção quando um passo precisa de seus
  providers, falhas e validação no plano. Isso é acompanhado pela pesquisa de
  manutenção de verdade (#619, #852), não por esta decisão.
