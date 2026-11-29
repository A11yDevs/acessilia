# Qualificação da normalização por página (#948)

Inglês, versão normativa: [English version](normalization-granularity.md).

A [ADR-0033](../adr/0033-page-normalization-goals.pt-br.md) escolhe coortes por
página no Core 0.3.35. O detector planeja avaliação de toda a prosa não vazia
fornecida por página, sem executar `norm_fix`. O protocolo de aceite remoto limitado, SDK 0.7.1,
`document.text.normalize@1`, Docstruct 0.5.8 e provider 1.0.0 permanecem iguais.
As correções da revisão acrescentam evidências de coordenação, não um algoritmo.
O wrapper legado de fusão continua como dívida separada.

## Escopo e aceite

Tipos elegíveis: `paragraph`, `heading`, `title`, `list_item` e `caption`.
Texto vazio/nulo, código, tabelas, fórmulas, notas de rodapé e cabeçalhos/rodapés
correntes ficam fora dessa avaliação de prosa. A detecção de fórmulas não muda.
Página `None` forma uma coorte. Cada alvo preserva id e texto independente:
não há concatenação, execução do algoritmo entre alvos ou previsão local pelo
conteúdo.

Uma meta `normalize-text` representa a coorte fornecida da página, incluindo
alvos limpos. Selecioná-la seleciona essa coorte; outra página não é antecipada.
A regra existente de alvos das obrigações ordinárias reúne os pré-requisitos
compartilhados de passos de documento antes do planejamento. Descobertas sobre
conteúdo restaurado criam coorte apenas com seus alvos ainda não cobertos, sem
reabrir conteúdo processado. Alvos seguem `(reading_order, id)`; ids das metas
são identidades imutáveis de criação. A poda sincroniza a observação pareada e
sua contagem. Cobertura aberta e revisões da saída aceita impedem avaliação
duplicada em descobertas parcialmente sobrepostas, inclusive resultados limpos.
Texto alterado pode receber nova identidade; coortes antigas fechadas sem
evidência de revisão mantêm cobertura conservadora. Hashes de revisão são
evidências de coordenação, não fingerprints RPC. `normalize-text-detected`
significa elegibilidade, não erro comprovado. Antes do replanejamento, uma coorte aberta perde alvos removidos,
reclassificados ou vazios; uma vazia e as dependências dela são removidas.
O histórico fechado preserva referências existentes; remoções estruturais
eliminam alvos inexistentes e descartam coortes vazias.

A fronteira semântica de falha/aceite é a coorte. Requisições técnicas continuam
limitadas a **256 alvos / 1.048.576 bytes UTF-8 serializados**. O handler existente
prepara as requisições, valida todas as observações e confere o contexto atual
antes de aplicar a coorte inteira. Falha posterior não aplica prefixo algum.
Contagens e mensagens distinguem alvos não vazios avaliados de alterações.
Texto sem alteração é sucesso e não ganha `norm_fixed`. Demais metadados dos
elementos e o algoritmo de uma passagem são preservados. Normalização permanece
não crítica. Um único alvo inválido/acima do limite recusa todos antes do
despacho. Observação permanentemente inválida ou falha no segundo lote não
aplica prefixo; coortes com falha produzem avisos de degradação e entrega não
armazenável em cache. Mesmo página limpa agora depende do provider remoto; sua
indisponibilidade segue a mesma política, sem omitir a meta.

Checkpoints antigos aceitos mantêm metas por elemento/multialvo, ids,
dependências, tentativas e resultados confirmados. Não são reagrupados
silenciosamente. A regressão de upgrade com arquivos interrompe um plano do
detector congelado de 0.3.34 depois do primeiro resultado que não é ponto fixo
e retoma sob o novo detector: o resultado confirmado não é normalizado outra
vez. Outra regressão preserva o reinício da fonte quando a identidade do
provider é incompatível. Testes de grafos serializados cobrem dependências
legítimas e implícitas obsoletas no replanejamento, mantendo o histórico fechado.
Mudar hash PDDL ou invalidar todos os checkpoints não substitui essas verificações.

