# 0033. Planejar normalização de prosa como coortes por página

Inglês, versão normativa: [English version](0033-page-normalization-goals.md).

- **Status:** Aceita
- **Data:** 2026-11-28
- **Responsável:** Core; contratos do SDK e da Toolbox inalterados
- **Issues:** [#948](https://github.com/A11yDevs/acessilia/issues/948), #804, #640
- **Baseia-se em:** [ADR-0029](0029-symbolic-core-every-step-planned.pt-br.md), [ADR-0031](0031-job-goals-and-plan-selection.pt-br.md), [ADR-0032](0032-toolbox-runtime-library-placement.pt-br.md)

## Contexto

O Core 0.3.34 prevê a normalização localmente e cria uma meta `normalize-text`
por elemento alterado. Embora o método remoto aceite lotes, os planos do
detector padrão despacham ações e RPCs separadas. A previsão local também
executa o algoritmo antes do plano. A [qualificação](../architecture/normalization-granularity.pt-br.md)
compara planos reais do detector, não apenas um lote montado manualmente.

## Decisão

A partir do Core **0.3.35**, derivar uma obrigação ordinária `normalize-text`
para cada página com parágrafos, títulos, cabeçalhos de seção, itens de lista
e legendas não vazios fornecidos. A elegibilidade usa informações observadas de
tipo/texto/página; somente a Toolbox avalia e normaliza o conteúdo. Um resultado
limpo é uma observação bem-sucedida. Páginas desconhecidas formam uma coorte.
Os textos não são concatenados.

A unidade semântica é a **coorte da página na descoberta**, com alvos ordenados
por `(reading_order, id)`. O sufixo limitado descreve os membros na criação; o
id é uma identidade lógica imutável, não um vínculo à cobertura atual. Elementos
restaurados criam uma coorte apenas sobre a parte ainda não coberta desse subconjunto fornecido. Nunca
reabrem nem entram em coorte já confirmada. A partição técnica é separada:
limites de quantidade/bytes do SDK podem exigir várias RPCs por obrigação.

O planejador seleciona a coorte como meta. O executor trata somente obrigações
selecionadas e seu fechamento de dependências. São obrigações ordinárias, sem
novos registros `DocumentStep`: a regra existente por alvo comum fornece a
união dos pré-requisitos de passos de documento, inclusive os que podem alterar
a entrada. Não há antecipação de ação futura através de predecessor. Antes do
replanejamento, remover alvos inaplicáveis das coortes abertas de normalização
e remover coortes vazias, observações pareadas e referências a elas. A poda
sincroniza as duas listas de alvos e a contagem da observação sem renomear uma
meta selecionada. O histórico fechado mantém alvos existentes mesmo após
reclassificação; remoções estruturais eliminam referências inexistentes e
coortes/observações que ficarem vazias.

Uma coorte é uma fronteira de aceite/falha. O handler existente copia sua
entrada, valida todos os lotes e confere novamente o contexto antes de aplicar
resultados. Falha em lote posterior não aplica prefixo algum. Um alvo inválido
ou acima do limite recusa toda a coorte antes do despacho; observação inválida
ou falha definitiva posterior deixa todos os alvos inalterados. Contagens e
mensagens distinguem alvos não vazios avaliados de alterações;
`norm_fixed` continua marcado somente nos elementos alterados. Normalização
permanece um refinamento não crítico. Retries técnicos mantêm a entrada original
imutável e as identidades do journal; não normalizam novamente um resultado
aceito. Mesmo páginas limpas dependem do provider de normalização. Sua
indisponibilidade segue a política não crítica existente: revisão humana/aviso
de degradação e entrega não armazenável em cache, sem fallback local nem
omissão de metas por disponibilidade.

A deduplicação considera alvos de coortes abertas e a revisão exata do texto
registrada após o aceite, inclusive resultados limpos. A observação pareada
`normalize-text-detected` armazena hashes da entrada tentada e da saída avaliada;
são evidências de coordenação, não fingerprints RPC nem previsão local. Esse
tipo de observação passa a significar elegibilidade para avaliação, não defeito
textual comprovado. `norm_fixed` sozinho não determina cobertura. Redescobrir
[B, C] após aceitar [A, B] avalia somente C; B legitimamente alterado recebe uma
nova identidade de coorte sem reabrir o histórico. Uma coorte com falha cobre
sua entrada tentada até ela mudar. Coortes antigas fechadas sem evidência de
revisão mantêm cobertura conservadora, impedindo uma segunda passagem sobre
saída sem proveniência suficiente.

Isso versiona a granularidade padrão das metas, sem mudar o schema do manifesto
ou a capacidade. Obrigações antigas `normalize-text` já aceitam vários alvos.
Manifestos/planos antigos aceitos mantêm ids, dependências, alvos e resultados
confirmados; não há invalidação geral nem fusão automática. O replanejamento
aplica as declarações atuais e preserva o histórico fechado justificado. A
rejeição existente por identidade de provider/configuração ainda reinicia da
fonte quando necessário. Bundle/hash PDDL e SDK permanecem iguais.

## Alternativas e consequências

| Alternativa | Decisão |
|---|---|
| Avaliação remota por elemento | Remove a previsão, mas mantém uma ação/RPC/entrada de journal por elemento. |
| Agrupar invocações já planejadas no executor | Preserva metas menores, mas exige composição durável do grupo e observações entre checkpoints independentes, aceite por meta e pré-requisitos variáveis. Evitar esse novo protocolo agora. |
| Uma obrigação para o documento inteiro | Minimiza ações, mas amplia memória e escopo de falha/seleção para todas as páginas. |
| Coortes por página | Escolhida: reutiliza aceite multialvo, restringe seleção e falha a uma página/coorte de descoberta e remove a previsão local. |

Páginas densas reduzem substancialmente RPCs, custo de planejamento e entradas
de journal. Páginas mistas/limpas enviam mais texto que a previsão local; uma
página limpa agora custa uma avaliação remota. É um custo explícito da execução
remota, sem alegação de melhora universal de latência. Tamanho da página não é
teto de memória: cópias e observações crescem com o conteúdo da coorte mesmo
com RPCs limitadas. Custos medidos e limites estão no relatório de qualificação.

O algoritmo local do wrapper legado de fusão permanece dívida separada da #804.
Retenção continua em #956/#958, política de compatibilidade em #955 e composição
causal no PDDL em #934. Não há política por aresta, serviço de antecipação ou
segunda linguagem de planejamento.
