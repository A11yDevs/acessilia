# 0038. Fragmentos de domínio curados: o contrato planning/domain-fragment@1

Inglês: [versão em inglês](0038-domain-fragment-contract.md).

- **Status:** Proposta
- **Data:** 2026-11-30
- **Componentes:** core, Toolbox
- **Issues:** [#640](https://github.com/A11yDevs/acessilia/issues/640), [#934](https://github.com/A11yDevs/acessilia/issues/934), [#632](https://github.com/A11yDevs/acessilia/issues/632)
- **Relacionadas:** [ADR-0029](0029-symbolic-core-every-step-planned.pt-br.md) (o domínio é composto de fragmentos versionados), [ADR-0037](0037-causal-planning-profile.pt-br.md) (o perfil causal que os consome), [ADR-0004](0004-single-source-of-truth-for-contracts.pt-br.md) (propriedade dos contratos)

## Contexto

A ADR-0029 decidiu que o domínio efetivo é formado pelas ações de workflow do core mais os fragmentos PDDL curados das capacidades, **e das versões**, do snapshot do catálogo, e que a composição verifica nomes e tipos sem traduzir schemas de ferramentas. Não existia formato de fragmento:

- O `core/pddl.py` da Toolbox deriva "fragmentos" dos manifests das capacidades (`semantics.requires/produces`). Seus predicados não têm parâmetros, seus tipos são adivinhados pelo prefixo do nome, e ele serve só a versão mais recente. É a tradução genérica que a ADR-0029 e a #632 descartam.
- O core carrega um único domínio congelado (2.4) e não compõe nada.

A ADR-0037 faz o piloto de fórmulas (#934 PR 2) depender dessa composição e proíbe um segundo mecanismo. Sem um schema comum, o piloto fica bloqueado.

## Decisão

### O documento de fragmento

Um fragmento é um documento JSON validado pelo JSON Schema `planning/domain-fragment@1` (`$id` `urn:a11y-devs:schema:planning-domain-fragment:1`, `libs/core/src/acessilia_core/planning/schemas/domain-fragment-1.schema.json`):

- `owner`: ou uma capacidade na sua versão exata de contrato (`{"capability": "math.convert", "version": 1}`), a mesma versão inteira que o catálogo e o SDK fixam, ou o core (`{"core": nome, "version": n}`) para as ações de workflow do core.
- `revision`: a revisão curada do fragmento para aquele dono e versão. Uma correção no fragmento sem novo contrato de capacidade a incrementa.
- `requirements`: um subconjunto não vazio de `:strips :typing :negative-preconditions :equality :action-costs`. Qualquer outro exige uma nova versão do schema. As declarações de um fragmento implicam seus requisitos e são recusadas sem eles: sempre `:strips`; `:typing` quando ele declara um tipo ou um predicado tipado; `:action-costs` quando ele declara `total-cost`.
- `types` (`{filho: pai}`), `predicates` (`{nome: [tipos]}`) e `functions`, em que só `total-cost` é permitida.
- `actions`: cada uma com `name`, `binding` (a capacidade e a versão do dono, ou `"symbolic"` para ações do core) e seu texto `pddl`, `(:action ...)`, escrito à mão.

Versões e revisões são inteiros JSON: `1.0`, que o JSON Schema admitiria, é recusado, para que todo produtor escreva e calcule o hash dos mesmos bytes.

O digest de um fragmento é o SHA-256 do seu JSON canônico: chaves ordenadas, sem espaços (separadores `,` e `:`), caracteres não ASCII em UTF-8 (`acessilia_core.hashing.canonical_json`, a política do hash do manifesto). Um fragmento é construído só a partir desse texto canônico; todo o resto, inclusive o digest, é derivado dele e imutável, então a identidade sempre descreve o conteúdo composto.

O subconjunto PDDL admitido numa ação é: nas pré-condições, `and`, átomos, `not` de um átomo (com `:negative-preconditions`) e `=` ou `not =` entre dois parâmetros (com `:equality`); nos efeitos, `and`, átomos, `not` de um átomo e `(increase (total-cost) <inteiro decimal>)` (com `:action-costs`). Os parâmetros são variáveis únicas (`?nome`) de tipos declarados.

### Composição

`acessilia_core.planning.fragments.compose(base, fragments, offered=...)` compõe um fragmento do core (a base) com fragmentos de capacidade. `offered` é o snapshot do catálogo como referências `capacidade@versão`, a forma de `toolbox_gate.capability_ref`. Todo chamador precisa informá-lo; `None`, que compõe sem catálogo, é só para fixtures e verificações offline, nunca uma alternativa em produção. Ela recusa, citando o fragmento e o símbolo:

- uma capacidade composta duas vezes, ou numa versão que o snapshot do catálogo não oferece;
- um tipo redeclarado com outro pai, um pai ou ancestral não declarado (qualquer que seja a ordem de declaração, e entre fragmentos) ou um ciclo de tipos;
- um predicado redeclarado com outra assinatura, ou que use um tipo não declarado;
- um nome de ação definido duas vezes; uma ação fora do subconjunto admitido, com uma seção malformada, um parâmetro repetido ou inválido, um predicado desconhecido, uma aridade errada, uma variável não declarada ou uma variável cujo tipo não seja subtipo do tipo do predicado;
- uma ação de capacidade não vinculada ao dono do seu fragmento, ou uma ação do core vinculada a uma capacidade.

A saída é determinística e não depende da ordem dos fragmentos. Ela traz o texto do domínio, seu digest, um `FragmentRef` (tipo de dono, dono, versão, revisão, digest) por fragmento e um mapa somente leitura de cada ação para o seu vínculo (capacidade e versão), ou para `None` numa ação simbólica. As referências são a parte de domínio da identidade de plano e checkpoint da ADR-0037; o mapa de vínculos é como um executor resolve uma ação, nunca os comentários do texto PDDL.

O core lê só o PDDL necessário para verificar nomes e tipos (`planning/pddl_sexpr.py`). A validação PDDL completa é a do tradutor do Fast Downward, no job fixado do CI.

### Backends

Só o Fast Downward planeja um domínio composto. O planejador interno interpreta só o domínio 2.4; isso está de acordo com a ADR-0037 e restringe o "os dois backends" da ADR-0029 ao perfil 2.4, como a ADR-0037 propõe. O job de CI da #790 resolve fixtures compostas e recusa qualquer uma delas ausente ou pulada.

### Propriedade e transição

Pela ADR-0004, os contratos operacionais que a Toolbox publica pertencem à Toolbox. Esta ADR propõe que a Toolbox adote este schema e sirva fragmentos curados por capacidade e versão (REST `/planning/domain-fragments` e recursos MCP), no lugar dos derivados. O schema tem uma única fonte: a Toolbox o publica, como faz com seus outros JSON Schemas, e o core confere sua cópia com essa publicação num teste de contrato, como `scripts/check_capability_contract.py` faz com as capacidades. A Toolbox nunca importa o core. Até a Toolbox publicá-lo (acessilia-toolbox#221):

- fragmentos curados podem ficar no core, sob este schema, como dependência declarada e temporária (ADR-0037);
- critério de saída: a Toolbox serve os mesmos documentos para as capacidades e versões do seu snapshot de catálogo, e o core passa a lê-los de lá.

### O que não é decidido aqui

- A base de produção do core no perfil causal e os fragmentos reais de fórmulas (#934 PR 2).
- Ligar um domínio composto ao `PlanningEngine`, sua recusa pelo planejador interno em tempo de execução e a identidade do perfil (#934 PR 3, ADR-0037).
- Levar os estágios fixos para ações, reduzir o `toolbox_gate` a relatório e migrar método a método (#640 PR 2, fatias seguintes).

## Consequências

- O piloto tem um contrato sobre o qual se apoiar, sem um segundo mecanismo de composição.
- Os fragmentos derivados da Toolbox não são compatíveis com este schema. Adotá-lo é trabalho seguinte na Toolbox, que a revisão desta ADR pede que seus responsáveis aceitem.
- O domínio 2.4, sua descrição e seu par congelado não mudam (`test_domain_identity`).
- Conformidade:
  - `libs/core/tests/test_domain_fragments.py` cobre o schema, o digest, a imutabilidade e cada recusa acima;
  - os testes `fast_downward` de `libs/core/tests/test_fast_downward_domain.py` resolvem fixtures compostas no job fixado do CI.
- O aceite exige a revisão dos responsáveis pelo Core e pela Toolbox (processo de ADR, passos 4–5) num PR posterior. Mesclar esta infraestrutura experimental não aceita esta ADR, nem a ADR-0029 ou a ADR-0037; a restrição de backends por perfil se resolve quando elas forem aceitas, antes de um domínio composto ser ativado.