## Medições HTTP com planos reais

O [driver](../../scripts/bench/normalization_plans.py) executa detector,
planejador e executor por HTTP autenticado real contra uma Toolbox isolada.
O detector antigo é compilado do Core imutável `0dc033a4` (0.3.34), como oráculo
do benchmark, nunca fallback de runtime. As duas políticas usam o mesmo handler
remoto do commit originalmente revisado `bd2af16b6711b2e5b0074a2c538ed9b85de3132a`.
O artefato vincula essa revisão consumidora aos hashes das fontes. As correções
posteriores de ciclo de vida são qualificadas por regressões de correção, sem
nova medição nessa amostra histórica. A comparação isola políticas de detector
no mesmo consumidor, não duas releases completas. O checkout da Toolbox está limpo em
`ddfad29ae187883b7323d9252d9a20faf5527d90`. Armazenamento em filesystem e Redis
8.6.1 são reais. Entradas, versões, hashes das fontes, as três execuções, bytes,
CPU, pico de RSS e linhas de journal estão no
[artefato compartilhado](normalization-granularity-measurements.json).

São três execuções por política/caso em um processo Core novo por perfil, com
**5 ms sintéticos por RPC**. As medianas incluem detector, planejamento e
execução; extração/exportação e início do processo Python ficam fora. É evidência
controlada em loopback, não latência de produção.

| Caso | Metas antigo → página | RPCs/execução antigo → página | Mediana ms antigo → página | Pico Core isolado MiB antigo → página |
|---|---:|---:|---:|---:|
| 64 alvos alterados, uma página | 64 → 1 | 64 → 1 | 2.441,4 → 56,2 | 78,9 → 71,2 |
| 1 alterado + 63 limpos | 1 → 1 | 1 → 1 | 45,4 → 53,0 | 71,2 → 71,2 |
| 64 alvos limpos | 0 → 1 | 0 → 1 | 9,6 → 54,1 | 64,7 → 71,2 |
| 64 alterados, quatro páginas | 64 → 4 | 64 → 4 | 2.317,0 → 150,7 | 78,5 → 72,6 |
| 257 alterados, partição por quantidade | 257 → 1 | 257 → 2 | 9.450,4 → 109,5 | 84,8 → 73,7 |
| Dois alvos grandes, perto do teto de bytes | 2 → 1 | 2 → 1 | 334,6 → 283,9 | 98,6 → 91,3 |

O caso denso envia 37.036 → 6.544 bytes multipart e recebe 90.604 → 15.071
bytes por execução. Seu journal registra 64 → 1 linhas. O caso misto, porém,
envia 577 → 6.544 bytes e recebe 1.414 → 15.385 bytes. Retirar a previsão local
tem custo real com texto limpo; batching não é melhora universal. Perto do teto,
o corpo multipart novo tem 1.049.014 bytes; a parte JSON continua abaixo do
limite contratual de 1.048.576 bytes. O overhead multipart não faz parte desse
teto JSON.

Para quatro jobs concorrentes, cada um com três execuções de página densa,
antigo → página usa 768 → 12 RPCs; tempo total, incluindo início dos processos,
é 10.319 → 2.006 ms. São processos isolados concorrentes, não uma estimativa de
RSS por threads. O pico inclui Python/imports e as três execuções do worker.
Página não é limite rígido de memória; não se afirma teto para o documento.

Consultas de cache foram ignoradas nesses perfis. `no_cache` da Toolbox ignora
a consulta, mas ainda publica resultados cacheáveis. A sondagem posterior de
cache quente obteve três hits em três chamadas; já estava quente, sem comparação
frio/quente. Ao fim do benchmark principal, o cache isolado tinha 268 chaves,
3.714.048 bytes usados e pico de 5.725.088 bytes na vida do processo. A memória
inicial não foi amostrada. O filesystem cresceu de 2 arquivos / 14.875 bytes
após a sondagem de preparação para 536 / 2.370.614 após o benchmark. Os totais
incluem ambas as políticas e jobs repetidos; não demonstram amplificação por
política. Mudanças de retenção continuam em #956/#958.

