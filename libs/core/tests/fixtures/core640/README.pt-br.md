# Fixtures independentes da Core #640, versão 1

[English](README.md)

Estas fixtures sintéticas exercitam contratos entregues na revisão Core
`c56b874119ac7562c7de4039e38c164a9d432fab` (develop após #1087, incluindo
#1086). São entradas e resultados esperados de testes, sem definir envelope
público de observação, protocolo de persistência ou checkpoint histórico real.

| Fixture | Fronteira de produção exercitada | Oráculo independente |
| --- | --- | --- |
| `v1/planning.json` | `obligations@2.4` estático, vínculo completo de manifesto/domínio, retargeting e retomada | Hash e plano congelados; mudanças com projeção idêntica recusadas antes dos handlers; estados dos passos e contagens exatas de chamadas |
| `v1/outcomes.json` | Erros tipados existentes do SDK no executor | Causa e obrigação falha preservadas; nenhuma chamada alternativa; relatório falho explícito sem replanejamento automático |

A fixture de planejamento usa os builders existentes de `pddl_support`: três
parágrafos, três obrigações selecionadas com `human-review` e uma dependência de
`o-dependent` para `o-first`. `PlannerAgent.plan` produz o plano congelado;
somente `generated_at` é fixado no timestamp sintético do manifesto. Os testes
excluem esse campo volátil ao comparar planos regenerados. A sequência e o custo são
específicos desta fixture do backend interno estático, sem exigir igualdade
universal entre backends.

Os handlers bem-sucedidos nos testes de continuidade são doubles determinísticos
de efeitos planejados comuns. O handler real de `human-review` tem teste separado
e continua malsucedido e não validado. A retomada serializa um snapshot e usa um
executor novo; não demonstra compromisso lógico durável nem qualificação de
reinício real de processo ou armazenamento.

Preserve entradas v1 e suas identidades/hashes originais. Mudanças contratuais
exigem outra versão de fixture. Não apresente estes dados como histórico real da
#908 nem invente adapters para janelas de checkpoint sem suporte.

## Dependências e limites

- Disponíveis: seam `PlanningEngine` e vínculos entregues pela #632; journal,
  autoridade e consumidores tipados da #1086; implementação da fatia operacional
  #255 integrada pela Toolbox #259. As fixtures de falha do journal estão em
  [`tests/fixtures/core640`](../../../../../tests/fixtures/core640/README.pt-br.md).
- Pendentes: fixtures acordadas de observação correlacionada/validators sob
  coordenação da #632 e correlação estável por chamada/alvo e integração de
  entrega aplicáveis da #639. Replay comprometido, colisões de consumo, entregas
  concorrentes, compromisso parcial e decisão/efeito/progresso atômicos ou
  recuperáveis de PL-02 param nessa dependência. Não há chave ou store de compromisso.
- Conteúdo/contexto alterados sob mesmo ID/tipo são testados **antes** do uso do
  plano, pelo vínculo completo do manifesto. Durante uma execução, estes testes
  cobrem retargeting/aplicabilidade existentes e efeitos esperados de predecessor;
  não certificam invalidação completa sensível ao contexto.
- Elegibilidade geral, reaquisição do catálogo (#940), limites de falha/descoberta,
  término tipado final e matriz suportada de backends/versões continuam pendentes.
- Bootstrap, invalidação seletiva de fórmulas ADR-0036 e exportação ADR-0026
  permanecem sob os testes existentes. Nenhuma capacidade de bootstrap vira ação
  planejada artificial, nem esta coleção reabre obrigações satisfeitas.

O contrato operacional candidato permanece Draft/Proposed e a ADR-0040 permanece
`observe`; ativação de verificação/durabilidade não muda. Esta coleção não
qualifica provider, define contrato final de reconhecimento/ausência de resultado,
adiciona dispatcher assíncrono ou UUIDv7/watermarks, nem conclui G07/G08 ou unidades 3/4.

Execute os módulos focais no ambiente existente, serialmente:

```sh
test-heavy python -m pytest -n 0 \
  libs/core/tests/test_core640_plan_validity.py \
  libs/core/tests/test_core640_observation_boundaries.py
```