## Evidências de consistência e limites

- Testes diferenciais canônicos e de retomada do pipeline completo passam sem
  alterar `HARNESS_FILES`, casos ou referências históricas. Goldens do manifesto
  acrescentam intencionalmente metas/observações de avaliação por página; cópias
  do serviço e Core continuam idênticas.
- Um caso de pipeline com 257 alvos do detector real morre no segundo lote,
  verifica ausência de aceite em todos os alvos, retoma de arquivos e produz
  o canônico ininterrupto. Testes de seleção executam só a página escolhida;
  conteúdo restaurado exclui alvos antigos já concluídos.
- A sondagem HTTP real existente confirma separadamente atomicidade, reidratação
  de arquivos, ids do journal SQLite estáveis após reinício e reunião com o
  resultado original do primeiro lote sem consulta de cache. Ela usa o mesmo protocolo
  de aceite multialvo; os testes completos cobrem detector/plano. O artefato
  bruto preserva os dois escopos de evidência.
- Reclassificação real do alvo central, remoção estrutural efetiva, descoberta
  invertida/sobreposta, saída que não é ponto fixo e entradas alteradas têm
  regressões de ciclo de vida com validação de grafo/JSON. Exemplos de reparo
  Unicode e junção de cauda produzem texto idêntico nas duas ordens de operação;
  é evidência limitada, não prova de comutatividade universal (#934).
- Cancelamento após a resposta final ainda espera o worker, pode confirmar o
  passo inteiro e nunca publica o job cancelado. A política existente é mantida;
  não promete desfazer gravações remotas.
- Agrupar invocações independentes no executor foi rejeitado: composição durável
  dos grupos e aceite em checkpoints separados exigiriam outro protocolo. Uma
  meta do documento inteiro ampliaria seleção, falha e memória. Reutilizar um
  cliente HTTP por execução não foi necessário; o cliente existente por
  obrigação já atende todos os lotes técnicos.
- Isso não transfere composição causal ao PDDL (#934), remove o wrapper de
  fusão (#804), muda a política de compatibilidade (#955), qualifica qualquer
  corpus ou estabelece SLOs de produção.

## Reprodução

Use o ambiente da Toolbox fixada com extra de cache, Redis e um terminal por
servidor. Inicie Redis em loopback, sem persistência:

```bash
redis-server --bind 127.0.0.1 --port 18795 --save '' --appendonly no
```

Execute o [servidor exclusivo de qualificação](../../scripts/bench/normalization_toolbox.py)
com o interpretador da Toolbox e um diretório temporário vazio:

```bash
TOOLBOX_API_KEY=normalization-benchmark /path/to/acessilia-toolbox/.venv/bin/python scripts/bench/normalization_toolbox.py \
  --toolbox-root /path/to/acessilia-toolbox \
  --storage-root /tmp/normalization-qualification \
  --pid-file /tmp/normalization-qualification.pid
```

No repositório do Core:

```bash
uv run python scripts/bench/normalization_plans.py \
  --base-url http://127.0.0.1:18794 \
  --legacy-ref 0dc033a4d5d5a8d410b79faf7d1b0081bd310f43 \
  --storage-root /tmp/normalization-qualification \
  --iterations 3 --delay-ms 5 --out /tmp/normalization-plans.json
redis-cli -p 18795 dbsize
redis-cli -p 18795 info memory
```

Opcionalmente passe o número no arquivo pid em `--server-pid` para amostrar
CPU/RSS do servidor. A sondagem inicial, a sondagem adicional de retomada e as
amostras de cache publicadas são identificadas separadamente; uma reprodução
limpa não precisa repetir seus totais agregados de armazenamento. Os servidores
usam padrões de desenvolvimento em loopback. Encerre-os após qualificar. Nenhuma
dependência da Toolbox é acrescentada ao Core.
