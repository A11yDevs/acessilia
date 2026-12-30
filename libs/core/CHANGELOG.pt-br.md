# Changelog do Core

Inglês, versão normativa: [English version](CHANGELOG.md).

## Não lançado

### O bot entrega um texto de falha com `<` ou `&` (#1298)

- O bot envia as respostas como HTML, e o Telegram recusa a mensagem inteira por causa de um
  único `<` solto. O erro de um trabalho que falhou era enviado como veio, e o usuário podia
  ficar sem o motivo da falha. Agora ele é escapado e cortado para caber em uma mensagem, e
  também os outros textos que vêm da API ou do usuário: nome do arquivo, etapa, e-mail e os
  erros dos comandos.
- A mensagem de andamento era enviada como Markdown, em que um nome de arquivo com número
  ímpar de `_` ou `*` é recusado: a mensagem perdia o nome e parava de acompanhar o trabalho.
  Agora ela é HTML.

### Uma apresentação sem título recebe o nome do arquivo enviado (#333)

- Quando o primeiro slide não tinha título, a apresentação recebia como título o nome
  aleatório que o serviço dá ao arquivo, como "3c89a45f0ff7…", em todas as exportações.
  Agora recebe o nome do arquivo enviado, como os outros documentos já recebiam.
- O mesmo conteúdo enviado de novo com outro nome é processado de novo, em vez de receber do
  cache o título do primeiro envio. Os documentos em cache de antes não são reutilizados.

### Uma tabela lida só até o cabeçalho é pedida de novo (#370)

- Em uma tabela que é só uma imagem, uma leitura que traz apenas o cabeçalho é reconhecida e
  pedida de novo. No slide 4 do caso 006, as unidades ficavam com o texto do reconhecedor,
  "m m" para m² e m³, quando a leitura seguinte as trazia certas.
- Essa tabela recebe até três leituras em uma passada, não duas. As outras só são pedidas
  quando a anterior perdeu linhas ou células.

### Uma descrição em repetição ou uma fórmula inventada não é entregue no lugar de uma imagem (#370)

- Uma descrição recuperada de uma resposta cortada termina onde as últimas frases começam a
  se repetir, quando são ditas cinco vezes seguidas ou mais até o fim. No slide 37 do caso
  006, a mesma frase foi entregue 80 vezes: ela tem 14 palavras, e a Toolbox reduz
  repetições de até 12.
- Uma imagem que o modelo chama de fórmula é uma descrição quando o LaTeX não tem
  matemática: vazio, texto comum ou código de desenho. No slide 7, um gráfico de barras, o
  LaTeX vazio fazia o trabalho falhar, e os outros transformavam o gráfico em fórmula.
- Um slide mostrado como uma só imagem nunca é apenas uma fórmula. Sem uma descrição de pelo
  menos 40 caracteres, ele é pedido de novo e, se isso também falhar, é informado como não
  descrito. Em uma execução, o slide 7 foi entregue como uma fórmula inventada, sem os 20
  valores e sem aviso. Um slide que mostra somente uma fórmula segue a mesma regra.
- Quando um limite de uso do provedor encerra a execução com erro, o Core espera e pede de
  novo, até duas vezes. "Provider returned error", tudo o que a mensagem do OpenRouter diz,
  conta como um desses limites.
- As descrições de imagens são pedidas de novo uma vez, porque a versão do cache de regiões
  mudou.

### Uma fórmula que perdeu palavras não é entregue como matemática (#1274)

- A leitura de uma fórmula é recusada quando falta nela uma palavra de três letras ou mais da
  camada de texto, mesmo que a concordância de símbolos esteja acima do limite. No slide 36 do
  caso 006, "massa molar" foi lida como `\max\max\max` com concordância de 0,82, e o leitor
  de tela anunciava "max de max de max". O modelo de visão é consultado no lugar, e, se a
  leitura dele também falhar, a fórmula fica com o texto do documento.
- Acentos, maiúsculas e o idioma do nome de uma função (`sen`, `sin`) não contam como
  diferença. Em 78 leituras do reconhecedor da homologação, a regra recusou sete, todas
  erradas, e nenhuma correta.
- Uma palavra é procurada pelas suas letras, sem os espaços da leitura. Em uma fórmula com
  expoentes ou índices, elas podem estar em qualquer ordem. Palavras de uma ou duas letras,
  uma camada de texto com letras espaçadas e uma página escaneada não são conferidas, e só os
  nomes de funções em português e em inglês são tratados como iguais.
- Um `%` solto no que o modelo de visão escreve é escapado, e palavras lado a lado são marcadas
  como texto. O LaTeX tomava o primeiro como comentário, e a fórmula do slide 36 saía vazia; e
  as palavras eram faladas como uma só.
- `formula_recognition.lost_words` registra as palavras, ao lado de `rejected`, e o log também.
- As fórmulas recusadas passam a fazer uma chamada ao modelo de visão que antes não faziam.
  Essa chamada agora tem o limite da conferência de fórmulas (`FORMULA_CHECK_MAX_TOKENS`,
  1000), e não o geral (4096): no slide 36, o modelo repetiu a fórmula até ser interrompido.

### A comparação das duas extrações conserva a resposta recebida

- `document.fusion.compare@1` fechava o cliente HTTP em um segundo event loop. Com uma
  conexão que a Toolbox mantém aberta, o fechamento lançava `Event loop is closed` e a
  resposta já recebida era descartada. Com isso, a ordem de leitura, a escolha de tabelas, o
  resgate de texto omitido e o filtro antes do juiz eram recusados. A recusa da escolha de
  tabelas podia fazer falhar o documento inteiro.
- O cliente agora é fechado no event loop que o abriu, e um teste faz a chamada por uma
  conexão real mantida aberta.

### Uma resposta descontrolada do modelo de visão ocupa o modelo por menos tempo (#370)

- Um slide mostrado como uma só imagem recebe o limite de saída de uma imagem
  (`VISION_REGION_MAX_TOKENS`, 2000), e não o geral (4096). Na página 23 do caso 006, uma
  tabela periódica, o modelo se repetiu: uma resposta chegou ao limite de 10 minutos, e
  outra levou 8 minutos antes de ser pedida de novo. As descrições aceitas tinham no máximo
  1.600 caracteres.
- O campo `mentioned_elements` tem no máximo 40 itens de 80 caracteres, e `warnings`, 10 de
  300. Os limites vão no schema, e um servidor que decodifica por ele para ali. Se um
  provedor os ignora, as listas são encurtadas e a resposta é mantida.
- As descrições de slides mostrados como uma só imagem são pedidas de novo uma vez, porque a
  chave do cache de regiões inclui o limite.

### As imagens de um documento vão ao modelo de visão com até 1280 pixels (#370)

- O lado maior do recorte de uma imagem passa de 2000 para 1280 pixels quando a origem é um
  documento. No servidor de homologação, em CPU, uma chamada levou 83 s em vez de 132 s para
  um slide com gráfico, cujos 20 valores foram lidos do mesmo jeito.
- Uma origem que é ela mesma uma imagem, como uma foto enviada pela interface, continua com
  2000: em uma foto, a descrição feita com 1280 deixou de citar uma grua.
- Os recortes de tabelas e fórmulas não mudam. As descrições de imagens cujo recorte
  diminui são pedidas de novo uma vez, porque a chave do cache de regiões é a imagem.

### Tabelas que são só uma imagem são lidas de novo pelo modelo de visão (#1364)

- O reconhecimento de texto não guarda os expoentes: no slide 6 do caso 006, 10⁸ m foi
  entregue como "108m" e 10¹⁷ m como "1011 m", sem aviso. Uma tabela estruturada sem texto
  sob ela no PDF, ou em uma origem que é uma imagem, agora é lida de novo da imagem, uma
  vez, com até 1280 pixels.
  A nova leitura substitui o texto reconhecido quando tem palavras suficientes em comum e
  pelo menos o mesmo número de linhas com texto. Uma leitura que perdeu linhas é pedida mais
  uma vez, o que pode levar uns quatro minutos. Só o número de linhas é comparado, e não o
  que cada uma diz. Uma linha que volta sem a célula vazia a recebe de volta da tabela
  reconhecida, para que os valores fiquem nas suas colunas; quando isso não é possível, a
  leitura é recusada.
- No máximo 10 tabelas de um documento são lidas de novo por esse motivo. Uma tabela acima do
  limite, ou cuja nova leitura falhou ou foi recusada, fica com o texto reconhecido, e o
  leitor é avisado das páginas a conferir (`canonical_metadata.pddl_unread_image_tables`).
- Quando a Toolbox falha ao ler a camada de texto, nenhuma tabela é lida de novo e o resultado
  não vai para o cache, então o próximo pedido tenta outra vez. A `document.text.spans` é
  informada como capacidade opcional de `table-enrichment`.
- Segue a opção `TABLE_VISUAL_REVIEW`, como a revisão de tabelas mal lidas. Cada tabela leva
  de um minuto e meio a quatro minutos no servidor de homologação, que usa CPU.

### A conferência das regiões de fórmula é repetida, e o leitor sabe o que não foi conferido (#1341)

- `_classify_formula_regions` tem a segunda passagem que imagens e tabelas já tinham: depois de
  `VISION_RETRY_PASS_DELAY_SECONDS`, as regiões cuja chamada falhou, ou que o disjuntor aberto
  pulou, são perguntadas mais uma vez. Um modelo ainda fora do ar custa uma chamada a mais. Uma
  resposta cortada (`answer_truncated`) não é perguntada de novo.
- As regiões que continuam sem conferência ficam em `canonical_metadata.pddl_unchecked_formulas`
  (quantidade e páginas), e `reading_warnings` avisa o leitor: elas chegam aos `avisos` do job,
  ao e-mail de resultado e ao Telegram.

### Um só texto para o que falta em um job entregue, em todos os canais (#1331, #1276)

- `i18n/delivery_messages.py` tem uma frase fixa para DOCX, PDF/UA ou MP3 ausente e para PDF/UA
  entregue sem a auditoria. Os `erros` do job, a página web, o e-mail e o Telegram dizem o
  mesmo. A causa, que citava endereços internos, fica no log.
- `EMAIL_AUDIT_UNAVAILABLE` deixou de existir: a linha de auditoria do e-mail é a mesma frase,
  sem o nome da exceção.
- O Telegram lista todos os formatos ausentes e a falta da auditoria, no idioma do leitor,
  qualquer que seja o do servidor. Antes, não citava a falta do DOCX, do MP3 nem da auditoria.
- `export_docx`, `export_pdf_ua`, `export_accessible_document` e `export_canonical` aceitam
  `on_warning`, que recebe o que o leitor precisa saber sobre o arquivo. O PDF/UA informa
  quantas fórmulas mostra como código LaTeX, e se o gerador as recusou ou se a busca pelas
  recusadas terminou antes do fim. O job inclui isso nos `avisos`.
- Um job retomado não restaura mais os `erros`: ele entrega todos os arquivos de novo, e um
  aviso da entrega interrompida poderia ser falso.

### Um job que para e não pode continuar avisa no idioma do leitor

- Depois de uma reinicialização, um job que não consegue provar o que a Toolbox já executou é
  suspenso. O erro era uma frase em inglês sobre reconciliação; agora diz que o processamento
  foi interrompido e que o arquivo deve ser enviado novamente. Quando um job é suspenso não muda.
- A resposta a um envio vazio também foi traduzida, e um teste falha se uma frase for escrita
  diretamente em `t("...")` sem estar no catálogo.

### Sem espera antes de repetir uma resposta inválida (#370)

- A segunda passagem das imagens e das regiões de fórmula espera
  `VISION_RETRY_PASS_DELAY_SECONDS` (60) só quando uma chamada pode ter falhado porque o modelo
  estava fora do ar. Quando o modelo respondeu a todas, e as respostas eram inválidas ou
  cortadas, ela pergunta de novo na hora. Com o disjuntor aberto, uma chamada recusada ou
  qualquer tabela, a espera continua.

### A conferência de uma região de fórmula tem seu próprio limite de saída

- `ModelConfig.formula_check_max_tokens` (serviço: `FORMULA_CHECK_MAX_TOKENS`, 1000) limita
  cada tentativa de conferir se uma região contém matemática. Ela usava o limite geral
  (4096): em uma execução do `006` na homologação, uma fórmula fez o modelo se repetir até
  esse limite, duas vezes, e segurou o job por 16,7 minutos.
- Uma resposta cortada antes do fim é registrada como `answer_truncated`, não mais como
  `model_failed`, nunca é usada como fórmula e continua marcando a execução como degradada.
  A fórmula segue para `math.recognize`, como antes.
- Uma descrição recuperada mantém o `classification_uncertain` da resposta: a região vai
  para revisão humana em vez de virar um desenho confirmado. Quando o corte veio antes desse
  campo, a conferência não recupera a descrição: a região continua como fórmula.
- Quem constrói `ModelConfig` precisa informar o novo campo. Ele participa da identidade de
  processamento, então resultados e checkpoints de enriquecimento anteriores são refeitos.
  Capabilities, schemas e a Toolbox não mudam.

### O que ficou em aberto aparece nas palavras do leitor

- Os `avisos` do job, o e-mail de resultado e o erro de um job que falhou citavam o que ficou
  em aberto pelo identificador do domínio de planejamento, como em `adjudicate-page (página 1)`.
  Agora dizem "diferenças entre duas leituras da página (página 1)", no idioma do servidor.
- `i18n/obligation_messages.py` tem o nome de cada tipo que pode ficar em aberto. Os
  identificadores continuam em `canonical_metadata.pddl_unsatisfied_obligations`.
- `canonical_metadata.pddl_unsatisfied_summary` mantém o lugar e o significado; só o texto
  muda. Quem procurava um tipo nele deve ler `pddl_unsatisfied_obligations`.

### Rescue-omitted rejeita evidências ilegíveis de replaced_primary (#1231)

- `rescue-omitted` agora distingue uma página legível sem conteúdo omitido de
  linhas ilegíveis em `replaced_primary`. Linhas que não são objetos e objetos
  rejeitados como `ManifestElement` são reportados como evidência ilegível, em
  vez de serem tratados silenciosamente como ausência de conteúdo a restaurar.
- Todas as páginas roteadas são verificadas antes da chamada à Toolbox. Se
  qualquer página tiver uma linha inválida, o método não chama a Toolbox nem
  altera nenhuma página, preservando a atomicidade do resgate.
- Os diagnósticos mantêm o índice de cada linha inválida na sequência original
  da página e incluem seu ID somente quando ele é um texto seguro e limitado.
  A mensagem de falha é localizada em inglês e português brasileiro.
- A visão filtrada existente de `replaced_primary` continua compatível com os
  demais consumidores: ainda remove linhas que não são objetos e ordena os
  objetos por ordem de leitura. Somente o resgate usa as linhas brutas para
  diagnosticar objetos inválidos e seus índices originais.
- Uma falha por evidência ilegível mantém a obrigação crítica insatisfeita e
  permite que o fluxo de execução existente replaneje para `human-review`; o
  encaminhamento não conta como recuperação do conteúdo nem satisfaz a
  obrigação.
- Contratos públicos e schemas não foram alterados.

### O texto que só o OCR leu em uma foto é dado como não confirmado

- O texto que o OCR leu em uma foto, e que a descrição não menciona, era acrescentado como
  "Texto visível na imagem". Em uma execução na homologação, uma foto sem letras recebeu
  "Aaun". A frase agora diz que o reconhecimento automático leu o texto e que ele não foi
  confirmado. O que se acrescenta não muda, para não perder um letreiro real.

### Rescue-omitted restaura vínculos hierárquicos selecionados (#1230)

- Os elementos resgatados agora reconstroem os vínculos com o pai em uma
  segunda passagem, limitada aos doadores selecionados no mesmo lote de
  resgate e página. IDs ambíguos são detectados por página, considerando todos
  os doadores, inclusive os que não foram selecionados para resgate. Os
  elementos resgatados são preservados, mas vínculos dependentes de IDs
  ambíguos não são reconstruídos.
- A evidência original de `parent_ref` é conferida contra as identidades de
  origem primárias das páginas substituídas e do conteúdo primário mantido nas
  páginas que o roteador não substituiu. Se a referência identificar outra
  identidade local à página, o vínculo hierárquico local não é reconstruído.
  Referências conflitantes compartilhadas por várias identidades também são
  recusadas.
- Autorreferências e vínculos que criariam ciclos são rejeitados. Um pai que
  não foi selecionado no lote permanece sem resolução, com `parent_id` e
  `parent_ref` nulos. Reconectar pais resgatados em um lote anterior ou
  separado permanece fora desta alteração (#1229).
- O `parent_ref` do elemento resgatado parte do valor do doador. Quando o pai
  resgatado tem outro `source_ref`, a referência é alinhada e o valor anterior
  fica registrado em `metadata["original_parent_ref"]`.
- O contrato `document.fusion.compare@1` não foi alterado.

### O prompt de tabela diz o que é cabeçalho e o que é dado (#1330)

- `regiao_tabela.md` e o schema `DataCell` dizem quando cada `scope` se aplica, que valores
  numéricos abaixo de uma linha de cabeçalho são dados, e que uma tabela com dados nunca tem
  todas as células marcadas como cabeçalho. No slide 15 do `006`, o modelo marcou todas.
- Quando isso ainda acontece, a Toolbox corrige a leitura (`docstruct-tables` 1.0.1). Com uma
  Toolbox mais antiga, a leitura é entregue como antes.

## 0.3.93 — só a Toolbox marca os produtos implícitos (#1305)

- Durante o plano, `mathml` e `latex-verbalizer` convertem cada fórmula como está. A montagem
  (`document.canonical.prepare@1`) já encontra as variáveis do documento, marca os produtos e
  diz que conversões eles mudam; o Core refaz essas (ADR-0036).
- O MathML e a fala entregues usam o mesmo LaTeX marcado de antes. Uma fórmula com produto
  implícito custa mais uma chamada para cada um. Se essa chamada falhar, a fórmula fica com o
  LaTeX e o documento recebe o aviso que já existia. O documento também é pedido duas vezes,
  como já acontecia com fórmulas no meio do texto.
- As páginas que o cache guarda agora levam as conversões que a montagem refez, então uma
  entrega a partir do cache não as repete.
- Não é preciso atualizar a Toolbox. Um checkpoint com conversões feitas sob outras variáveis
  continua sendo lido.
- Este era o último dos oito cálculos com o Docstruct aceitos como exceção na 0.3.0: não resta
  nenhum no Core, e a guarda recusa um novo.

## 0.3.92 — a Toolbox confere as fórmulas lidas pelo modelo de visão (#1305)

- O `document.visual.context@1` (`check_formula_reading`) separa o número da equação de uma
  fórmula lida pelo modelo de visão e a compara com a camada de texto. O Core fazia as duas
  coisas com o Docstruct. O limite e a escolha da leitura continuam no Core.
- O número sai do LaTeX assim que o modelo responde, também numa imagem ou região lida como
  fórmula. O passo de fórmulas não tem mais alvos só para separar um número: a extração já
  separa os dela (`document.structure.arrange@1`).
- Cada conferência é registrada no journal e tem sua decisão gravada para o seu elemento, e
  segue `TOOLBOX_VERIFY_AUTHORITY`. Uma falha deixa o marcador repetível de sempre.
- Se a Toolbox não responder, uma fórmula com camada de texto fica com ela e registra
  `recognizer_unavailable`, não uma recusa: um job retomado a lê de novo, mesmo que o
  `math.recognize` já tivesse sido recusado. Sem camada de texto, a leitura fica como veio.
  Uma fórmula com mais de 100.000 caracteres, ou recusada pela Toolbox, não é tentada de novo.
- Um erro de autoridade, cancelamento, espera, recuperação ou contrato numa chamada dentro da
  inspeção de região ou do piloto causal agora chega a quem chamou. A inspeção transformava a
  maioria deles em falha do método, e o piloto, em defeito que voltava à entrega 2.4.
- **Uma espera síncrona que termina antes da operação suspende o job para recuperação, em
  todos os métodos.** O executor a contava como falha do método e podia planejar outro.
- Um job em andamento pode manter um número dentro do LaTeX; as exportações ainda o reconhecem.
- **Atualize a Toolbox antes**: uma versão anterior não conhece a operação.

## 0.3.91 — a Toolbox acrescenta os marcadores de objeto (#1305)

- Com `OBJECT_MARKERS_ENABLED` ou o `object_markers` do job, as quatro exportações pedem à
  Toolbox que envolva cada imagem, tabela e fórmula em marcadores. O Core o fazia antes da
  chamada. Os arquivos entregues não mudam, exceto que um objeto omitido pelo formato não
  deixa mais os marcadores para trás.
- A resposta a outra exportação do mesmo documento, como a que não tem marcadores, é
  recusada antes do download. O Core exige `acessilia-sdk>=0.9.1,<0.10`.
- **Atualize a Toolbox antes**: uma versão anterior recusa uma exportação com marcadores. As
  exportações sem eles enviam o mesmo pedido de antes.

## 0.3.90 — a Toolbox corta a repetição de uma descrição aproveitada (#1305)

- Quando todas as tentativas do modelo de visão deixam uma descrição cortada, o Core aproveita
  a parte que chegou. O `document.visual.context@1` agora corta a repetição dela; o Core o
  fazia com o Docstruct. O `document.text.guard_repetition@1` continua depreciado.
- Isto substitui a exceção local mantida como OQ-4 da #1135.
- O texto inteiro vai em uma requisição. Um texto com mais de 6.000 caracteres exige uma
  Toolbox com o acessilia-toolbox#385; uma anterior o recusa, e a descrição não é aproveitada.
- A chamada é registrada no journal para o seu elemento, sua decisão é gravada e ela segue
  `TOOLBOX_VERIFY_AUTHORITY`, como as outras chamadas a essa capacidade.
- Se a Toolbox não responder, essa descrição não é aproveitada: a imagem é registrada como não
  descrita, a falha cita as duas causas e o resultado não vai para o cache.
- Nas etapas de fórmulas, um cancelamento, uma recusa de autoridade, um tempo de espera
  esgotado, uma recuperação pendente ou uma resposta inválida agora chega ao executor com o
  próprio tipo, como já acontecia com as imagens.

## 0.3.89 — a Toolbox divide a caixa de um bloco de versos separado (#1305)

- Quando um bloco de versos ou de registros é separado, cada parte usa a caixa que o
  `document.structure.repair@1` já devolvia para ela. O Core não a calcula mais com o
  Docstruct.
- Quando o tamanho da página é desconhecido, nenhuma caixa é enviada à Toolbox, e cada parte
  mantém a caixa inteira da origem. Antes, o Core a dividia.
- Uma resposta sem a caixa de uma parte cujo bloco foi enviado com caixa é recusada.

## 0.3.88 — os jobs novos gravam o manifesto de planejamento próprio do Core (#908)

- `CORE_PLANNING_MANIFEST_WRITES` e `DocumentConfig.core_planning_manifest` são ligados por
  padrão. Os checkpoints de um job novo guardam `core-planning-manifest:1.0.0`, uma
  identidade que só o Core publica; por isso, a exceção da ADR-0031 não o cobre mais.
- Um job já iniciado mantém o seu contrato até terminar. Os arquivos entregues não mudam.
- Antes de voltar para uma versão anterior à 0.3.68, desligue a opção e deixe os jobs novos
  terminarem: veja `docs/core-planning-manifest.pt-br.md`.

## 0.3.87 — as colunas duvidosas de uma tabela sem cabeçalho marcado são avisadas (#1307, #1312)

- O aviso da 0.3.86 só examinava um cabeçalho marcado pela leitura. Quando a leitura não
  marca nenhum, as exportações usam a primeira linha como cabeçalho, e agora o aviso também.
- Uma célula do cabeçalho que se estende até o corpo tem o mesmo aviso: a linha abaixo dela
  é entregue sob as colunas erradas.
- O Core aceita o Docstruct 0.6.8. Com ele, uma legenda sem espaço depois dos dois-pontos do
  rótulo ("Tabela:Chuva") não ganha outro rótulo no TXT e no MP3.
- Precisa estar em execução antes de a Toolbox passar ao Docstruct 0.6.8. O aviso não
  depende da Toolbox; o texto do TXT e do MP3 depende.

## 0.3.86 — uma tabela lida em colunas duvidosas é avisada (#1307, #1310, #869)

- Uma tabela cujo texto cai sob uma coluna sem cabeçalho, depois da primeira com nome, é
  entregue com o aviso que as tabelas de linhas desiguais já tinham. A frase agora diz que
  as linhas e as colunas não se alinham, o que vale para os dois casos.
- O Core aceita o Docstruct 0.6.7. Com ele, o TXT e o MP3 de um documento em português
  dizem "Tabela:", "Linha 1:" e "Rodapé:" em vez das palavras em inglês, e uma legenda que
  já começa com o próprio rótulo ("Tabela 1. ...") não ganha outro.
- Precisa estar em execução antes de a Toolbox passar ao Docstruct 0.6.7. O aviso não
  depende da Toolbox; o texto do TXT e do MP3 depende.

## 0.3.85 — uma legenda lida como elemento próprio pertence à sua tabela (#1308)

- O Core aceita a composição `canonical-prepare/1.1.0` da Toolbox, além da 1.0.0. Ela põe
  em `table_ast.caption` a legenda que a extração liga a uma tabela; antes ela era um
  parágrafo ao lado da tabela, que nenhum leitor de tela anuncia junto com ela.
- Precisa estar em execução antes de a Toolbox passar a essa composição. Até lá, nada
  muda nos arquivos entregues.

## 0.3.84 — o MP3 é falado pelo Piper (ADR-0045)

- O provedor padrão de `audio.synthesize` é o `piper-tts`, que roda no servidor. Era o
  `edge-tts`, que envia o texto à Microsoft e agora vem desligado na Toolbox.
- `ExportConfig.tts_voice` pode ser vazio: a Toolbox usa então a voz padrão do provedor.
  `TTS_VOICE` é vazia por padrão; era uma voz que só o `edge-tts` tem.
- Uma implantação cujo `.env` define `TOOLBOX_AUDIO_PROVIDER=edge-tts` ou
  `TTS_VOICE=pt-BR-FranciscaNeural` precisa remover as duas linhas.
- Requer uma Toolbox cujo `piper-tts` responda MP3 (acessilia-toolbox#367). Com uma
  anterior, o job informa que o MP3 está indisponível.

## 0.3.83 — a legenda da tabela chega ao DOCX e ao PDF/UA (#1302)

- docstruct 0.6.6: a legenda em `table_ast.caption` vai para os blocos da legenda do
  Pandoc, que é o que os geradores de DOCX e LaTeX imprimem. Ela estava só na legenda
  curta, e esses dois arquivos a perdiam. TXT e HTML não mudam.
- O Core aceita a Toolbox com o Docstruct 0.6.6, além do 0.6.5 e dos anteriores. Ele
  precisa estar em execução antes de a Toolbox passar para o 0.6.6.

## 0.3.82 — saem do Core os usos do Docstruct sem função (AEP-0002, tarefa 12E)

- **Removidos:** `formula_tools.wrap_latex` e os nomes depreciados do módulo, e
  `ToolboxMathEnricher.normalize`, que ninguém chamava; `bare_latex` e
  `ensure_math_delimiters` estão em `docstruct.text.latex`.
- O `ToolboxMathEnricher` deixa de ser um `MathEnricher` do Docstruct.
- O limiar do juiz de página (0,5, sem mudança) e o prompt de cada classe de região são
  do próprio Core.
- Cada uso do Docstruct que ficou tem seu motivo em
  `docs/architecture/docstruct-import-inventory.pt-br.md`.

## 0.3.81 — o Core não monta mais nenhum documento (AEP-0002, tarefa 12B-3)

- Novo: `pipeline.delivery.deliver_text` e `pipeline.assembly.assemble_text` dão o
  documento de texto simples ou Markdown. Quem o monta é a Toolbox
  (`document.canonical.prepare@1`, `representation: text`), que junta as linhas de um
  parágrafo quebrado.
- Novo: `acessilia_core.verbosity.verbosity_for_mode`, decisão do próprio Core (ADR-0028).
- **Incompatível:** `export_accessible_document`, `export_txt`, `export_docx` e
  `export_pdf_ua` recebem só um documento canônico; para texto, chame `deliver_text`
  antes. O `title` delas, que só o texto usava, não tem mais efeito.
- **Removidos:** `pipeline.canonical_builder.build_canonical_document`, o módulo
  `pipeline.table_ast` e os nomes depreciados de `pipeline.validators`; importe-os de
  `docstruct.validation`.
- A segunda resposta de uma montagem é recusada quando o título ou o texto de um bloco
  difere da primeira; no texto simples e nas páginas do cache, só as fórmulas eram comparadas.

## 0.3.80 — um job retomado repete as exportações com a mesma operação (#1288)

- O `id` do documento, sorteado a cada entrega, não vai mais no pedido de exportação:
  a Toolbox recebe um valor fixo, nos quatro formatos. Com o sorteado, um job retomado
  pedia os mesmos arquivos com outras operações, contra a ADR-0020, e a Toolbox podia
  renderizá-los de novo. Os arquivos entregues não mudam.
- As operações e as entradas de cache da Toolbox de exportações feitas por um Core
  anterior não são reaproveitadas.

## 0.3.79 — a recusa da identidade da Toolbox é registrada como é (#1280)

Com `TOOLBOX_VERIFY_AUTHORITY` ligada, uma chamada pode terminar porque a
identidade da Toolbox foi recusada. O registro da tentativa dizia `degraded` e
repetível, mesmo quando a instância podia ter um resultado.

- A recusa antes do envio é registrada como `failed` e não repetível. A que
  chega com a resposta não registra estado: o journal mantém a operação sem
  desfecho.
- O registro de uma chamada que falhou diz qual foi a operação e, na marcação de
  fórmulas no texto, o motivo.
- A falha e as decisões de uma comparação da fusão dizem o mesmo estado.

## 0.3.78 — tabela ou código mal lido não derruba mais o job (#1282, #1283)

- Uma tabela com linhas de larguras diferentes, ou um bloco de código sem recuo, é
  entregue como foi lido. O documento diz em `technical_warnings` quais páginas
  conferir, e o e-mail de resultado também (`pipeline.validators.reading_warnings`).
  Os dois eram bloqueios da auditoria, que derrubavam o job na exportação do TXT.
  Veja a emenda ao ADR-0026.
- docstruct 0.6.5: esses dois achados de `audit_canonical_document` passam de
  `BLOCKER` para `WARNING`, e `validate_canonical_document` não os devolve mais. No
  TXT, o cabeçalho de tabela ganha linhas próprias quando nenhuma linha abaixo tem
  célula em todas as colunas dele; antes, texto dele se perdia.
- O Core aceita da Toolbox o Docstruct 0.6.5 ao lado do 0.6.4, no documento
  canônico, nas exportações, no candidato de fusão e na normalização de texto.
  Implante este Core antes da Toolbox que traz o 0.6.5. Com uma Toolbox anterior,
  esses documentos continuam recusados na exportação.

## 0.3.77 — a Toolbox renderiza o DOCX e o PDF/UA a partir do documento canônico (AEP-0002, tarefa 12A-3)

O Core não monta mais a AST do Pandoc. Ele envia o documento canônico para
`document.export.docx@2` e `document.export.pdf_ua@2`, como já fazia com o TXT e
o HTML, e registra o recibo de cada arquivo. A busca das fórmulas que o LaTeX
recusa também roda na Toolbox, em uma única requisição.

- **Incompatível** a Toolbox precisa servir as duas capacidades na versão 2. O
  `/ready` não as exige: com uma Toolbox anterior, o job é entregue sem DOCX e
  PDF/UA, cada um reportado como erro de exportação opcional.
- **Incompatível** o padrão de `TOOLBOX_PDF_UA_TIMEOUT_SECONDS` passa de 300 para
  660, porque uma requisição agora cobre todas as renderizações do PDF. Uma
  instalação com 300 no `.env` precisa trocá-lo, e qualquer proxy no caminho
  precisa esperar o mesmo tempo.
- **Incompatível** `TOOLBOX_PDF_UA_MATH_BISECT_BUDGET` conta no máximo 8; um valor
  maior é tratado como 8, e cada exportação PDF/UA avisa no log
  (`LOG_PDF_UA_MATH_BUDGET_CAPPED`).
- **Incompatível** `acessilia_core.export.pandoc_exporter` perde
  `toolbox_export_docx`, `toolbox_export_pdf_ua` e a busca das fórmulas
  recusadas. `export_canonical` renderiza os quatro formatos.
- **Incompatível** `LOG_DOCX_TOOLBOX_EXPORTED` e `LOG_PDF_UA_TOOLBOX_EXPORTED`
  foram removidas. As três mensagens `LOG_PDF_UA_MATH_*` continuam.
- **Incompatível** o terceiro parâmetro de `export_docx` se chama `title`, como em
  `export_pdf_ua`, e não `filename`.
- O Core recusa um arquivo renderizado por outra composição ou outro Docstruct:
  `SUPPORTED_RENDER_VERSIONS` lista as versões aceitas.
- Um job cancelado também interrompe a exportação DOCX ou PDF/UA antes de o
  arquivo ser publicado.

## 0.3.76 — a Toolbox monta o documento canônico (AEP-0002, tarefa 12B)

O core não transforma mais os elementos aceitos em páginas, blocos e seções.
`pipeline.assembly` os pede a `document.canonical.prepare@1`, em no máximo duas
chamadas, e só aceita a resposta quando todo elemento enviado está presente ou
explicado, as versões são conhecidas e nenhum outro metadado volta. Não há
fallback local (ADR-0003). O documento entregue é o mesmo, exceto no que está
dito abaixo.

- **Quebra** `PddlAccessibilityOrchestrator.execute` devolve um `ExecutedRun` (o
  manifesto final e o que a execução diz de si) e não recebe `structured_output`.
  `pipeline.delivery.deliver_run` o transforma no documento e no payload que o
  cache guarda; `deliver_cached` atende um payload do cache, e as entradas
  gravadas por versões anteriores continuam válidas.
- **Quebra** `build_pddl_structured_payload` passa a ser `build_run_payload`, sem
  as páginas e o texto. As funções que montavam páginas e blocos, e
  `invalidate_affected_conversions`, foram removidas: a Toolbox responde quais
  conversões registradas mudam com as variáveis finais do documento.
- Um job reiniciado depois do plano agora entrega o documento. Antes, ele
  suspendia sempre que faltasse a uma fórmula o MathML ou a fala. A montagem e as
  conversões feitas para ela são operações do journal do job.
- O documento não traz mais metadados que ninguém listou, um `source_ref` que não
  seja uma referência dentro da extração, nem propriedades de tabela fora do
  contrato. Eles ficam no manifesto, e o log cita os nomes, nunca os valores. O
  motivo de falha de uma imagem que não é um código sai como `unknown_failure`.
- O texto de uma célula de tabela que veio como número é entregue como texto.

## 0.3.75 — uma fórmula que ninguém leu é entregue como texto, não como fórmula (#1068)

A camada de texto de um PDF guarda os caracteres de uma fórmula e perde a
estrutura: ½at² chega como `1 2 a t 2`. Até aqui, sem leitura aceita, esse texto
era convertido como se fosse LaTeX e gerava MathML válido e fala com outro
sentido.

- Uma fórmula só é convertida quando o LaTeX tem origem conhecida: uma leitura
  aceita (`math.recognize` ou o modelo de visão), LaTeX do extrator (pela
  marcação, ou porque o extrator reconheceu a fórmula, como faz o MinerU), ou
  uma fonte sem camada de texto (DOCX, HTML). O perfil causal só aceita uma
  leitura registrada ou a marcação, e por isso lê de novo o `x = 2` do MinerU.
- Qualquer outra é entregue como parágrafo com o texto original, depois de um
  aviso, no idioma do documento, de que ela não foi reconhecida e pode ter
  perdido frações, expoentes e índices. Isso vale para leitura rejeitada,
  provedor que falhou, região sem recorte e reconhecimento que não rodou.
- O seu `verbalize-formula` vai para `human-review`, o job entrega mesmo assim e
  `technical_warnings` conta essas fórmulas. O resultado não vai para o cache.
  No perfil causal, a fórmula que a etapa dele lê depois é entregue como fórmula.
- A conversão desse texto num checkpoint antigo não é entregue. O cache de
  processamento do serviço muda de versão, e resultados antigos não são
  reaproveitados.
- Uma leitura errada que concorda com a camada de texto continua sendo aceita.

## 0.3.74 — o job não grava mais o Markdown de benchmark (AEP-0002, tarefa 12A-4)

Cada conversão gravava um arquivo interno `*.drbench.md`, que nenhum usuário
recebia e nenhum outro componente lia. A etapa saiu do plano do worker; os
arquivos entregues, a ordem deles e o ZIP não mudam, e o progresso passa de 0,85
(TXT) para 0,90 (HTML).

- **Incompatível** `acessilia_core.export.catalog` perde `DRBENCH_MD`, e
  `CATALOG`, a entrada `drbench_md`.
  `acessilia_core.export.exporters.drbench_md_exporter` e
  `STAGE_EXPORTING_DRBENCH_MD` foram removidos.
- Os arquivos dos jobs anteriores saem pela limpeza normal, e um job iniciado na
  versão anterior termina quando é retomado.
- `docstruct.export.markdown.document_to_markdown` continua no Docstruct, onde
  `scripts/bench` e `scripts/drbench` o usam.

## 0.3.73 — a primeira extração só aceita docling e mineru (#1262)

- **Quebra** `config.EXTRACTION_PROVIDERS` lista os provedores com que uma
  execução pode extrair antes do primeiro plano: `docling` e `mineru`. A lista
  fechada de `planning.preparation` recusa `document.structure.extract` com
  qualquer outro provedor, ou sem nenhum.
- **Quebra** o Core recusa outro provedor com `ValueError`, antes de enviar o
  arquivo ou pedir uma extração. Ele confere o primário e, quando a execução usa
  dois provedores, o secundário, em `ToolboxManifestExtractor.extract` e em
  `pipeline.fusion.extract_fused`. Quem monta o próprio `CoreConfig` segue a mesma
  regra do serviço.
- O MinerU continua aceito, embora reconheça fórmulas dentro da própria execução:
  a Toolbox descarta o LaTeX das fórmulas em bloco, e o que está no meio de uma
  frase fica. `docs/architecture/bootstrap-facts-f1a.md` registra essa exceção.
- **Quebra** o serviço não inicia com outro provedor em `TOOLBOX_PROVIDER` ou
  `FUSION_SECONDARY_PROVIDER`, seja qual for o `FUSION_MODE`. Uma instalação que
  usa `nougat`, `teleocr` ou `mineru-hyb` precisa trocá-lo. Um valor vazio
  continua significando o padrão.
- A opção `FUSION_HYBRID_PROVIDER` do serviço, que não escolhia nada, foi
  removida; uma variável que ficou no `.env` é ignorada. Ela fazia parte da chave
  do cache de processamento: os resultados guardados antes da atualização, que
  valem por uma hora, não são reaproveitados. Os checkpoints de jobs em andamento
  continuam válidos.

## 0.3.72 — a extração com dois provedores pertence ao core (#639, #804)

`extract_dual_payloads`, `DualExtraction` e `DualFusionUnavailable` passam de
`acessilia_sdk.operations.fusion` para `acessilia_core.pipeline.dual_extraction`:
pedir a dois provedores e decidir o que fazer quando um falha é coordenação. As
chamadas em paralelo, o envio de um artefato ausente, o cancelamento e a
classificação de falhas não mudam. `DualExtraction.steps`, que o core nunca leu,
deixa de existir. O core não importa nada das operações do SDK, que foram
removidas.

## 0.3.71 — TXT e HTML são renderizados pela Toolbox (AEP-0002, tarefa 12A-2)

O `export_accessible_document` não renderiza mais TXT e HTML em processo: depois
do próprio gate de auditoria, schema e perfil, chama
`document.export.canonical@1` pelo `ToolboxCanonicalExportClient`. Não há
fallback local (ADR-0003). Os arquivos entregues são os mesmos, byte a byte.

- **Incompatível** `acessilia_core.export.renderers` (`render_txt`,
  `render_html`) foi removido. O `export_txt` exige `toolbox`, e o
  `export_accessible_document` o exige em `txt` e `html`, como já fazia nos
  outros formatos.
- **Incompatível** `txt` e `html` aceitam só o perfil de mesmo nome.
- O Core envia o documento normalizado sem filtro e sem o `metadata` do topo,
  que guarda uma cópia de cada página e os dados de workflow da execução.
- Só são aceitas as versões em `SUPPORTED_EXPORT_VERSIONS`: provider 1.0.0,
  composição `canonical-export/1.1.0`, Docstruct 0.6.4. Qualquer outra, ou uma
  versão ausente, é recusada.
- Uma exportação recusada, com falha ou cancelada não deixa arquivo e mantém o
  que já existia. O `check_cancelled` é respeitado antes da chamada e antes de o
  arquivo ir para o lugar, e o `on_receipt` recebe o id de artefato do recibo.
- As entradas TXT e HTML do catálogo são vínculos remotos.
- A requisição do TXT vai sem as imagens embutidas (`metadata.src`), que o TXT
  não mostra. Os arquivos são os mesmos; o documento enviado, e o digest dele,
  agora dependem do formato.
- Um documento cuja requisição de HTML passa do limite da Toolbox (96 MiB) é
  entregue sem o HTML, com um aviso traduzido na página do job, no e-mail de
  resultado e no Telegram (`LOG_HTML_TOO_MANY_IMAGES`). Qualquer outra falha do HTML, e toda falha do TXT, continua a falhar o job.
- As chamadas da entrega (as exportações, a auditoria do PDF/UA e o áudio) têm
  no journal do job uma identidade derivada do que é pedido
  (`export.delivery_operations`). Um job retomado que repete uma delas informa a
  operação que já tinha, só na autoridade registrada, e um cancelamento a
  alcança. Depois da primeira tentativa, a chamada não passa mais a outro
  endpoint. Fora do escopo aberto pelo serviço, nada muda.
- O Core exige `acessilia-sdk>=0.9.0,<0.10`.

## 0.3.70 — o documento entregue não descreve mais a máquina que o gerou (#804)

- **Quebra** `source.path`, o caminho absoluto da cópia de trabalho do serviço,
  sai do documento canônico. `source.name` e `source.type` não mudam, e
  `source_path` continua aceito para informar o tipo.
- **Quebra** os metadados de um bloco não levam mais `region_crop` (caminho
  absoluto), `region_crop_ref` (caminho relativo ao diretório de dados) nem
  `vision_failure_detail` (o erro do provedor como foi lançado, que pode citar um
  host). O manifesto mantém os três, e o documento mantém
  `vision_failure_reason`.
- **Quebra** `pddl_media_inspection.error`, nos metadados do documento, leva só o
  tipo da exceção. A mensagem fica no manifesto e no log.
- **Quebra** as outras mensagens de erro também não chegam aos metadados nem aos
  avisos técnicos do documento. `pddl_toolbox_availability.catalog_error` leva só
  o tipo, e a mensagem fica no checkpoint do plano e no log, que agora a
  registra. `pddl_unsatisfied_obligations` não tem mais `last_message`, que fica
  no manifesto. `pddl_causal_formulas.reason`, também citado pelo aviso de recuo,
  é o tipo da exceção ou como o ciclo terminou, e o `message` do estágio sai; os
  dois ficam no log. Um bloco não leva mais `formula_reading_refused`.

## 0.3.69 — a estrutura inicial é organizada pela Toolbox (#804)

O Core não roteia mais páginas, não conserta identidades, não ordena os
elementos nem estrutura os slides. Uma chamada `document.structure.arrange@1`,
entre a extração e as obrigações, devolve o documento final com a ordem de
leitura e as lacunas de título, e o Core a confere antes de montar o manifesto.

- `manifest/slides.py`, `manifest/toolbox_bootstrap_facts.py`,
  `pipeline.fusion.apply_page_routes` e a ordenação e o conserto de identidades
  do builder foram removidos. O `build_processing_manifest` recebe uma extração
  já organizada.
- `planning.preparation` guarda a lista fechada do que uma execução pode chamar
  antes do primeiro plano; um teste a confere em execuções completas.
- Não há fallback local. Uma chamada que falha ou responde algo inválido encerra
  o job com um erro que cita `document.structure.arrange`. Uma Toolbox que não
  atende à capacidade não consegue processar documentos.
- A chamada é registrada no journal. Uma recuperação automática que não encontra
  o registro dela suspende antes do manifesto; antes, ela refazia o manifesto
  localmente.
- `TOOLBOX_STRUCTURE_ARRANGE_PROVIDER` escolhe o provider (`docstruct-arrange`).
  O padrão não muda as identidades da execução: checkpoints e resultados em
  cache existentes continuam válidos.
- Identidades inteiras são recusadas; antes, viravam texto.
- Uma apresentação cujo nome de arquivo é só a extensão (`.pdf`) e cujo primeiro
  slide não tem título recebe esse nome como título, em vez de um título vazio.

## 0.3.68 — toda fusão entre dois provedores é feita pela Toolbox (#804)

Com `FUSION_MODE=dual`, o Core não funde mais as duas extrações em processo:
`document.fusion.candidate@1` é o único produtor, na preparação e no passo
`dual-provider-fusion`. O `FUSION_MODE=single`, que é o padrão, não muda.

- Não há reserva local. Uma Toolbox sem a capacidade, uma falha, um
  cancelamento ou uma resposta fora do contrato é um erro tipado. A degradação
  que já existia quando falta uma das duas extrações não muda.
- `FUSION_CANDIDATE_TOOLBOX_ENABLED` está descontinuada e não tem efeito;
  defini-la como `false` registra um aviso na inicialização.
- Um job em modo duplo que uma versão anterior fundiu localmente não reaproveita
  essa fusão: retomado, refaz a extração; reiniciado automaticamente, é
  suspenso, porque a recuperação não admite chamada nova. Os jobs em modo
  simples, e os duplos que a Toolbox havia fundido, mantêm todos os checkpoints.
- Quando um candidato verificado, o seu registro de reutilização ou a sua adoção
  não pode ser gravado, o core lança `FusionEvidenceNotStored` antes de mudar o
  manifesto (#1254). O job é suspenso com o journal, os checkpoints e a entrada
  preservados, em vez de fundir localmente, extrair de novo ou adotar um
  candidato sem registro.
- Os limites do contrato passam a valer para todo documento em modo duplo:
  8 MiB por pedido, 20.000 elementos e 2.000 páginas por provedor.
- A fusão pode usar todo o tempo que sobra até
  `TOOLBOX_EXTRACTION_TIMEOUT_SECONDS`, menos uma pequena margem para gravá-la;
  assim, um secundário que responde no fim do próprio prazo ainda é fundido.
- `pipeline.fusion.fuse_extraction_payloads`, `fusion_policy_dict` e o
  `fusion_policy` do extrator foram removidos: o contrato só executa a sua
  estratégia padrão. Os tipos da troca do candidato passaram para
  `manifest.toolbox_fusion_candidate_exchange`.

## 0.3.67 — a exportação MP3 é falada pela Toolbox (#643)

`audio_exporter.export_mp3` não sintetiza mais a fala em processo com o
`edge-tts`: chama `audio.synthesize@1` pelo `ToolboxAudioClient` e baixa o
artefato MP3 verificado do endpoint que atendeu a chamada. A entrada MP3 do
catálogo é um vínculo remoto, `TOOLBOX_AUDIO_PROVIDER` e
`TOOLBOX_AUDIO_TIMEOUT_SECONDS` configuram o provider e o timeout da
exportação, e o `edge-tts` saiu das dependências do core. Uma falha da Toolbox
propaga como erro de exportação opcional, sem fallback local (ADR-0003,
ADR-0006).

## 0.3.66 — blocos de código mantêm o espaço em branco significativo (#998)

O construtor do payload é o único lugar onde código é normalizado desde a
#993, com o `normalize_code_text` da Docstruct. Essa normalização reescrevia
mais do que artefatos de OCR: sequências de espaço dentro de uma linha
colapsavam (`print("a  b")` virava `print("a b")`, comentários perdiam o
alinhamento), toda sequência de TAB virava um espaço (Python, YAML e Makefiles
perdiam a indentação), linhas em branco colapsavam, um bloco só com espaço
virava vazio, e a heurística de reflow disparava numa única linha longa de
código estruturado e descartava a indentação.

- O `normalize_code_text` agora é conservador. As quebras de linha são sempre
  canonicalizadas; nada mais muda a menos que o texto esteja achatado sem
  dúvida: uma linha (ou uma parede com média acima de 120 caracteres), uma
  declaração de Java, e chaves mais um ponto e vírgula fora de literais e comentários.
- O reflow expande TABs separadores apenas no contexto de código e mantém
  literais de string, comentários de linha e de bloco ao pé da letra; uma marca
  dentro deles não quebra mais a linha.
- Código em callouts note/warning mantém tipo, título, ID e metadados de
  origem. `metadata.content_type=code` protege o corpo da sanitização de prosa
  e da interpretação de matemática inline na canonicalização e exportação;
  HTML e Pandoc usam código pré-formatado dentro do callout.
- Um bloco que já tem estrutura de linhas é entregue como veio: indentação,
  TABs, alinhamento, linhas em branco e um bloco só com espaço sobrevivem. O
  bloco em si já era mantido pela #993.
- Um elemento `code` cuja região tem área positiva mas nenhum texto
  recuperado agora também levanta a observação `code-content-missing`
  (severidade warning, com a página e a bbox como evidência). Ela registra que
  o conteúdo pode ter sido perdido em vez de estar vazio de propósito, para uma
  recuperação por OCR ou modelo de visão agir sob a política de qualidade; ela
  nunca faz o job falhar.
- `tests/test_code_block_delivery.py` fixa o texto literal esperado no payload,
  na canonicalização e nos exportadores puros HTML, Markdown, TXT e Pandoc.
- docstruct 0.6.4.

## 0.3.65 — o roteamento do estágio causal mantém o manifesto válido para o perfil 2.4 (revisão da #1065)

Rodar o perfil causal com o Fast Downward (#934 PR 4a) mostrou que
`route_causal_report` registrava tentativas com o método `causal@1` nas
obrigações `verbalize-formula` já existentes das fórmulas. Esse método não era
admissível nelas, então `validate_delivered_manifest` recusava o manifesto
entregue.

- Os métodos admissíveis e as tentativas de uma obrigação são agora sempre os
  do template de fórmula do 2.4 (`mathml`, `latex-verbalizer`, `human-review`).
  Só uma escalada registra tentativa (`human-review`). O perfil 2.4 transforma
  todo método admissível num método que pode planejar, então `causal@1` ali
  seria planejado sem handler.
- Como o perfil causal entregou cada fórmula (perfil, status, desfecho do
  ciclo, uma mensagem) fica registrado no elemento, em
  `formula_causal_delivery` (`manifest.derived.FORMULA_CAUSAL_DELIVERY`). É
  interno: nunca é exportado e é limpo quando o conteúdo muda.
- O grafo de obrigações é reconciliado depois dos resultados, em qualquer
  ordem. Toda obrigação satisfeita com uma predecessora não satisfeita é
  reaberta (`pending`), até não sobrar nenhuma. Uma fórmula entregue que
  espera é listada como `blocked`; outra obrigação reaberta assim é listada
  em `reopened`.
- Uma obrigação criada pelo estágio tem os métodos do template do 2.4.

## 0.3.64 — as sondagens de limpeza do wrapper do Fast Downward levam o que o Docker leva (#1061)

`scripts/planning/fast_downward_docker.sh` limita cada comando Docker da
limpeza com um vigia, `(sleep N; kill …) &`. O vigia herdava os pipes de quem o
chamava, então em `ids=$(docker_limited 2 docker container ls …)` o `sleep`
órfão mantinha a substituição de comando aberta. Cada sondagem custava então o
limite inteiro de 2 segundos, mesmo quando o Docker respondia na hora, e um
orçamento de limpeza permitia um terço das sondagens previstas. Um contêiner
que aparecesse tarde podia sobreviver ao orçamento. O vigia agora roda com as
saídas padrão em `/dev/null` e encerra o próprio `sleep` quando é cancelado
(um `TERM` com trap interrompe o `wait` embutido), então sondagens frequentes
não deixam `sleep` para trás.

Os testes do wrapper iniciam o dublê do Docker com `python -I -S`: ele só usa a
biblioteca padrão, e os hooks do site (instalações editáveis, o hook de
cobertura de subprocessos) faziam uma chamada passar do limite de 2 segundos
sob cobertura e carga paralela. Um teste focado roda `wait_limited` e
`docker_limited` do wrapper em bash: `$(docker_limited N cmd)` retorna quando
o comando termina, não no limite, e nenhum `sleep` do vigia sobrevive. Ele
falha com as duas versões anteriores. O teste de criação tardia também
verifica que o orçamento não se esgota, sem contar sondagens.

## 0.3.63 — o estágio causal de fórmulas no runtime, opt-in (#934 PR 3c-3c-2, #1012)

Um job roda o estágio causal de fórmulas quando o serviço opta por ele:
`PDDL_PLANNING_PROFILE=causal@1`. O padrão, `obligations@2.4`, não muda.

- **Opt-in.** `PddlAccessibilityOrchestrator(planning_profile=...)` recusa,
  na construção, um perfil desconhecido ou `causal@1` sem Fast Downward, então
  o serviço não sobe.
- **Estágio.** `pipeline.causal_runtime` roda o estágio depois da execução
  2.4 e antes de verificar as obrigações não satisfeitas. Ele roda fora do
  event loop sobre uma cópia do manifesto, com estas entradas: o snapshot do
  catálogo, a origem e o diretório de dados do run; o modelo de visão e o
  disjuntor do run; o repositório de checkpoint do job; e a busca ótima do
  próprio motor causal. Só um estágio que termina é adotado.
- **Recuo.** Um estágio que não pode rodar ou falha deixa o manifesto 2.4
  como estava. Isso cobre: sem catálogo (com o gate `off` nada é
  consultado), outra fonte, um defeito de handler, um checkpoint não
  confiável, um erro de I/O, e um ciclo que termina sem completar; um
  estágio parcial não é adotado. Qualquer outra exceção é um defeito e se
  propaga. Um dry run não roda o estágio. Um checkpoint íntegro de um manifesto
  mais antigo o reinicia; um que falha nas verificações de integridade é
  mantido e recua (a nova política `corrupted` de `decide_resume`, que segue
  a `incompatible` salvo indicação). A integridade é verificada antes do
  perfil e do documento que um checkpoint declara. Um checkpoint não confiável passa a ser um
  `CausalCheckpointStoreError`, com o erro do serviço como causa. O payload registra o recuo em
  `canonical_metadata.pddl_causal_formulas`, acrescenta um aviso técnico
  (`MSG_CAUSAL_FORMULAS_FELL_BACK`) e não vai para o cache. Um conflito de
  checkpoint (outra execução do job) falha o job.
- **Rollback.** Um run 2.4 remove a fase `causal` que um run causal deixou;
  uma não confiável é mantida para um operador.
- **Identidade.** `planning_profile` entra nas opções do checkpoint só quando
  não é o padrão. O cache de processamento acrescenta o perfil e
  `causal_formulas.pilot_domain_sha256()`.
- **Fronteira de entrega.** `formula_unvalidated`
  (`manifest.derived.FORMULA_UNVALIDATED`) é metadado interno e fica fora dos
  blocos entregues.

## 0.3.62 — o estágio causal de fórmulas (#934 PR 3c-3c-1, #1012, #1053)

`pipeline.causal_stage.run_causal_formula_stage` roda o piloto causal sobre o
manifesto que a execução 2.4 deixou e grava o resultado de volta nas
obrigações das fórmulas. Nada o chama ainda; a ligação ao orquestrador é a
#934 PR 3c-3c-2.

- **Catálogo.** `planning.causal_catalogue` avalia as chamadas do próprio
  piloto (`toolbox_gate.causal_pilot_requirements`) sobre o snapshot do
  catálogo do run, com os providers que o run chama. `vision.formula@1` só é
  oferecida com um leitor de visão. Sem snapshot, o estágio levanta
  `CausalCatalogueUnavailable` (fail-closed).
- **Fonte.** `FormulaSource.bound` confere o arquivo de origem com
  `manifest.source.sha256` antes de qualquer chamada (`FormulaSourceMismatch`).
- **Evidência estrita.** `run_causal_loop(strict_evidence=True)` registra o
  modo no manifesto (`extractor.configuration["causal_evidence"]`). Conversões
  sem proveniência ou revisão, leituras legadas e a flag `latex_markup` deixam
  de ser evidência e são derivadas de novo. O modo faz parte da identidade do
  job, então o schema do checkpoint passa a `causal-checkpoint:1.2.0`. Um
  checkpoint 1.1.0 é validado como 1.1.0 (o schema da identidade, sem campos
  posteriores, o digest da identidade que o escritor registrou), depois
  atualizado com os campos novos nos padrões `False`, e retoma ou migra; um
  inconsistente segue a política `incompatible`. O modo estrito também exige um
  contexto de variáveis bem formado.
  `conversion_is_current(strict=...)` e `formula_has_latex(flag=...)` expõem o
  modo.
- **Rota de revisão.** A revisão 3 do fragmento core acrescenta
  `route-formula-to-review` sob o fato de política `review-allowed`, a um custo
  acima de qualquer outra rota. Com `review_allowed=True`, uma fórmula sem
  rota termina `needs-review`, e as outras continuam sendo entregues. O padrão
  continua desligado, como antes. O custo é uma preferência, não uma prova:
  só uma busca ótima garante que a rota seja o último recurso.
- **Roteamento.** O perfil causal é autoritativo para as fórmulas de um job
  que opta por ele. O roteamento é idempotente: uma tentativa igual à última
  não é acrescentada de novo.
  - A obrigação `verbalize-formula` de uma fórmula `needs-review` é escalada
    para revisão humana: fica aberta, com uma tentativa `human-review`, e um
    adiamento é limpo.
  - A obrigação de uma fórmula entregue é satisfeita por uma tentativa
    `causal@1`.
  - Uma entrega degradada fica aberta, como aviso.
  - Uma fórmula que ficou `ready` ou `pending` reabre a obrigação, mesmo uma
    que o run 2.4 tinha satisfeito.
- **Resultados não validados.** Uma conversão que o modo estrito não aceita e
  que o ciclo não derivou de novo vai para `formula_unvalidated` (fica como
  histórico). O gate de legibilidade só conta MathML quando ele é
  estruturalmente MathML, nos dois perfis.
- **Erros.** Um ciclo que termina em `error` levanta `CausalStageFailed`, e
  nada é gravado de volta. Um arquivo de origem ausente ou ilegível é um
  `FormulaSourceMismatch`, com a causa.
- **Identidade do artefato.** Um recorte só é evidência sob o escopo da fonte
  e da fórmula (`formula_evidence.crop_scope`). O modelo de ameaça do
  diretório de dados está documentado.

## 0.3.61 — o manifesto de trabalho da execução carrega a política do job (#1054)

`ExecutorAgent.execute` valida o plano contra o manifesto que recebe e executa
as etapas em uma cópia profunda própria, gravando nela a
`inline_math_detection_policy` do job pela nova opção `inline_math_policy`. O
vínculo validado pelo `manifest_sha256` do plano nunca é alterado, então um
checkpoint de plano legado sem o campo pode carregar a política efetiva sem
mudar o hash nem descartar o progresso salvo. Uma execução retomada aplica a
mesma política ao manifesto restaurado, e o registro da política vive em
`manifest/inline_math_policy.py` para o executor não importar a etapa de
enriquecimento. As verificações de vínculo do plano passaram para
`execution/binding.py`. O gate de chamadas opcionais e os handlers de
prosa/tabela já leem o `DocumentConfig` do job diretamente. Nenhum contrato de
tool, SDK ou domínio muda.

## 0.3.60 — parar o contêiner do Fast Downward quando uma chamada de planejamento expira (#1027)

`run_fast_downward` agora envia `SIGTERM` ao grupo de processos do planejador e
dá ao adaptador até `CLEANUP_TIMEOUT_SECONDS` (15 s) antes de escalar para
`SIGKILL`; a saída do líder ou o fechamento dos pipes não é tratada como prova
de que o grupo terminou. O wrapper Docker cria o contêiner com nome, rótulo de
propriedade por execução e arquivo de ID, o inicia separadamente e, no timeout,
tem seu próprio orçamento de limpeza de 10 s para parar, remover e confirmar a
ausência desse contêiner. Todo o trabalho de limpeza compartilha esse prazo, e
cada requisição ao Docker é limitada pelo menor valor entre seu limite próprio e
o orçamento restante, então um daemon lento não consome toda a janela. A
limpeza só toca um contêiner cujo rótulo de propriedade corresponde a esta
execução; uma colisão de nome é recusada. Um status ambíguo não zero de
`docker start -a` com contêiner sobrevivente é reportado como falha de
infraestrutura (125), enquanto um encerramento legítimo do planejador sem
recurso sobrevivente mantém o código. Uma criação pendente que não pode ser
confirmada é reportada como resultado de limpeza incerto. Falhas de limpeza são
reportadas no stderr e chegam a `FastDownwardRun.detail`; um planejamento normal
não faz chamadas Docker extras. A limpeza resolve o nome para o ID completo e fixa esse ID antes de qualquer operação destrutiva, então um contêiner que reutilize o nome nunca é tocado. O job `planning-backends` do CI verifica que o daemon real não
deixa contêiner após um timeout forçado. O executável direto mantém o
encerramento do grupo de processos do #1023.

## 0.3.59 — o checkpoint causal nos checkpoints do job (#1040, #934)

`execution.causal_checkpoint_store.JobCausalCheckpointStore` guarda o checkpoint
do ciclo causal nos checkpoints do job (`JobCheckpoints`), numa nova fase
`causal` (`ports.PHASE_CAUSAL`). Essa fase é guardada pelo serviço
(`ports.STORED_PHASES`, que os checkpoints em arquivo do serviço passam a
aceitar), mas não é uma das fases ordenadas do run 2.4 (`CHECKPOINT_PHASES`).
Nem o run 2.4 nem a recuperação dele a leem: `job_checkpoint.resumable` verifica
por padrão as fases do 2.4, então uma fase causal não confiável nunca bloqueia
uma retomada 2.4.

- As escritas substituem a fase de forma atômica, com a substituição do
  serviço. Isso não é durabilidade numa queda de energia: o diretório não
  recebe `fsync`.
- Um checkpoint que não é confiável, ou uma fase que o adaptador não escreveu,
  levanta erro; um save que falha também. Nenhum desses casos é lido como "sem
  checkpoint", nem como uma decisão `incompatible`: o ciclo propaga o erro com
  qualquer política.
- Um envelope traz uma geração e uma revisão sorteada a cada escrita. Um save
  ou remove sobre um envelope que o repositório não viu por último levanta
  `CausalCheckpointConflict`, mesmo quando o checkpoint foi removido e escrito
  de novo (ABA), e um repositório só faz qualquer um dos dois depois de ter
  carregado. A verificação é otimista: detecta a escrita de outra execução
  entre duas operações, mas dois escritores dentro da janela de leitura e
  escrita não são detectados. A execução exclusiva de um job, durante o run e
  o rollback, é um gate de ativação da #1012.
- `remove`, agora parte do port `CausalCheckpointStore`, é o rollback para o
  perfil 2.4: sob a mesma verificação, e um erro quando a fase permanece.
  `remove(force=True)`, só no adaptador, é a saída administrativa de um
  operador autorizado para um checkpoint não confiável, nunca um fallback
  automático.
- Com `measure`, o repositório conta saves e estima os bytes gravados e lidos
  (os envelopes serializados, não o I/O físico). O custo
  de escrita medido (cerca de 5 saves por fórmula, cada um lendo e gravando o
  manifesto) é a #1055.

A idempotência remota (as chamadas do piloto não guardam estado remoto) e a
confiança (sem MAC dentro do diretório de dados do job) são decisões
documentadas. Nada é ligado ao runtime.

## 0.3.58 — decisões de enriquecimento vêm do manifesto e de respostas validadas (#873, #896)

- O orquestrador registra no manifesto a `inline_math_detection_policy`
  efetiva em toda cópia de trabalho que compõe — execução nova, checkpoint de
  enriquecimento, plano ou execução, e semente de migração —, e o seletor a lê
  em vez da config ambiente. Com `off` o passo não tem alvo: ele não pode
  marcar um trecho, e as conversões de fórmula são invalidadas apenas pela
  projeção do payload contra o contexto entregue (ADR-0036). Com `fonts` ele
  mantém a prosa tipográfica e a prosa ou as tabelas cujas marcas ficaram
  obsoletas. Um manifesto de antes desse campo mantém a seleção anterior de
  `fonts`; um valor gravado inválido avisa e volta para `fonts`, e uma política
  divergente do job a substitui. Os caminhos de execução que recebem a config
  de documento do job a usam diretamente (o gate de chamadas opcionais, os
  handlers de prosa/tabela e o status), então um valor gravado divergente não
  pode habilitar ou desabilitar o trabalho deles. Uma obrigação legada é
  preservada, mas não estendida, e uma tentativa sob `off` pode limpar sua flag
  obsoleta sem mudar o conteúdo. O handler nunca descarta uma conversão ao
  marcar.
- A classificação de fórmulas não registra mais o motivo inalcançável
  `empty_description`: o contrato de saída rejeita uma descrição vazia antes
  do fold, e o valor legado continua tolerado pelo contrato de cache.

## 0.3.57 — validade da evidência do piloto causal (#1048, #934)

O piloto causal de fórmulas só lê um recorte, uma recusa ou uma conversão
como fato enquanto ele ainda se refere à fórmula
(`pipeline.enrichment.formula_evidence`, sem I/O):

- o `pdf.render@2` registra `region_crop_ref`: o caminho do recorte relativo ao
  diretório de dados do run, o SHA-256, e o digest da fonte, a revisão de
  conteúdo e a região de onde ele foi recortado. Um recorte de outra fonte,
  outro conteúdo ou outra região, ou com caminho fora do diretório de dados,
  não é recorte; o caminho legado `region_crop` sozinho não é evidência, e a
  região é recortada de novo. Os leitores resolvem o caminho dentro do seu
  diretório de dados (inclusive um link simbólico para fora dele) e conferem
  o digest dos bytes; um recorte que falha é esquecido e recusado;
- `formula_reading_refused` registra, por leitor, a revisão de conteúdo e o
  recorte (ou, para o renderizador, a região) que ele recusou; uma recusa de
  conteúdo antigo ou de outro recorte é ignorada;
- `record_conversion` registra a revisão de conteúdo que a conversão leu, e
  `conversion_is_current` lê um resultado de conteúdo substituído como
  desatualizado mesmo quando a invalidação #840 não rodou (#1012). Registros
  anteriores são lidos como antes.

As ações de recorte (`pdf.render@2`, `math.recognize@1`, `vision.formula@1`)
só são registradas com um `FormulaSource`. Nada é ligado ao runtime.

Todo campo de identidade é obrigatório (um campo ausente ou nulo não é
evidência). Uma referência de recorte registra o id do artefato, e o caminho
precisa ser o artefato endereçado por conteúdo do seu digest
(`artifacts/regions/<escopo>/<sha256>.png`, sem NUL, `.` ou `..`); um caminho de
recorte que os leitores não conseguem resolver (um byte NUL, um ciclo de
links) é um recorte que não pode ser lido, recusado, e não um erro do handler.
As recusas também registram a fonte, então uma região que o renderizador
recusou numa fonte pode ser renderizada em outra. Uma leitura aceita registra a
revisão de conteúdo que deixou, em vez de `latex_markup`, e deixa de ser LaTeX
quando o conteúdo é editado; registros legados sem revisão são lidos como
antes. A recusa final do piloto é a recusa atual do leitor de visão: um
registro legado `text-layer` sozinho é histórico, e a fórmula é lida de novo.
**Migração:** recusas registradas antes da 0.3.57 (`{leitor: rejeitadas}`) não
têm identidade e são consultadas de novo. Evidência estrita e vínculo da fonte
antes da ativação: #1053.

## 0.3.56 — objetos degradados são contados uma vez (#975)

`pddl_visual_failures` agora conta cada elemento no máximo uma vez, na categoria
do seu tipo atual. Um elemento reclassificado que ainda carrega metadata de
falha obsoleta (uma fórmula depois descrita como imagem) não aparece mais em
duas categorias, então `degraded_targets` é uma cardinalidade de objetos únicos
de cada payload ao vivo. Uma chave de falha restante de um tipo anterior é
obsoleta e é ignorada, então não pode esconder nem duplicar a falha atual; um
tipo sem categoria visual usa sua primeira falha registrada. As contagens por
motivo de elementos com uma única falha não mudam. A ADR-0034 documenta a
semântica, e as métricas de chamadas de modelo também expõem contadores
cumulativos de abandono, cancelamento e fechamento (#974).


## 0.3.55 — reconhecimento como ação do ciclo causal (#934)

O piloto causal de fórmulas lê uma fórmula sem LaTeX por ações que o
planejador compõe, sem sequência fixa:

- `pdf.render@2` (fragmento novo `pdf-render-2.json`, ação
  `crop-formula-region`) recorta a região da fórmula e salva o recorte
  (`region_crop`): `has-region` vira `has-crop`;
- `math.recognize@1` (revisão 2 do fragmento) lê o recorte salvo. Ele exige
  `has-crop` e `awaits-math-reading`: uma leitura que a camada de texto
  recusa fica registrada em `formula_reading_refused`, e o math.recognize não
  é chamado de novo para aquela fórmula;
- `vision.formula@1` (fragmento novo `vision-formula-1.json`, ação
  `read-formula-by-vision`, custo 20) é o modelo de visão lendo o mesmo
  recorte, uma capacidade que o core serve (`causal_formulas.CORE_CAPABILITIES`).
  Ele é planejado quando o math.recognize não é oferecido, foi retirado ou
  recusou a fórmula. A recusa dele é definitiva: a fórmula mantém a camada de
  texto, registrada como reconhecimento `text-layer`, e sai das metas como
  `needs-review`, então as outras fórmulas continuam sendo entregues.

O fragmento base do core (revisão 2) declara `has-crop` e
`awaits-math-reading`, que a projeção observa;
`enrichment.common.formula_crop_evidence` passa a ser `formula_region_evidence`
(um recorte salvo é `has-crop`, não uma região). `formula_action_registry(config,
source=..., vision=...)` registra sempre o `math.recognize@1`, o `pdf.render@2`
com um `FormulaSource` e o `vision.formula@1` com uma porta de leitor de visão;
`pipeline.enrichment.formula_readers` guarda os leitores, que incorporam a
leitura à fórmula como o passo legado a registra, e o `vision_formula_reader`,
o adaptador do modelo de visão e do seu breaker. Três cenários novos do Fast
Downward rodam no CI. Nada é ligado ao runtime (#934 PR 3c-3, #1012).

Os handlers dizem como foi cada alvo: `succeeded`, `failed`, `unavailable` e
`declined`, um resultado local ao alvo e registrado para que as pré-condições
da ação deixem de valer ali (a recusa de um leitor, um desenho, uma caixa que
o renderizador recusou, um recorte perdido). O executor só mantém uma recusa
quando a observação a mostra; o ciclo não gasta orçamento com ela nem conta
para `max_replans` a rodada que ela encerra, uma vez por capacidade e alvo,
então recusas locais nunca retiram um leitor saudável das outras fórmulas.
Uma leitura aceita pelo gate registra `latex_markup`, então `x = 1` é LaTeX
para as conversões, e remove os resultados do conteúdo antigo mesmo quando o
texto não mudou. Um desligamento do executor de modelos interrompe o job
(`CausalCallInterrupted`) em vez de terminá-lo em `error`; a pressão de
admissão conta como resposta ausente. Uma recusa repetida mantém o status e é
cobrada do orçamento (`StepRecord.charged`). Uma leitura que o passo legado
registrou como aceita (`math.recognize`, `vision`) é LaTeX, tenha ou não
marcação. Os registros de passo ganharam `declined` e `charged`, então o
schema do checkpoint passa a `causal-checkpoint:1.1.0`.
`causal_formulas.core_capability_refs()` dá a referência do leitor de visão,
que o `capability_ref` não consegue dar.

## 0.3.54 — mover o shim de depreciação compartilhado para fora de `pipeline/` (#928)

`_deprecated_attribute` agora vive em `acessilia_core._deprecations`, o módulo
neutro compartilhado pelos consumidores de nível superior e de `pipeline/`.
Texto do aviso, categoria, `stacklevel` do chamador e o erro de atributo
desconhecido permanecem iguais. Um teste por subprocesso importa `formula_tools`
e cada consumidor de `pipeline/` nas duas ordens, pegando ciclos eager que o
grafo estático não vê (ele não modela a aresta implícita `pkg.sub -> pkg` de
inicialização de pacote); ele também confere que importar `formula_tools` não
carrega `pipeline`. Ciclos lazy continuam cobertos pelo teste estático.

## 0.3.53 — checkpoints e retomada do ciclo causal (#934)

`execution.causal_checkpoint` dá ao ciclo fechado causal um checkpoint
(`CausalCheckpoint`, `schemas/causal_checkpoint.schema.json`). Ele pertence a
um documento (id do manifesto, id e digest do documento de origem) e carrega
a identidade do job (ADR-0037: o perfil, o schema do checkpoint, o domínio em
que o job planeja e seus fragmentos, os digests do catálogo e dos vínculos, a
política de entrega e os limites). Guarda também um digest do conteúdo, o
último manifesto observado, as contagens de falha, as retiradas e as
chamadas, as entregas confirmadas com suas revisões de conteúdo, o histórico
de todas as rodadas, as chamadas pendentes e interrompidas, as migrações e o
resultado terminal. `run_causal_loop(…, checkpoint=…)` o salva antes de cada
chamada de handler, depois de cada passo, contabilizado passo a passo, e de
cada rodada, e quando o job termina. `decide_resume` decide como reaproveitar
um checkpoint:

- o mesmo documento e a mesma identidade retomam, e um job terminado
  devolve o seu resultado sem replanejar;
- um domínio ou política diferente migra, e a migração é registrada: uma
  migração de domínio descarta as retiradas que dependem do catálogo e as
  entregas, e uma migração de política as mantém;
- outro documento, um manifesto mais novo, outro perfil ou schema, um
  payload corrompido ou um manifesto inválido seguem a política explícita
  `incompatible`: `reject` por padrão, ou `restart`.

As entregas confirmadas entram no problema como fatos `formula-delivered`, e
uma chamada interrompida antes do registro do seu passo é contada e
planejada de novo. Nada é ligado ao runtime (#1012, #1040).

## 0.3.52 — fixar falhas de provedor no contrato da fronteira dos agentes (#1032)

`RuntimeError` genérico deixa de estar na allowlist de degradação dos agentes.
Um wrapper de provedor precisa expor sua falha tipada de Agno, OpenAI, Ollama
ou HTTP/transporte; um `RuntimeError` simples agora sobe como erro local não
classificado em vez de virar `None`. `OSError` é restrito a `ConnectionError`
para falhas de transporte de socket, então erros locais de arquivo como
`FileNotFoundError` também sobem. Testes de contrato constroem as formas de
exceção dos adaptadores fixados para autenticação, rate limit, timeout, falha
de conexão, estouro de contexto e saída estruturada malformada, e exercitam o
wrapper do adaptador OpenAI para resposta malformada e o schema de resposta do
Ollama, para que a allowlist não possa ser ampliada ou perder uma falha real de
provedor sem teste.

## 0.3.50 — defeitos dos agentes sobem ao chamador em vez de virarem degradação de região (#1025)

`VisionAgent.describe_region` e `DataAgent.process_region` continuam degradando
quando o provedor falha, a chamada perde o prazo, a admissão está cheia ou a
resposta estruturada é inválida. Um defeito no próprio código do agente —
`TypeError`, `NameError`, `AssertionError`, `AttributeError`, `ImportError`,
erros de busca e aritméticos, ou outra falha de invariante local — ou um erro
local fatal como `MemoryError`/`SystemError` agora chega ao chamador em vez de
ser registrado como falha de região e retornar `None`. O novo módulo
`agents.failures` reconhece a degradação por uma allowlist positiva de falhas
de wrappers do core, validação, transporte e pacotes de provedor; um
`AttributeError`, `KeyError` ou `TypeError` cru de um adaptador sobe como
defeito. `RuntimeError` genérico permanece no caminho de compatibilidade para
wrappers de provedor, então uma invariante local precisa levantar
`AgentInvariantError`; restringir essa exceção de compatibilidade está
registrado na #1032. O módulo também concentra o formatador de traceback usado
pelos dois agentes, e o `DataAgent` deixa de importar `traceback` no meio do
método.

## 0.3.49 — o ciclo fechado do perfil causal (#934)

`execution.causal_loop.run_causal_loop` executa o piloto de fórmulas em
rodadas: planeja a partir do manifesto como ele está, executa o plano
(`execution.causal_executor.execute_causal_plan`) e replaneja dentro de
`max_replans`. O executor confere o plano com `validate_causal_plan`, não
executa nada de um plano feito para um manifesto anterior, e confere cada
passo contra o manifesto observado antes da chamada (as pré-condições; sem
elas, nada é chamado) e depois dela (os átomos de representação que a ação
adiciona e remove). Cada capacidade é chamada pelo handler do seu vínculo
(`execution.causal_actions.CausalActionRegistry`) dentro do log de escritas
derivadas (#840); uma exceção do handler é registrada como defeito, não como
falha da capacidade. `has-mathml` agora exige MathML estruturalmente válido
(`formula_conversions.is_mathml`), no compilador e na observação. Uma
capacidade que não pôde atender sai do snapshot até o fim do job, e uma que
falha gasta um orçamento de falhas por capacidade; a entrega degradada decorre
então da política e da composição. O relatório dá a cada fórmula
`delivered`, `delivered-degraded`, `ready`, `pending` ou `needs-review`
(fórmulas `unresolved`), e uma entrega só vale para a revisão de conteúdo que
entregou. O registro de produção tem `math.convert@1` e `math.verbalize@1`,
pelas funções por fórmula `convert_formula` e `verbalize_formula`, que os
métodos do 2.4 agora compartilham. Nada é ligado ao runtime (#1012).
## 0.3.48 — atualizar o relatório de chamadas opcionais com a evidência do job (#996)

A decisão de disponibilidade do primeiro plano continua fornecendo os fatos de
catálogo para todo replan, mas o relatório de chamadas opcionais agora acompanha
o documento sem reler o catálogo da Toolbox. A decisão captura, no início do
job, uma projeção compacta dos motivos por capacidade/provider opcional,
inclusive métodos que o primeiro manifesto não pediu. Um replan ou retomada que
adiciona um elemento que o primeiro relatório não viu — por exemplo uma imagem
lida como fórmula que passa a chamar `math.recognize` — acrescenta as novas
chamadas e razões a `degraded_methods` a partir dessa evidência, e entradas do
primeiro plano nunca são descartadas. Quando a evidência original não está
disponível (checkpoint anterior a esta versão, catálogo indisponível ou modo
`off`), o relatório é marcado como parcial com o motivo, em vez de inventar
disponibilidade. `requirements`, `offered`, `blocked`, `mode` e a revisão do
catálogo do plano permanecem inalterados.
## 0.3.47 — planejamento do perfil causal: Fast Downward, contrato do plano e validador (#934)

`planning.causal_engine.CausalPlanningEngine` planeja o piloto de fórmulas com
o Fast Downward sob limites explícitos de tempo e memória, e recusa o
planejador interno (ou `both`) para o perfil causal, sem fallback;
`planning.profiles` nomeia os perfis (`obligations@2.4`, `causal@1`) e seus
backends. O resultado segue os códigos de saída documentados do Fast
Downward: `solved`, `solved-at-limit` (plano de um portfolio, não declarado
ótimo), `unsolvable` (provado, ou uma busca completa esgotada),
`search-incomplete` (sem plano e sem prova), `resource-limit`, `invalid-plan`
e `error`; um plano só é devolvido depois do validador.
`planning.causal_plan.CausalPlan` (`schemas/causal_plan.schema.json`) é o
contrato de plano do perfil: cada passo nomeia a ação, os ids dos elementos
que ela transforma e o vínculo `capacidade@versão` explícito vindo da
composição, e o plano traz a identidade do manifesto registrada pelo
`CausalProblem`, o domínio composto e seus fragmentos, o snapshot, o problema
e um digest do plano concreto. `validate_causal_plan` confere de novo o
contrato, a identidade e os digests dos textos, e depois reproduz o plano a
partir do texto do domínio e do problema (`planning.causal_pddl`), que
reconfere as invariantes do subconjunto `planning/domain-fragment@1` e do
problema compilado. `planning.fast_downward.run_fast_downward` é a chamada do
Fast Downward que os dois perfis compartilham; ela encerra o grupo de
processos do planejador no timeout, e o backend 2.4 mantém o comportamento.
Nada é ligado ao runtime (#1012).

## 0.3.46 — o piloto causal de fórmulas: fragmentos de produção e problema (#934)

O core passa a trazer fragmentos `planning/domain-fragment@1` curados para a
família de fórmulas: uma base do core com ações simbólicas de entrega e os
fragmentos v1 de `math.recognize`, `math.convert` e `math.verbalize`, cujos
custos são os custos legados dos métodos.
`planning.causal_formulas.compile_formula_problem` projeta as fórmulas
observadas em fatos de representação (LaTeX, região, MathML e fala válidos,
degradação permitida pela política) e uma meta de entrega por fórmula, sem
obrigação intermediária e sem ordem imposta. Um snapshot de catálogo
obrigatório decide quais fragmentos de capacidade são compostos.
`formula_conversions.conversion_is_current` é a forma somente leitura da
política de invalidação da #871 que a projeção usa. Nada é ligado ao runtime:
o domínio 2.4 continua padrão (#1012). O reconhecimento remove as
representações do conteúdo que substitui, como seu handler; uma região só é
fato com evidência de recorte (`enrichment.common.formula_crop_evidence`); a
entrega degradada é uma política que quem chama declara
(`allow_degraded_delivery`). `planning.pddl_symbols` reúne os helpers de
símbolos PDDL que os dois compiladores compartilham.

## 0.3.45 — recusar qualquer escala inteira positiva de downscale (#864)

`plan_downscale` retorna `None` para qualquer inteiro positivo antes de
convertê-lo para float: um inteiro é sempre pelo menos 1, então nunca reduz o
maior lado. Isso elimina o `OverflowError` de `math.isfinite` e de
`int(longest * scale)` para valores como `10**400` e `1e306`, enquanto escalas
não positivas e não finitas continuam levantando o `ValueError` documentado. O
`vision_payload.downscale_image` do core recusa o render em vez de deixar o
erro escapar.

## 0.3.44 — fragmentos de domínio curados e sua composição (#640)

O core lê documentos `planning/domain-fragment@1` (ADR-0038): um fragmento
PDDL curado e versionado de uma capacidade na sua versão exata de contrato, ou
o fragmento de workflow do próprio core. `planning.fragments.compose` verifica
nomes e tipos (requisitos, hierarquia de tipos, assinaturas de predicados,
ações únicas e corretamente vinculadas, as referências `capacidade@versão` do
snapshot do catálogo, que todo chamador precisa informar) e gera um domínio
determinístico com uma referência por fragmento e um mapa somente leitura de
ação para vínculo. Um fragmento é construído só a partir do seu JSON canônico
e é imutável, então seu digest sempre corresponde ao conteúdo;
`hashing.canonical_json` é a única política de JSON canônico, compartilhada
com `json_sha256`. Nada é traduzido de schemas de ferramentas. A composição não está ligada ao runtime:
o domínio 2.4 continua padrão e sem mudanças. O job fixado do Fast Downward
resolve fixtures compostas; o planejador interno interpreta só o domínio 2.4.

## 0.3.43 — invalidação seletiva e proveniência das conversões de fórmula (#871)

Uma nova marca de matemática inline não descarta mais `mathml` e
`verbalization` de toda fórmula: a projeção do payload compara os produtos
implícitos sob as variáveis que cada conversão usou com o contexto entregue e
invalida só as que têm o LaTeX marcado alterado. Uma conversão de origem desconhecida
(o extrator ou um checkpoint legado), ou corrigida por um passo posterior, é
preservada mesmo quando as variáveis mudam; este core registra as variáveis e um digest de cada resultado
que escreve em `metadata.formula_conversion`. O passo também pesa um bloco
pelos trechos de matemática inline que `docstruct.text.math_spans` reconhece,
em vez do caractere `$`, então moeda (`R$ 10,00`) não é evidência de variável.
O construtor do payload repete a invalidação seletiva contra as páginas
projetadas, usando o contexto matemático canônico, então evidência que um passo
planejado posterior acrescenta é pesada e conteúdo que o payload exclui não é. A obrigação `verbalize-formula` continua satisfeita e a
construção canônica regenera só o que foi descartado, como projeção do
manifesto final (ADR-0036).

## 0.3.42 — aposentadoria do `pandoc-code`: um bloco de código vazio não derruba mais o job (#993)

Todo elemento `code` ganhava uma obrigação `preserve-code-semantics`, atendida
só pelo `pandoc-code` local. O método normalizava o texto do código no
manifesto, o que o construtor do payload já faz para todo bloco de código com
o mesmo `normalize_code_text`, que normalizava de novo. Num bloco vazio ou só
com espaços ele falhava, escalava para revisão humana e, como o kind é
crítico, derrubava o job inteiro.
- Uma passada de `normalize_code_text` não era idempotente: uma quebra de
  linha no início ou no fim escondia da primeira passada um bloco achatado,
  então `"public class A { int x; }\n"` ficava numa linha e a segunda passada o
  refluía. O texto entregue era, portanto, a passada dupla. A Docstruct 0.6.1
  repete a passada até o texto estabilizar. Ela é idempotente e igual à antiga
  passada dupla no corpus testado e em 20.000 entradas aleatórias.
- O payload normaliza o código em `_element_to_block`, antes do ramo de
  callout, então o código dentro de um callout também é normalizado. Antes ele
  só recebia a passada do método aposentado.
- `tests/test_code_block_delivery.py` compara o texto entregue com a antiga
  passada dupla para um bloco comum, o conteúdo de um callout e um checkpoint
  legado já normalizado uma vez.
- Elementos de código não recebem nenhuma das chaves de conteúdo derivado
  (#840), então nenhum metadado derivado obsoleto acompanha o texto
  normalizado.
- A fidelidade da própria normalização (espaços em literais, TABs, blocos
  vazios que podem ser conteúdo perdido) é a #998.
- `preserve-code-semantics` agora é só observação: a observação
  `code-requires-processing` permanece, sua mensagem descreve a normalização
  da exportação, e nenhuma obrigação é planejada.
- Kinds por tipo de elemento agora podem ser só observação.
  `_derive_processing_needs` não planeja obrigação para uma lista de métodos
  vazia. Quando um elemento é reclassificado para um desses tipos, nenhuma
  obrigação substitui a removida, e as arestas sobre a obrigação removida são
  descartadas; nenhuma reclassificação em produção chega a um desses tipos
  ainda. Um teste mantém os kinds só de observação iguais a
  `RETIRED_OBLIGATION_KINDS`, então uma lista de métodos esvaziada por engano
  falha.
- O `pandoc-code`, seu handler, custo, mensagens e traduções foram removidos.
  `LOCAL_METHODS` perde uma entrada transitória, e o subconjunto transitório e
  a baseline de métodos transitórios ficam com 16 métodos.
- Manifestos e checkpoints antigos descartam suas obrigações
  `preserve-code-semantics`, em qualquer status, pela migração da 0.3.37.
- O construtor do payload continua chamando o `code_reflow` da Docstruct. Isso
  é dívida da #735 na exportação, não um método planejado.
- O domínio PDDL e a descrição fixados, o SDK e a Toolbox não mudam.

## 0.3.41 — os follow-ups da #809: testes do caminho enforce e as descrições congeladas (#936, #937, #939)

- A suíte do Core agora planeja um documento novo sob `enforce` por `decide()`
  e pela projeção real de `CatalogueFacts`, com um provider secundário ausente
  e uma capacidade obrigatória ausente que mudam o método selecionado (#937).
- Um checkpoint de plano legado em `observe` é retomado, replanejado e depois
  substituído: o replanejamento mantém o método presumido e a decisão, o aviso
  de divergência é observado uma vez, e um checkpoint gravado sob `observe` é
  invalidado pela identidade de planejamento, então o próximo plano usa o
  snapshot `enforce` atual (#939).
- `planning/domains/README.md` registra a política de congelamento dos pares
  domínio/descrição versionados: a descrição 2.4 distribuída mantém o texto
  histórico de `observe`, enquanto a documentação viva descreve os modos
  atuais; uma mudança exige uma nova versão de domínio e a migração do plano
  (#936). A guarda de identidade do domínio continua fixando cada par
  domínio/descrição.

## 0.3.40 — o relatório de degradação nomeia só as chamadas que o documento faz (#859)

O relatório de chamadas opcionais (`degraded_methods`, ao lado de `optional`)
agora é filtrado pelo documento quando o gate tem o manifesto. Um método só é
listado quando o documento fará a chamada ausente:
- `picture-description` recorta uma página só quando uma imagem tem uma; uma
  imagem de DOCX ou HTML traz os próprios bytes (`_extract_picture_bytes`
  retorna antes de renderizar), e uma imagem já descrita fica de fora, então
  um DOCX não informa nada;
- `formula-recognizer` e `formula-region-classifier` pulam uma fonte que não
  pode ser renderizada. Também reutilizam um `region_crop` salvo e legível, e
  uma fórmula sem página e sem recorte salvo não faz nenhuma das chamadas; um
  recorte salvo ilegível cai no render;
- `table-enrichment` recorta uma tabela só quando ela é lida de uma imagem e
  não montada a partir do próprio texto, e lê `document.text.spans` para as
  tabelas que vai marcar — inclusive as que lê primeiro, cuja nova AST as
  torna marcáveis — só num PDF com `INLINE_MATH_DETECTION=fonts`;
- `inline-math-marker` lê os spans só num PDF com a detecção ligada e prosa ou
  tabela obsoleta a marcar.
- `optional` é a mesma lista por documento, então um método sem chamada
  aparece com lista vazia; `document_filtered: true` registra que o relatório
  foi filtrado (a chave fica ausente caso contrário). `evaluate` sem manifesto
  mantém o relatório por método, omite a chave e diz "may run degraded";
  `decide` sempre passa o manifesto e diz "will run degraded".
- Cada passo é dono do predicado por trás das suas chamadas opcionais
  (`pictures_need_crop`, `tables_for_enrichment`, `formula_recognition_calls`,
  `formula_regions_need_render`, `inline_math_reads_spans`,
  `table_enrichment_reads_spans`), então o gate e o passo não divergem.
- O teste de fixação `test_the_report_is_per_method_not_per_document` é
  substituído pelos testes de DOCX, PDF e camada de texto, com casos para a
  ordem ler-depois-marcar das tabelas, o backfill de texto, a página e o
  recorte salvo das fórmulas e a redação sem manifesto.
## 0.3.39 — aposentadoria do `rep-guard`: a fusão dupla não falha mais numa página guardada (#986)

No modo de fusão dupla, a fusão guarda os blocos mesclados contra laços de
repetição usando os textos de página dos dois providers como referência e
registra os tokens cortados. Essa mesclagem é uma representação intermediária:
um documento estruturado mantém a extração primária (ou roteada por página), e
só um manifesto apenas de texto adota a mesclagem guardada por meio de
`dual-provider-fusion`. A contagem gerava uma obrigação `guard-repetition` cujo
único método, o `rep-guard`, guardava de novo o texto entregue **sem
referências**. Como as referências são os próprios textos dos providers, a
fusão só corta um laço criado pela própria mesclagem, que não está no texto
entregue. Assim, o `rep-guard` não achava nada, falhava, escalava para revisão
humana e, como o kind é crítico, derrubava o job; ou achava uma repetição que a
fusão manteve porque uma referência a mostra, e a cortava para uma cópia.
- `guard-repetition` agora é só observação. `guard-repetition-detected` guarda
  o `tokens_cut` da fusão, redigido como evidência sobre a mesclagem
  intermediária, não sobre o texto entregue, e nenhuma obrigação é planejada.
- O `rep-guard`, seu handler, custo, mensagens e traduções foram removidos.
  `LOCAL_METHODS` perde uma entrada transitória, e o subconjunto transitório e
  a baseline de métodos transitórios ficam com 17 métodos.
- Manifestos e checkpoints antigos descartam suas obrigações `guard-repetition`,
  em qualquer status, pela migração da 0.3.37 (`manifest/retired.py`,
  `pipeline/retired_checkpoints.py`). Um plano salvo com uma é migrado, com os
  orçamentos de recuperação preservados.
- Não é restaurado: um documento ou checkpoint em que o `rep-guard` já cortou
  uma repetição legítima mantém esse texto (`metadata.repetition_guard` só
  registra a contagem). Documentos em cache não são reprocessados
  automaticamente; incremente `PROCESSING_MODEL_REVISION`, ou reenvie o
  documento afetado, para extraí-lo de novo. A política geral para mudanças de
  comportamento do Core e caches é a #955.
- Laços presentes no próprio texto de um provider nunca são cortados no modo
  dual, porque esse texto é a referência deles (#992). Isso não muda aqui, e o
  `rep-guard` só chegava a esse caso por coincidência.
- O `document.text.guard_repetition@1` da Toolbox
  (A11yDevs/acessilia-toolbox#186) reproduz o `rep-guard`, inclusive a falta de
  referências, e fica sem consumidor (A11yDevs/acessilia-toolbox#194). A #981
  foi substituída.
- `tests/test_dual_repetition_guard.py` executa a extração dual real, com e sem
  roteamento de páginas, simulando só a saída do `merge_blocks`. Um laço só da
  mesclagem é registrado e o job entrega; uma repetição que uma referência
  justifica é entregue inteira.
- O domínio PDDL e a descrição fixados, o SDK e a Toolbox não mudam.

## 0.3.38 — mudanças de conteúdo invalidam resultados derivados (#840)

A marca de matemática inline, o MathML e a fala de um elemento agora acompanham
o conteúdo de onde foram calculados; um `latex_normalized` legado de um
checkpoint antigo é descartado da mesma forma. Um handler que reescreve o texto
ou a AST da tabela descarta essas chaves quando a revisão mudou e as mantém
quando não mudou; um elemento inalterado, portanto, não gera nova chamada à
Toolbox ou ao modelo. A notificação compartilhada fica em
`acessilia_core.manifest.derived`, e o executor também a aplica na fronteira de
cada passo, para que um handler que se esqueça dela não deixe um resultado
obsoleto. As conversões de fórmula mantêm a invalidação pelas variáveis do documento.
Um elemento de prosa ou uma tabela cuja marca de matemática inline qualquer
handler invalide fica `inline_math_stale`; a reconciliação então cria uma nova
obrigação `mark-inline-math` quando uma satisfeita cobria a revisão anterior.

## 0.3.37 — aposentadoria do `latex-normalizer` local (#804)

O método `latex-normalizer` e o seu handler foram removidos em vez de migrados
para a Toolbox: ele só guardava o LaTeX da fórmula sem delimitadores em
`metadata.latex_normalized`, que nenhum renderizador nem código do SDK ou da
Toolbox lia, e `mathml` e `latex-verbalizer` já removem os delimitadores da
própria entrada. O detector continua registrando `normalize-formula-detected`,
mas `normalize-formula` não planeja obrigação.
- Mudança na saída: o bloco canônico de uma fórmula delimitada não traz mais
  `metadata.latex_normalized`, que só passava até ele. Texto, MathML,
  verbalização e chamadas à Toolbox não mudam, com as conversões disponíveis
  ou não (`tests/test_retired_checkpoint_upgrade.py`).
- Checkpoints antigos de manifesto e de enriquecimento descartam as suas
  obrigações `normalize-formula` antes do planejamento. Um checkpoint de plano
  que ainda tenha uma é migrado, não reutilizado: o job planeja de novo a
  partir do manifesto desse checkpoint, sobre a seleção do plano salvo,
  preservando e gravando `replans`, `discoveries` e os adiamentos por
  admissão. Sua execução só é retomada se o novo plano for o mesmo plano; caso
  contrário, o trabalho do plano salvo roda de novo desde o início
  (`pipeline/retired_checkpoints.py`).
- Um checkpoint de execução retomado também perde as obrigações aposentadas.
- `LOCAL_METHODS` e a baseline de métodos transitórios perdem um método.
- `_log_availability` passou para `toolbox_gate.log_decision`. O domínio PDDL e a descrição fixados, o SDK e a Toolbox não mudam;
a descrição v2.4 ainda lista o método aposentado até a próxima versão do
domínio.

## 0.3.36 — sinais de admissão para dimensionar o runner e a fila (#829)

O serviço agora pode dimensionar `QUEUE_MAX_CONCURRENT`, `MODEL_CALL_WORKERS`
e `MODEL_CALL_MAX_PENDING` a partir de contadores de produção, em vez de
inspecionar logs.
- `RunPorts.admission` carrega um `AdmissionObserver` opcional; os métodos de
  imagens, tabelas, classificação de regiões de fórmula, reconhecimento de
  fórmulas e inspeção reportam um passo adiado com o número de alvos quando a
  admissão local os rejeita. Um run fora do serviço mantém o observer no-op.
- `_VisionRetryRunner` e `DataAgent` reportam um retry de admissão e sua
  recuperação por um método opcional do runner de chamadas. Um runner que não
  o implementa não é afetado.
- Os sinais são apenas de reporte: dimensionamento de admissão, retries, cache,
  domínio PDDL e contratos Core–Toolbox não mudam. O serviço é dono dos
  contadores de processo e da superfície autenticada `GET /api/v1/metrics`
  ([ADR-0034](../../docs/adr/0034-model-call-admission-metrics.pt-br.md)).
- O novo campo de `RunPorts` tem default, então chamadores e testes existentes
  continuam funcionando sem alteração.

## 0.3.35 — normalização por página planejada sem previsão local (#948)

O detector emite uma meta de avaliação `normalize-text` por coorte de página
fornecida, incluindo prosa limpa, e deixa de executar o algoritmo local. O aceite
remoto multialvo existente oferece lotes limitados e falha atômica por página.
Há regressões para seleção, descobertas, redirecionamento, checkpoints antigos
por elemento e resultados de uma passagem. A permissão de import do detector
encolhe; SDK, Toolbox e hashes PDDL ficam iguais. A [ADR-0033](../../docs/adr/0033-page-normalization-goals.pt-br.md)
registra a decisão da unidade semântica; a [qualificação](../../docs/architecture/normalization-granularity.pt-br.md)
relata ganhos com planos reais e o custo explícito para páginas limpas/mistas.

Correções da revisão (#970–#972): sincronizar observações pareadas durante a
poda, manter ids lógicos das metas e deduplicar descobertas sobrepostas pela
revisão do texto avaliado. Avaliações limpas ficam cobertas sem `norm_fixed`;
entrada alterada pode criar nova coorte. Mensagens distinguem avaliados de
alterados. Falhas definitivas da coorte preservam todos os alvos e produzem
avisos de degradação com entrega não armazenável em cache.

## 0.3.34 — predecessores explícitos entre passos de documento (#865)

Passos de documento declaram seus predecessores causais por alvos comuns. A
ordem de registro valida essas declarações sem criar dependências por si só.
O reconhecimento de fórmulas declara a classificação; matemática inline declara
as descrições de imagens e o enriquecimento de tabelas. Registros inválidos
falham antes de alterar o manifesto. Escopos das obrigações ordinárias, esperas de
informação de escopo de documento, histórico fechado, validação do DAG e segunda
passagem de arestas são preservados. Bundle do domínio e hashes de planos salvos
permanecem iguais. Isso prepara #948/#934; a composição ainda não saiu do Python.

Correções de revisão: a API individual verifica a declaração registrada recebida
e reconcilia arestas geridas de entrada e saída (#966). Produtores críticos com
falha bloqueiam consumidores tardios nos dois escopos de dependência; esgotamento
não crítico ainda permite degradação e produtores satisfeitos não exigem arestas
novas (#967). Regressões verificam validade do grafo e participação no replanejamento.

## 0.3.33 — validar ordem dos passos retomados antes da proveniência (#960)

O aceite de checkpoints de execução também reutiliza as verificações existentes
do executor para índices consecutivos e quantidade de passos antes de marcar
reuso. Modelos de passo válidos ainda podem violar essas regras; retomadas
recusadas não são proveniência. O executor mantém as verificações para chamadas
diretas. Regressões cobrem resultados fora de ordem ou excedentes, sem mudar a
política de recuperação.

## 0.3.32 — evidência de reuso de checkpoints aceitos (#944, #951)

`RunOutcome` expõe ao host a origem canônica observada e as fases de checkpoint
aceitas, sem persistência nem dependências do serviço. Carregar um checkpoint de
execução compatível não é reuso: o orquestrador só o marca depois de validar seu
manifesto/resultados e construir `ExecutionResume`. Configuração de mídia inválida
também é recusada antes de registrar proveniência. Checkpoints legados aceitos
mantêm a política existente de compatibilidade e são registrados uma única vez.
SDK, contratos da Toolbox e domínio PDDL permanecem iguais.

## 0.3.31 — normalização remota em uma passagem (#929)

Após revisão: slots do diário de normalização também vinculam endpoints e a
revisão de implantação existente (`PROCESSING_MODEL_REVISION` nas opções do
checkpoint de execução). Incremente-a quando a configuração do provider mudar
sem novo id/versão. Construção pública dos lotes, cancelamento/publicação e
invalidação de cache/checkpoints legados têm regressões específicas; o relatório
documenta upgrade/rollback e a descrição congelada do domínio como histórica (#950).

`norm-fix` agora usa `document.text.normalize@1` pelo SDK 0.7.1, após os PRs
Toolbox #174/#177. O Core preserva seleção de alvos, metadados e aceite;
as requisições são delimitadas por quantidade e bytes UTF-8 serializados.
Vínculo estrito da resposta e verificação do contexto atual precedem uma única
atualização atômica da obrigação. Os diários de operação existentes preservam a
identidade dos lotes originais entre tentativas/retomadas; não há fallback local
do algoritmo. O gate de disponibilidade e a identidade de processamento incluem
o novo provider. Referências diferenciais históricas, qualificação HTTP real e
limites estão no [relatório do consumidor](../../docs/architecture/norm-fix-consumer.pt-br.md).
Agrupar obrigações continua uma decisão de planejamento separada (#948); os
demais métodos locais continuam como dívida da #804. Os hashes do domínio PDDL
publicado permanecem iguais.

## 0.3.30 — a rejeição de admissão local chega ao planejador como adiamento retentável (#828)

As etapas de enriquecimento de documento já registravam `admission_rejected`
por elemento, mas o coordenador PDDL só via falhas genéricas ou um passo
coletivo bem-sucedido. Um executor de chamadas de modelo cheio é capacidade
operacional, não saúde do provider nem resultado semântico, e o planejador
agora distingue os casos.
- `MethodResult.failure_kind` e `ExecutionStepResult.failure_kind` carregam
  `admission_rejected` como valor tipado. O schema do relatório de execução
  agora é `1.1.0`, com o campo opcional; relatórios sem ele continuam válidos.
- Os métodos de imagens, tabelas, classificação de regiões de fórmula e
  reconhecimento de fórmulas retornam um resultado de falha com esse tipo
  quando algum alvo foi rejeitado por admissão, em vez de declarar o passo
  coletivo concluído.
- O executor registra o passo como `failed` com o tipo, deixa a obrigação
  `pending`, não registra tentativa do método e pede replanejamento. O mesmo
  método continua disponível, então o replanejamento o repete para os objetos
  ainda pendentes dentro de `max_replans`. Uma ação adiada gasta o orçamento de
  recuperação de falhas, não o de discovery; esgotado esse orçamento, a
  obrigação aberta segue a política de entrega (uma crítica falha o job). O
  checkpoint do plano registra os ids adiados (`admission_deferred_ids`), então
  a troca de plano ou a retomada mantém o orçamento; checkpoints anteriores ao
  campo não restauram nenhum. Um runner fechado continua sendo falha de
  execução; indisponibilidade do provider, timeout e resposta insuficiente
  mantêm a política de registrar o método como tentado e usar as alternativas.
- Um método que adiciona obrigações antes de uma rejeição de admissão ainda as
  seleciona, então o replanejamento não perde o trabalho descoberto (#594).
- A rejeição mantém o método elegível; ela não força o planejador a escolhê-lo
  de novo, porque mudanças de disponibilidade, custos ou metas podem selecionar
  outro método admissível.
- Relatórios de execução 1.0.0 continuam legíveis como registros históricos; os
  novos usam 1.1.0. Um core 0.3.29 não lê um checkpoint de execução 0.3.30 com
  `failure_kind`, então um rollback descarta os checkpoints de plano/execução e
  começa do zero.
- A inspeção de região e de página retorna o tipo em vez de uma falha genérica
  quando o runner local rejeita a chamada.
- O domínio PDDL e os contratos Core–Toolbox não mudam.

## 0.3.29 — o catálogo da Toolbox é sempre a entrada do plano (#809)

O gate de disponibilidade não tem mais o modo `observe`. Desde o domínio 2.4 o
snapshot do catálogo chega ao planejador como fatos do problema, então não
sobrava nada para o `observe` reter: o snapshot agora decide o que é oferecido
em toda execução. `TOOLBOX_AVAILABILITY_GATE` aceita `enforce` (o padrão) ou
`off`; um valor desconhecido, inclusive um deploy ainda configurado com
`observe`, usa `enforce`.
- `enforce` mantém o comportamento de falha fechada: sem catálogo legível, e
  passado `TOOLBOX_CATALOG_STALE_SECONDS`, nenhum método com requisitos da
  Toolbox é oferecido e o planejador cai para métodos locais ou
  `human-review`.
- O gate só relata: registra no log os métodos que o catálogo descarta e grava
  a decisão em `canonical_metadata.pddl_toolbox_availability`. A antiga linha
  de log `would remove` deixou de existir.
- `off` continua como interruptor de emergência; ele não envia fatos de
  catálogo, então todo método roda como se o catálogo oferecesse tudo.
- Um checkpoint de plano mantém a decisão sob a qual foi criado. Um job
  retomado de um plano criado sob `observe` mantém `offered: null` e os fatos
  presumidos, então seus replanejamentos não mudam; apague o checkpoint de
  plano para replanejar sob o snapshot.
- Testes cobrem o retorno do modo removido, o checkpoint legado, o relatório
  do gate e as opções sem caminho `observe`. Documentação, `.env.example`, a
  página de projeção e a ADR-0029 acompanham. A descrição do domínio 2.4
  distribuída fica congelada porque seu hash vincula planos salvos; a página
  viva de projeção registra o conjunto atual de modos.
- Um valor de gate desconhecido ou obsoleto avisa uma vez por processo e usa
  `enforce`; os valores são normalizados, então `Off` continua sendo `off`.
- A chave do cache de processamento sobe para `v15`, para resultados gravados
  pela 0.3.28 sob `observe` não serem reproduzidos pelo TTL.

## 0.3.27 — metas do job sobrevivem a planos que atendem apenas parte delas (#883)

A flag `selected` de uma obrigação mantém seu significado de meta do job
durante toda a execução. `NominalPlan.selected_obligations` define o escopo
do plano atual; `complete-job` espera por esse escopo e pelas metas descobertas
durante a execução. A verificação de entrega continua julgando todas as metas
abertas. O orquestrador deixa de restaurar metas depois da execução.
- O campo opcional `deferred_reason` registra `outside-plan` ou
  `failure-budget-exhausted` nas metas excluídas. O payload de obrigações
  insatisfeitas inclui o motivo quando presente; um plano posterior o limpa
  ao assumir o trabalho.
- Checkpoints antigos sem o campo continuam legíveis; metas apagadas só são
  recuperadas quando o manifesto de planejamento ainda as registra. Metas
  perdidas em ambos não podem ser inferidas. Motivos ausentes continuam
  ausentes na serialização, preservando hashes e vínculos históricos; um
  fixture real de 0.3.26 verifica essa fronteira.
- Os adiamentos são recalculados a cada decisão de replanejamento, mesmo sem
  raízes. Só trabalho replanejável excluído pelo orçamento de falhas recebe
  `failure-budget-exhausted`; `outside-plan` também inclui trabalho esgotado
  ou bloqueado. Satisfação indireta e seleção limpam motivos obsoletos.
- O executor revalida o escopo do plano mesmo depois de cópia sem validação
  ou mutação, e mantém imutável o escopo da execução.
- Testes cobrem planos parciais, avisos e cache na entrega adiada, execução
  posterior, metas removidas e retomada de checkpoints atuais e antigos.
- Decisão de contrato: [ADR-0031](../../docs/adr/0031-job-goals-and-plan-selection.pt-br.md).

## 0.3.28 — o contrato de falha combinada da extração dual fica explícito (#700)

Quando os dois providers falhavam com falhas de provider, o core já levantava
`ToolboxUnavailable` com as duas causas, mas a mensagem vinha do SDK e sempre
dizia `No Toolbox endpoint available` — errado quando uma causa não era
exclusivamente timeout ou indisponibilidade (uma violação de contrato, um erro
HTTP não mapeado como 500, ou uma recusa de capacidade/catálogo). A release do
SDK que carrega #700 escolhe a redação genérica
`No Toolbox provider completed the request` para essas causas; esta release do
core documenta e fixa o contrato de falha combinada que usa essa redação. A
mensagem não afirma que o provider executou a capacidade; as causas tipadas
mantêm essa distinção.
- O contrato de falha combinada ficou documentado para as falhas permanentes:
  um primário permanente (mídia não suportada, entrada inválida, autenticação)
  falha antes de o secundário ser tentado; um secundário permanente com o
  primário falho é levantado como o próprio erro tipado, com a falha do
  primário como causa; nos demais casos o `ToolboxUnavailable` carrega as duas.
- Testes fixam as duas ordens mistas (violação de contrato e timeout em
  qualquer direção, além de um HTTP 500 não mapeado contra um timeout) no mesmo
  tipo/mensagem de erro, o caso de violação de contrato nos dois providers, a
  redação inalterada para falhas apenas de conectividade e os três tipos
  permanentes do secundário.

## 0.3.26 — a violação de contrato é falha de provider no modo dual (#699)

O extrator do core e a fusão do SDK classificavam de formas diferentes uma
`ToolboxContractViolation` levantada pelo cliente: a recusa do transporte
(HTTP 422, JSON inválido, `status` diferente de `succeeded`) derrubava o job
no modo dual, enquanto o `extract_dual_fused` do SDK degradava para o outro
provider. A exceção é sobre a resposta do provider a este documento, não
sobre o documento em si, então outro provider pode respondê-lo corretamente.
- `_provider_failure` agora inclui `ToolboxContractViolation`, seja ela
  levantada pelo transporte ou pela validação do envelope no core. No modo
  dual um primário inválido passa para o secundário, um secundário inválido
  mantém o primário completo, e duas falhas de provider levantam
  `ToolboxUnavailable` com as duas causas em vez do erro do secundário com o
  primário como causa.
- As falhas que não são de provider e continuam permanentes incluem mídia não
  suportada, entrada inválida, autenticação, `ToolboxArtifactNotFound` e erros
  de capacidade. Pelo primário, ainda derrubam o job; pelo secundário,
  degradam quando o resultado do primário está em mãos.
- Testes: uma violação de contrato levantada pelo cliente no modo single
  (levanta), no modo dual (degrada, ou levanta `ToolboxUnavailable` quando os
  dois providers recusam) e no modo de apresentação e com providers idênticos
  (continua levantando); os casos de validação do envelope agora também fixam
  a classificação compartilhada.
- A documentação (`docs/toolbox_integration.md` e `.pt-br.md`) e as
  docstrings do extrator e da fusão do SDK declaram a classificação
  compartilhada.

## 0.3.25 — uma redescrição falha não desdescreve uma imagem (#681)

`_fold_picture_description` mantinha um ramo para uma resposta sem texto que
nenhum caminho de produção produz: `VisionOutput` rejeita descrição ou LaTeX
de fórmula vazios, o salvage mantém 40 caracteres, o truncamento acrescenta o
aviso e o cache de regiões valida na leitura. O ramo, o motivo
`empty_description`, a entrada dele no conjunto de retentativas e a mensagem
de log foram removidos. Uma redescrição falha de uma imagem que já tem a
resposta de um fold agora deixa essa resposta certificada e não registra falha,
então o elemento nunca é reportado como descrito e falho ao mesmo tempo; uma
imagem a que o extrator deu texto o mantém e registra o motivo.
- A entrada `empty_description` das retentativas foi removida; uma resposta
  vazia vira `model_failed` pelo contrato de saída, como qualquer falha sem
  resposta.
- Testes: uma imagem respondida, reconsultada sem a flag de conclusão e com
  uma tentativa falha, continua descrita com seu texto e campos de visão; uma
  chamada falha mantém o texto do extrator; as fixtures de resposta vazia
  foram removidas.
- Documentação: `toolbox_integration` (EN/PT), `.env.example`, o campo de
  settings e o comentário da mensagem de log não descrevem mais a entrada de
  retentativa removida.

## 0.3.24 — uma página roteada para o provedor secundário recupera o texto que só o primário tinha (#887)

`rescue-omitted-block` (#236) só era emitido para uma página cujas
estatísticas de fusão contavam um bloco primário descartado
(`dropped-docling-*`). O resgate existe para as páginas que o roteador toma
do provedor secundário, que perdem todo bloco primário que o secundário não
extraiu; mas o differ roda com `min_len=0`, então um bloco legítimo só do
primário é contado como `unilateral-docling`, nunca descartado. Essa página
perdia o texto, em silêncio, em todas as releases.
- O detector agora também pede o resgate para uma página roteada para o
  secundário (`route: mineru`, o nome que o differ dá ao lado secundário) com
  blocos `unilateral-docling` (`_primary_blocks_lost`). O filtro do próprio
  handler (`_omitted`) ainda decide qual bloco volta: texto legítimo que a
  página não traz.
- Um bloco resgatado é acrescentado durante o plano, então recebe a
  matemática inline no replanejamento (M4b) e invalida as conversões de
  fórmula feitas antes dele.
- O filtro do resgate (`_omitted`) só reconhecia um texto que a página já
  traz a partir de 8 caracteres (`is_duplicate`): um bloco primário mais
  curto que o secundário juntou a outro maior (`Fig. 2`, `Note 1`) voltava
  duplicado. Um texto curto agora é casado por palavras inteiras, com caixa e
  espaços normalizados (revisão do #891).
- Testes: o detector numa página roteada com e sem blocos só do primário e
  numa página que manteve o primário; o caso diferencial `dual-provider`
  agora resgata `See the cart at $v_0$.` na página roteada, com a sua
  matemática inline, e as referências o declaram.

## 0.3.23 — um redirecionamento do mesmo tipo sob o mesmo id é uma mudança (#843)

O M0 (#832) pulava um passo do plano cuja obrigação mudou sob o mesmo id,
mas comparava só o kind, os tipos dos alvos e os métodos admissíveis: os ids
dos alvos ficavam de fora para que uma divisão ou junção, que remapeia os
alvos de todas as obrigações durante a execução (`handlers/structure.py`),
não pedisse um replanejamento a cada divisão. Assim, um redirecionamento que
mantinha os tipos (uma tabela trocada por outra) executava o passo para o
qual o plano não foi feito.
- `remap_references` agora registra o mapeamento de cada divisão e junção no
  manifesto de trabalho (um atributo privado, fora do schema), em ordem. O
  executor os compõe sobre os ids planejados e compara o resultado com os
  alvos atuais (`_retargeted`): uma divisão ou junção sozinha não é mudança e
  não gasta replanejamento de descoberta; qualquer outra coisa é, qualquer
  que seja a forma (um elemento trocado ou acrescentado, novo ou
  preexistente, um removido sem junção, um redirecionamento feito junto com
  uma junção). Uma divisão seguida de junção se compõe, e um id liberado e
  reusado dentro da execução não é tomado por um elemento preexistente.
- O checkpoint de execução salva o registro (`remaps`), então uma retomada
  também separa uma divisão de um redirecionamento; um checkpoint anterior à
  0.3.23 não o tem, e uma divisão antes dele custa um replanejamento.
- `_Applicability` é uma tupla nomeada (kind, tipos, alvos).
- A política de ids não muda.
- Testes: uma divisão e uma junção pelas funções reais `replace_elements` e
  `remap_references`, uma divisão seguida de junção, um id liberado e
  reusado e uma retomada depois de uma divisão executam o passo; uma troca do
  mesmo tipo, um elemento preexistente ou novo acrescentado, uma remoção
  seguida de redirecionamento, uma junção com acréscimo e uma retomada depois
  de um redirecionamento o tornam obsoleto; o orquestrador replaneja um
  redirecionamento e o executa no alvo novo, e uma divisão não custa
  replanejamento.

## 0.3.22 — uma descoberta é atendida depois de esgotado o orçamento de falhas (#842)

Uma execução com um passo falho e uma descoberta era um replanejamento de
falha; com `max_replans` esgotado o laço parava, e uma obrigação crítica que
a execução encontrou fazia o job falhar por causa de uma falha independente e
não crítica.
- Com `max_replans` esgotado, essa execução agora é um replanejamento de
  descoberta, dentro de `max_discovery_replans` e da guarda de assinatura,
  só para o trabalho que nenhuma falha toca (`_discovered_roots`: nunca
  tentado e sem obrigação aberta e já tentada entre as suas dependências). As
  obrigações que falharam e as suas dependentes ficam fora dessa rodada e de
  todas as seguintes, então as suas alternativas nunca rodam; o orçamento de
  descobertas não é um caminho em volta do de falhas. `_replan_allowed`
  virou `_replan_kind` (`failure`, `discovery` ou parar); os contadores e a
  assinatura são salvos com o plano como antes.
- **Ficar de fora não é ser cancelada** (revisão do #882). O executor
  seleciona só as obrigações do plano, então um plano de descoberta
  desselecionava o trabalho falho que deixava de fora, e a checagem de
  entrega não o via mais: uma falha crítica era entregue em silêncio, um
  refinamento sem aviso e em cache. Depois de cada execução, `_run_plan`
  agora seleciona de novo os objetivos que o plano deixou de fora
  (`_restore_goals`: as obrigações selecionadas e não satisfeitas do
  manifesto de planejamento, que o checkpoint do plano salva, então uma
  retomada as mantém). Um objetivo que a execução removeu ou satisfez não
  volta.
- `_discovered_roots` visita cada obrigação uma vez; `_replan_kind` devolve
  um `Literal`.
- Testes (`test_discovery_after_failure_budget.py`): um refinamento deixado
  de fora é reportado com aviso e sem cache; uma falha crítica, ou uma
  dependente crítica nunca tentada, faz o job falhar depois de a descoberta
  ser atendida; um orçamento gasto numa rodada anterior; as raízes em
  qualquer profundidade com tentativas reais; uma retomada dentro do plano de
  descoberta mantém os objetivos e os contadores; uma descoberta que depende
  do trabalho falho ainda faz o job falhar; os tipos isoladamente.

## 0.3.21 — o manifesto entregue é validado (#844)

O laço de replanejamento revalidava o grafo de obrigações (referências e DAG)
só antes de um replanejamento (#832, M0). Uma execução que concluía sem ele
entregava o que um handler deixou: uma obrigação satisfeita apontando para
uma obrigação que ele removeu chegava ao payload, e uma dependente esgotada
(sem método restante, então sem replanejamento) falhava com o resumo das
não satisfeitas em vez da causa.
- `_check_unsatisfied` roda primeiro `validate_delivered_manifest`, qualquer
  que seja o status da execução, dry runs incluídos: o round trip que uma
  retomada faz (`ProcessingManifest.model_validate`), então uma execução
  nunca entrega o que a sua própria retomada rejeitaria. Além das
  referências e do DAG, ele checa as predecessoras das obrigações satisfeitas
  e as contagens do resumo. Falha com a mensagem do manifesto; um manifesto
  válido é entregue como antes.
- Uma fixture de teste que acrescentava uma página sem a sua contagem
  (`test_unstructured_pages.py`) foi corrigida.
- Testes: uma dependente satisfeita e uma esgotada de uma obrigação removida,
  um ciclo, uma obrigação satisfeita esperando por uma esgotada, uma remoção
  que religa a sua dependente (com o que é entregue) e um dry run.

## 0.3.20 — a matemática inline da prosa é uma ação planejada (#640, M4b)

Até a 0.3.19 o orquestrador marcava a matemática inline da prosa antes do
planejamento, e de novo numa passada depois da execução sobre os blocos que
o plano acrescentou (#599). Agora um PDF com prosa a marcar ganha uma
obrigação `mark-inline-math`, satisfeita pelo método `inline-math-marker`,
que acha cada trecho de matemática pelas fontes da camada de texto e o
escreve como `$…$`, com o leitor de spans da execução. Todo passo de
enriquecimento, menos a preparação das imagens, agora roda dentro do plano.
- **A passada depois da execução acabou.** Um bloco que o plano acrescenta
  (um parágrafo do `rescue-omitted`) ganha o passo pela reconciliação. Uma
  execução que terminou e deixou trabalho para os passos do documento
  replaneja para ele, como uma descoberta, com o job concluído reaberto para
  esse replanejamento. Esse gatilho serve a todo passo do documento, não só
  à matemática inline. Uma tabela adotada do provedor secundário é marcada
  como `inline_math_stale` onde suas células mudam, e o passo a marca de
  novo.
- **As conversões de fórmula esperam por ela.** `verbalize-formula` e
  `normalize-formula` leem as variáveis que as marcas da prosa dão, então
  dependem de `mark-inline-math` embora não compartilhem elemento: um
  `DocumentStep` pode declarar `waiting_kinds`, uma dependência declarada
  mínima (declarar predecessores em geral é a #865). Quando o passo marca um
  bloco depois que uma conversão já rodou (um replanejamento), ele descarta
  essa conversão, para que o build canônico a refaça com as variáveis
  finais. Antes de qualquer conversão rodar, nada é descartado, então uma
  conversão que o extrator deu fica.
- Ela vem por último em `DOCUMENT_STEPS`: compartilha um parágrafo com as
  descrições (um documento majoritariamente visual) e uma tabela obsoleta
  com o enriquecimento de tabelas, e roda depois dos dois.
- O passo não é crítico: um bloco que ficou sem marcas mantém o texto do
  extrator, como com a detecção desligada. Ele é `transitional` (a detecção
  roda no core, `docstruct`), com `document.text.spans` como chamada
  opcional (#848). Com a detecção desligada, ou outro formato, ele não muda
  nada; sua mensagem nomeia a detecção (`fonts`, `off`, `unavailable`).
- Antes do planejamento a execução só prepara as imagens, sem mensagem de
  progresso própria; cada método anuncia seu passo dentro do plano.
- Testes: a obrigação e seus alvos, as conversões esperando por ela (também
  no Fast Downward), o método e sua mensagem, a invalidação só depois de uma
  conversão, uma tabela obsoleta, uma execução concluída com um bloco
  acrescentado (replanejada) ou sem nada novo, o bloco
  restaurado pelo `execute` e o `document.text.spans` opcional.
- **Da revisão do #867:**
  - Um job só é reaberto quando o seu replanejamento é permitido. Com o
    orçamento de descobertas gasto, o trabalho que uma execução concluída
    deixou é julgado como em qualquer execução: uma obrigação crítica falha
    o job em vez de sair em silêncio, e um refinamento deixa um aviso,
    mantendo o job concluído.
  - Uma tabela marcada obsoleta de novo depois de o passo marcá-la entra
    numa obrigação nova (`DocumentStep.renewed`); uma esgotada ainda a
    cobre.
  - Um bloco de prosa sem caixas que já traz `$…$` (um parágrafo resgatado)
    entra no passo, que o pesa para a invalidação, como fazia a passada da
    #599; com a detecção desligada, o passo é planejado também para isso.
  - Uma `mark-inline-math` esgotada não segura mais as conversões que
    esperavam por ela (`DocumentStep.critical=False`).
  - O status da detecção dos dois passos vem de um helper só
    (`inline_math_detection_status`), e a documentação (ADR-0011,
    `workflow-actions`, o inventário) descreve o passo planejado.

## 0.3.19 — a classificação de regiões de fórmula é uma ação planejada (#640, M4a)

Até a 0.3.18 o orquestrador conferia os rótulos de fórmula do extrator antes
do planejamento. Agora um documento com regiões de fórmula a conferir ganha
uma obrigação `classify-formula-regions`, satisfeita pelo método
`formula-region-classifier`, que roda o mesmo passo dentro do plano: o
modelo de visão pergunta se cada recorte de fórmula sem LaTeX contém
matemática, um desenho ou algo que ele não consegue dizer, com seu
paralelismo, o breaker e o cache de regiões da execução.
- **Do documento,** como M1–M3, não uma por região como proposto antes.
  Ela tem como alvo, numa fonte que pode ser renderizada, as fórmulas sem
  marcação LaTeX que nenhuma classificação decidiu. A seleção e a execução
  compartilham `formulas_needing_classification`. Um elemento que as
  descrições transformaram em fórmula (uma imagem, ou um visual substituto
  de um documento majoritariamente visual) não é classificado: as
  descrições rodavam depois dela antes do planejamento, então ele nunca
  era, e uma segunda resposta poderia lê-lo como desenho e descartar a
  fórmula que elas deram. Uma classificação que não teve resposta
  (`unclassified`) é tentada de novo quando o passo roda de novo, como nos
  outros passos compostos; `math` e `unresolved` são decisões.
- **Ela compartilha as fórmulas com o LaTeX das fórmulas (M3),** que deve
  vir depois dela. `DOCUMENT_STEPS` lista a classificação primeiro, então
  `recognize-formulas` depende de `classify-formula-regions` nas fórmulas
  que compartilham, assim como as obrigações das próprias fórmulas. A
  política entre os passos do documento agora é: dois passos só
  compartilham elementos quando o primeiro precisa rodar antes do segundo,
  na ordem de `DOCUMENT_STEPS`.
- **Correção:** `reconcile_document_steps` reconcilia as arestas mais uma
  vez depois que as obrigações de todos os passos existem. A passada de um
  passo só liga as obrigações que existem então, então a aresta do
  reconhecimento para a classificação, criada numa passada posterior,
  esperava a próxima reconciliação, e o primeiro plano podia rodá-los em
  qualquer ordem.
- **Ela muda obrigações.** Um desenho vira imagem descrita (as obrigações de
  fórmula trocadas por `describe-image`); uma região incerta vai para
  revisão humana (`verbalize-formula` fica só com `human-review`,
  `normalize-formula` é retirada). O executor pula os passos que mudaram e
  replaneja (M0).
- A mensagem do método conta as regiões achadas como matemática, os
  desenhos, as enviadas para revisão humana, as decididas antes desta
  tentativa (um passo retomado) e o motivo de cada uma que ficou sem
  classificação. O passo se anuncia com uma mensagem própria,
  `STAGE_CLASSIFYING_FORMULA_REGIONS`. Cada região classificada é gravada no checkpoint
  de execução (#836). Ele é `transitional` (sua chamada de modelo é o
  `VisionAgent` do core), com `pdf.render` como chamada opcional (#848).
- Antes do planejamento a execução agora só prepara as imagens e marca a
  matemática inline da prosa, anunciada como `STAGE_MARKING_INLINE_MATH`
  (nova).
- O M4 foi dividido em dois pull requests: a matemática inline da prosa
  (M4b) vem em seguida.
- Testes: a obrigação e seus alvos, a ordem com o reconhecimento (também no
  Fast Downward), a mensagem do método, um desenho e uma região incerta no
  executor e de ponta a ponta, um visual substituto lido como fórmula de
  ponta a ponta (não classificado de novo), uma queda no meio do passo e
  uma queda depois que a classificação mudou obrigações, o `pdf.render`
  opcional e um teste diferencial dos elementos antes e depois.

## 0.3.18 — o plano de redução vem do SDK (#636)

A recuperação de contexto do payload de visão não repete mais a regra do SDK
sobre quando vale a pena reduzir uma imagem. O `toolbox/vision_payload` agora
consulta `acessilia_sdk.toolbox.clients.pdf.plan_downscale` — a mesma decisão
pura que o `downscale_image` do SDK executa —, então o core pula exatamente as
imagens que o render não reduziria, antes de criar um cliente. O comportamento
não muda: um `scale` inválido, bytes desconhecidos e uma imagem não reduzível
continuam devolvendo `None` sem tocar a Toolbox, e uma falha da Toolbox
continua devolvendo `None` depois de fechar o cliente. O core deixa de
importar `docstruct.imaging` e passa a exigir o SDK 0.7.

## 0.3.17 — checkpoints dentro de uma ação composta (#836)

As descrições de imagens (M1), o LaTeX das fórmulas (M3) e o enriquecimento
de tabelas (M2) são cada um uma ação planejada sobre muitos elementos. Para
o planejador cada uma é atômica; a persistência dela não é mais. Até agora
uma queda no meio de uma delas retomava o passo inteiro, pagando de novo as
chamadas de modelo dos objetos já terminados. Agora:
- **Depois de cada objeto terminado** o método grava o manifesto que está
  enriquecendo no checkpoint de execução da execução, como `step_progress`
  ao lado do último passo terminado: o `on_progress` da etapa, agrupado como
  antes do planejamento (uma escrita por vez, o manifesto mais recente),
  serializado no laço de eventos da etapa. Ele passa pelo
  `RunServices.step_checkpoint`, que o orquestrador liga ao seu checkpoint
  de execução; sem fase de checkpoint nova.
- **Uma execução retomada do mesmo plano** recomeça esse passo dele
  (`resumed_manifest`), e os filtros por objeto do passo pulam o que foi
  feito: uma imagem descrita, uma tabela lida, uma fórmula reconhecida. O
  progresso de um passo que o plano não roda em seguida nunca é usado, e o
  próximo passo terminado o descarta.
- **O que o passo interrompido encontrou é mantido.** As obrigações que os
  objetos terminados dele acrescentaram (uma imagem lida como fórmula ganha
  `verbalize-formula`) são selecionadas na restauração, como o executor faz
  quando um handler retorna, então o replanejamento as planeja; do contrário
  um job retomado poderia terminar sem elas. Isso também cobre uma queda
  depois que o handler retornou, antes de o checkpoint do passo ser gravado.
- **Uma segunda queda mantém o progresso da retomada.** O checkpoint de
  execução de uma execução retomada parte do snapshot que ela retomou, então
  o progresso do primeiro passo dela também é gravado.
- A recuperação coletiva (um breaker, uma passada de retry) e as mensagens
  de progresso (`RunServices.progress`) não mudam.
- Testes: quedas no meio do passo com imagens, muitas tabelas e fórmulas
  retomam só com o que o progresso salvo deixou (em que objeto a queda cai
  depende do timing, então os testes conferem esse contrato, não uma lista
  fixa); uma segunda queda no mesmo passo; uma queda depois de uma imagem
  lida como fórmula, no meio do passo e entre o handler e o checkpoint do
  passo.

## 0.3.16 — capacidades opcionais do Toolbox (#848)

As chamadas de um método ao Toolbox agora são de três tipos:
- **obrigatórias** (`METHOD_TOOLBOX_REQUIREMENTS`): a falta de uma exclui o
  método, como antes;
- **opcionais** (`METHOD_OPTIONAL_CAPABILITIES`, novo): a falta de uma
  degrada o método por elemento, então nunca o exclui;
- nenhuma: o método roda só no core.

`picture-description` (`pdf.render`), `formula-recognizer`
(`math.recognize`, `pdf.render`) e `table-enrichment` (`pdf.render`,
`document.text.spans`) declaram suas chamadas opcionais; até agora o gate não
as registrava. Um snapshot que não tem uma delas informa o método em
`degraded_methods`, ao lado de `optional`, nos metadados de disponibilidade
que a saída leva e num aviso de log, tanto em `observe` quanto em
`enforce`. Os fatos do catálogo e o plano não mudam, e os métodos degradam
como antes. Sem snapshot nada é informado como degradado (o `catalog_error`
diz por quê). Um documento cujas únicas chamadas ao Toolbox são opcionais
agora tem o catálogo lido. Um checkpoint de plano de antes não restaura
chamadas opcionais. Onde um método vive (o papel em `LOCAL_METHODS`)
continua uma dimensão separada.
- O relatório é por método, não por documento: um método é listado quando o
  catálogo não tem uma chamada opcional que ele *pode* fazer, mesmo que este
  documento nunca a faça (uma imagem de DOCX traz os próprios bytes). O log
  diz "may run degraded"; informar só as degradações reais é a #859.
- **Correção:** chamadas obrigatórias e opcionais resolvem um provider
  configurado vazio para o padrão do registro, como o cliente faz. No
  `enforce`, um `TOOLBOX_PDF_PROVIDER` vazio excluía um método que o cliente
  roda.
- `evaluate` lê `methods` uma só vez, então um gerador não perde mais as
  checagens obrigatórias.
- `docs/toolbox_integration.md` (EN/PT) explica onde declarar uma chamada.

## 0.3.15 — o LaTeX das fórmulas é uma ação planejada (#640, M3, #846)

Até a 0.3.14 o orquestrador lia o LaTeX das fórmulas antes do planejamento.
Agora um documento com fórmulas a reconhecer, ou rótulos de equação a
separar, ganha uma obrigação `recognize-formulas`, satisfeita pelo método
`formula-recognizer`, que roda o mesmo passo dentro do plano: separa os
rótulos de equação e depois lê o LaTeX das fórmulas sem ele, primeiro o
`math.recognize` e o modelo de visão como alternativa, com seu paralelismo,
o breaker e o cache de regiões da execução.
- **Uma obrigação para o documento,** como as imagens (M1) e as tabelas
  (M2), e não uma por fórmula como proposto antes: o passo compartilha um
  breaker, uma sondagem do `math.recognize` por obrigação (uma segunda, para
  fórmulas encontradas durante o plano, sonda de novo) e seu paralelismo no
  documento inteiro. Ela tem como alvo as fórmulas com um rótulo a separar e, numa
  fonte que pode ser renderizada, as sem LaTeX que nenhum reconhecimento
  registrou. `verbalize-formula` e `normalize-formula` dependem dela, assim
  como as obrigações de página de uma página com fórmula. É o terceiro
  `DocumentStep`, e não compartilha elemento com os outros dois.
- **A lacuna do M1 está fechada (#846).** Uma imagem que as descrições leem
  como fórmula ganha o passo no replanejamento, pela reconciliação, então o
  seu `verbalize-formula` vê o rótulo da equação separado, como antes do
  planejamento até a 0.3.13. O teste que fixava a lacuna foi invertido:
  `test_a_picture_read_as_a_formula_gets_the_formula_steps`. O alcance é o
  que o passo fazia: uma fórmula cujo texto do modelo não tem marcação
  LaTeX é lida pelo `math.recognize` antes da verbalização; o LaTeX que o
  modelo já deu não é lido de novo (uma segunda leitura independente é a
  #852).
- **Uma política para seleção e execução.** Os alvos da obrigação e o
  trabalho do passo compartilham `formulas_needing_number_separation` e
  `formulas_needing_recognition`, então uma fórmula selecionada só para
  separar o rótulo não é lida de novo, nem tem o registro de reconhecimento
  sobrescrito.
- **Ele pode mudar obrigações.** Uma fórmula que a alternativa de visão lê
  como imagem vira imagem, então as suas obrigações de fórmula são trocadas
  por um `describe-image`; o executor as pula e replaneja (M0).
- O método tem sucesso quando o passo rodou para todas as fórmulas da
  obrigação; uma que ficou sem LaTeX mantém o texto e o motivo
  (`formula_recognition_failure`). A mensagem conta as fórmulas reconhecidas
  por método, os rótulos separados, as lidas como imagem e o motivo de cada
  uma que ficou como estava. O passo se anuncia uma vez (o método; a etapa
  não repete mais `STAGE_ENRICHING_FORMULAS`). Uma fórmula cujo recorte não
  pôde ser feito agora registra o motivo (`crop_unavailable`, que os avisos
  entregues contam como o de uma imagem e que tira a execução do cache, ou
  `no_page`), em vez de ficar sem mudança em silêncio.
- Os três passos do documento não compartilham elemento, então a ordem
  deles é o desempate do planejador; numa indisponibilidade parcial do
  provider, o que roda primeiro gasta primeiro o orçamento do breaker
  compartilhado (#853).
- `formula-recognizer` é `transitional` em `LOCAL_METHODS` (sua alternativa
  é o `VisionAgent` do core) e não declara requisito do Toolbox: o
  `math.recognize` degrada para a alternativa e o `pdf.render` por fórmula
  (#848).
- Antes do planejamento a execução agora classifica regiões de fórmula,
  prepara as imagens e marca a matemática inline da prosa. Um checkpoint de
  enriquecimento da 0.3.14 já leu suas fórmulas e não ganha obrigação.
- Testes: a obrigação e seus alvos, a ordem no plano (também no Fast
  Downward), a mensagem e o escopo do método, uma fórmula lida como imagem,
  o fluxo de ponta a ponta imagem → fórmula → rótulo → verbalização e um
  teste diferencial dos elementos antes e depois da migração.

## 0.3.14 — as descrições de imagens são uma ação planejada (#640, M1)

Até a 0.3.13 o orquestrador descrevia as imagens antes do planejamento.
Agora um documento com imagens a descrever ganha uma obrigação
`describe-images`, satisfeita pelo método `picture-description`, que roda o
mesmo passo dentro do plano: o modelo de visão, com seu paralelismo, o
breaker e o cache de regiões da execução, uma passada de retry e a anotação
de posse de novo depois das descrições.
- **Uma obrigação para o documento.** Ela tem como alvo as imagens ainda não
  descritas; sem imagens, num documento majoritariamente visual, seus
  visuais substitutos, ou o primeiro elemento de um documento de uma
  página, como o passo os escolhia, mas nunca uma fórmula nem uma tabela:
  os candidatos e os elementos que o passo mantém compartilham um só teste
  (`is_describable`), então ele nunca pega um que depois deixaria de lado,
  nem retipa uma fórmula ou uma tabela como imagem. Os dois passos do
  documento não compartilham elemento, então nenhum depende do outro; como
  proteção, as arestas entre eles seguem `DOCUMENT_STEPS` (a de um passo
  pode depender da de um anterior, nunca da de um posterior), então não
  fazem ciclo. O método descreve os alvos da sua obrigação ainda
  descritíveis e não descritos, sejam quais forem os candidatos quando ele
  roda, então nunca tem sucesso sem tentá-los; um alvo que agora é lido por
  outro passo é informado como `not_describable`. O `describe-image` de
  cada imagem mantém o `vision-description`, que confere o resultado, e depende dela, assim como
  as obrigações de página de uma página com imagem. A única alternativa é
  `human-review`. O método tem sucesso quando o passo rodou para todas as
  imagens; uma imagem que ficou sem descrição mantém o motivo
  (`vision_failure_reason`), e o seu `describe-image` a valida. A mensagem
  conta as imagens descritas, lidas como fórmula, já descritas e o motivo de
  cada uma que ficou sem descrição.
- **Ela muda obrigações enquanto o plano roda.** Uma imagem que o modelo lê
  como fórmula vira fórmula, então o seu `describe-image` é trocado por
  `verbalize-formula`; um visual substituto que ele descreve vira imagem com
  `describe-image`. O executor pula o passo trocado e replaneja para as
  novas, dentro de `max_discovery_replans` (M0).
- **O que fica antes do planejamento.** O que deriva da inspeção de mídia: a
  imagem de página inteira injetada e a primeira anotação de posse
  (`_prepare_pictures`), para que as obrigações do plano incluam as da
  imagem injetada. O método anota de novo com a inspeção que o orquestrador
  entrega aos serviços da execução (`RunServices.media_inspection`; gravar
  no manifesto os fatos de que ele precisa é a #847), e não injeta de novo
  a imagem de página inteira. A
  mensagem de progresso antes do planejamento agora é a das fórmulas
  (`STAGE_ENRICHING_FORMULAS`); o método anuncia as descrições dentro do
  plano.
- **Uma regra para os dois passos do documento.** As regras da 0.3.13 para o
  enriquecimento de tabelas (cobrir, deixar de lado os alvos perdidos,
  reconciliar as arestas, selecionar uma obrigação nova antes de um
  replanejamento) vão para `pipeline/document_obligations.py` e valem para
  os dois passos (`DocumentStep`, `reconcile_document_steps`).
  `add_table_enrichment_obligation` e as constantes de tabela mantêm os
  nomes.
- **Lacuna conhecida até o M3.** O passo de LaTeX das fórmulas roda antes do
  planejamento, então não vê mais uma imagem que o modelo lê como fórmula:
  essa fórmula fica com o LaTeX do modelo, sem a segunda leitura do
  reconhecedor nem a separação do número da equação. O M3 (#846) torna o
  reconhecimento uma obrigação da própria fórmula; fechar a lacuna é
  condição da release 0.3.0, e um teste a fixa, falhando quando o M3 a
  fechar.
- Um manifesto com todas as imagens descritas, como um checkpoint de
  enriquecimento da 0.3.13, não ganha `describe-images`, então uma retomada
  não descreve nada de novo antes do primeiro plano; a reconciliação de um
  replanejamento dá uma obrigação às imagens que ficaram sem descrição,
  tentadas no replanejamento que a execução já faria. Os candidatos são escolhidos antes de deixar de
  lado os já descritos, então um documento com todas as imagens descritas
  não passa mais para os seus visuais substitutos, como o passo fazia numa
  retomada.
- `picture-description` é `transitional` em `LOCAL_METHODS` (sua chamada de
  modelo é o `VisionAgent` do core) e não declara requisito do Toolbox: o
  recorte por `pdf.render` é por imagem e degrada para `crop_unavailable`.
- Testes: a obrigação, a ordem no plano (também no Fast Downward), o escopo
  e a mensagem do método, uma imagem lida como fórmula replanejada de ponta
  a ponta, a retomada de um checkpoint da 0.3.13 e um teste diferencial dos
  elementos antes e depois da migração.

## 0.3.13 — o executor trata obrigações que uma execução muda (#832, M0 da #640)

Uma reclassificação durante o plano, como uma imagem que o modelo de visão lê
como fórmula, remove as obrigações antigas do elemento e acrescenta novas. O
executor já selecionava as acrescentadas (#594). Agora ele trata também o
resto, para que o M1 (as descrições de imagens como ação planejada) possa vir:
- **Pulado, não falho.** O passo de uma obrigação que esta execução removeu
  ou substituiu fica `skipped`, com o motivo (`EXE_OBLIGATION_REMOVED`). O
  mesmo vale para o passo de uma obrigação que agora depende de uma obrigação
  aberta que este plano não executa antes dele: uma encontrada durante a
  execução, ou uma planejada e ainda não executada
  (`EXE_OBLIGATION_WAITS_FOR_OPEN`). O replanejamento ordena as duas. O
  `complete-job` fica `skipped`, não mais `failed`, enquanto toda obrigação
  aberta foi encontrada ou adiada por esta execução
  (`EXE_DISCOVERED_OBLIGATIONS_OPEN`, que as agrupa por kind). Uma que o
  plano executou e deixou aberta continua sendo falha.
- **Obsoleta sob o mesmo id.** O passo de uma obrigação mudada sob o mesmo
  id (outro kind, alvos de outros tipos, ou o método do passo que deixou de
  ser admissível) também fica `skipped` (`EXE_OBLIGATION_CHANGED`), e o
  replanejamento decide de novo. Um redirecionamento que mantém os tipos
  (uma divisão ou uma junção) não é mudança.
- **Uma remoção religa.** Um handler que remove uma obrigação precisa religar
  as dependentes dela à substituta, como faz a reconciliação; o manifesto
  recusa uma dependência pendurada. O executor relata uma que ficou
  pendurada pelo nome (`EXE_DEPENDENCY_REMOVED`), em vez de um `KeyError`.
  Antes de a guarda de descoberta ler o estado, o orquestrador recheca as
  referências de obrigação e o DAG do manifesto que a execução mudou, então
  uma referência pendurada deixada por um handler em qualquer ponto do grafo
  faz o job falhar com a mensagem do manifesto, em vez de um `KeyError` da
  guarda. As mensagens das checagens do grafo (alvos, dependências e
  artefatos inexistentes, autodependência, ciclo) seguem o idioma, como as
  do executor.
- `skipped` já era um status de passo do relatório de execução, então o
  contrato não muda. Uma execução em que só as obrigações mudaram não tem
  passo `failed`.
- **Limite próprio.** Depois de uma execução sem passo falho, o orquestrador
  replaneja com um limite próprio, `max_discovery_replans`, separado de
  `max_replans`, que continua contando as falhas. É uma opção do construtor
  (valores negativos contam como 0), que o serviço lê de
  `PDDL_MAX_DISCOVERY_REPLANS` (padrão 3). Um valor diferente do padrão entra
  nas identidades do checkpoint e do cache, então o padrão mantém as da
  0.3.12. Ele para quando um replanejamento partiria do estado de
  planejamento de que o anterior partiu (`planning_signature`, tomada depois
  da reconciliação: alvos, dependências, status e métodos tentados, não só
  ids). O contador e a assinatura são salvos com o checkpoint de plano
  (`discoveries`, `previous_signature`) e restaurados na retomada; um
  checkpoint sem eles retoma como antes.
- **A falha tem precedência.** Uma execução com passo falho e descoberta é
  um replanejamento de falha, então o orçamento de descobertas nunca
  contorna `max_replans`. Com ele esgotado, uma obrigação crítica deixada
  aberta faz o job falhar. Atender a descoberta sem tentar de novo o
  trabalho que falhou é a #842.
- **Obrigações do documento reconciliadas.** `add_table_enrichment_obligation`
  também roda antes de cada replanejamento:
  - uma tabela nova entra no enriquecimento aberto, ou ganha um novo
    (`obligation-enrich-tables-2`) quando os existentes estão fechados:
    satisfeitos, ou esgotados (`failed`), que não são planejados de novo.
    Antes de um replanejamento o novo já vem selecionado, então o
    replanejamento o agenda;
  - um enriquecimento deixa de lado as tabelas que o documento perdeu, e um
    que fica sem tabelas é removido junto com as dependências dele
    (`target_ids` não pode ficar vazio);
  - toda obrigação aberta cujos alvos incluem uma tabela depende do
    enriquecimento aberto daquela tabela, e uma aresta para um
    enriquecimento, aberto ou fechado, com o qual não compartilha mais
    tabela é removida. É uma regra sobre alvos, no lugar da lista da 0.3.12:
    além de `linearize-table` e `select-table-source`, ordena as obrigações
    de página de uma página com tabela depois da leitura, como na 0.3.11, ao
    custo de serializá-las atrás dela. Uma aresta para um fechado fica
    enquanto o alvo que a justificou ficar, então um enriquecimento esgotado
    não bloqueia uma dependente redirecionada para outra tabela.
- **O enriquecimento de tabelas se restringe aos seus alvos.**
  `_tables_to_read`, `_enrich_table_structures` e `_mark_table_inline_math`
  recebem `targets`, então um segundo enriquecimento lê e marca só as
  próprias tabelas, e a mensagem dele conta só elas.
- `_plan_progress` e `_thread_status` vão para `pipeline/progress.py`.

## 0.3.12 — o enriquecimento de tabelas é uma ação planejada (#640, M2)

Os dois passos de tabela que rodavam antes do planejamento passam para dentro
do plano (`docs/architecture/workflow-actions.pt-br.md`):
- ler, com o `DataAgent`, as tabelas sem estrutura utilizável ou
  embaralhadas;
- marcar a matemática inline das células a partir da camada de texto.

Um documento com tabelas ganha uma obrigação `enrich-tables`, que tem como
alvo todas as suas tabelas e é satisfeita pelo método `table-enrichment`. Esse
método roda os dois passos como antes: um breaker, uma passada de retry e um
leitor de spans para o documento inteiro. As obrigações `linearize-table` das
tabelas e, no modo dual, `select-table-source` dependem dela, então o plano lê
antes de linearizar ou escolher a fonte, como antes. Um método por tabela foi
descartado: ele esperaria a passada de retry uma vez por tabela que falhasse e
perderia a recuperação das tabelas lidas depois da abertura do breaker.

- `RunPorts.services` (`RunServices`) guarda a infraestrutura que os estágios
  e os métodos de uma execução compartilham, uma execução de um documento:
  `run_breaker`, `run_text_spans` e `progress`. O leitor de spans não guarda
  manifesto; um passo que não consegue ler a camada de texto grava
  `inline_math_detection = unavailable` no manifesto que enriquece, inclusive
  na cópia do executor.
- **O que o resultado do método significa:** a tentativa coletiva rodou. Cada
  tabela mantém seu próprio desfecho (`table_read_failure`: `model_failed`,
  `admission_rejected`, `crop_unavailable`), e seu `linearize-table` a
  valida. A mensagem informa quantas tabelas precisavam de leitura, quantas
  ganharam estrutura, o que ficou e por quê, e o estado da matemática inline
  (`fonts`, `unavailable` ou `off`). Uma rejeição de admissão (#590) é mantida
  e continua poupando o breaker dentro do plano.
- `table-enrichment` é `transitional` em `LOCAL_METHODS`: a mesma computação,
  mudada de lugar. Suas chamadas à Toolbox são condicionais, então não são
  requisitos.
- Um rótulo de localização sobre mais de cinco páginas dá a contagem e o
  intervalo ("12 páginas, de 1 a 12"), para que o passo sobre todas as tabelas
  não liste todas elas.
- Um caso de fixture do Fast Downward confere a nova ordem nos dois
  planejadores.

O que muda, de forma observável:
- O progresso continua: dentro do plano, o método informa "Enriquecendo as
  tabelas com OCR" e "Reconhecendo a tabela N de M" pelo
  `RunServices.progress` da execução, depois da mensagem do próprio passo do
  executor.
- Num documento com tabelas, o plano tem um passo a mais, e seus
  `problem_sha256` e `plan_id` mudam.
- O checkpoint do manifesto é salvo depois dos quatro passos de enriquecimento
  antes do planejamento, não seis. Dentro do plano, o checkpoint de execução
  cobre o passo inteiro, então uma queda no meio dele lê de novo as tabelas que
  já tinha lido naquela tentativa (follow-up: #836).
- Um passo que lança exceção não derruba mais o job na hora. Como qualquer
  método, ele registra uma tentativa falha, o planejador replaneja com
  `human-review` e o job então falha nessa obrigação crítica (com
  `PDDL_MAX_REPLANS`, mais uma execução).
- Um job retomado de um checkpoint de enriquecimento da 0.3.11 já tem as
  tabelas enriquecidas e não ganha a obrigação; um retomado de uma fase
  anterior ganha.

As descrições de imagens (M1) esperam uma preparação do executor (M0): uma
descrição pode retipar uma imagem como fórmula, o que remove uma obrigação
enquanto o plano roda.

## 0.3.11 — fatos de catálogo ligados à versão exata da capacidade

Os fatos de requisito nomeiam cada capacidade na versão exata de contrato que o
cliente do SDK chama, `capability_id@versão` (por exemplo `math.convert@1`,
símbolo PDDL `math-convert-1`). Essa também é a versão que a conferência do
catálogo exige (#640, PR 2). `toolbox_gate.capability_ref` monta a referência a
partir do registro do SDK; uma capacidade fora da allowlist mantém o id simples.

Os passos do plano não mudam, nem em `observe` nem em `enforce`. O problema de
um documento com métodos da Toolbox nomeia as versões, então seus
`problem_sha256` e `plan_id` mudam. Um job retomado mantém o checkpoint de plano
que tem, e os requisitos sem versão desse checkpoint continuam como estão nos
seus replanejamentos.

O `observe` continua o padrão; tirá-lo é um passo posterior, depois que os logs
de produção mostrarem que não há falsos "would remove" (#809).

## 0.3.10 — os métodos de fórmula declaram seus requisitos de Toolbox

`mathml` e `latex-verbalizer` chamam a Toolbox (`math.convert` e
`math.verbalize`, pelo provider de transformação de fórmulas), mas não estavam
em `METHOD_TOOLBOX_REQUIREMENTS`, então o gate de disponibilidade nunca os
conferia (#789). Agora estão declarados:
- em `observe` os passos do plano não mudam. O problema de um documento com
  obrigações de fórmula ganha os fatos `requires` delas, então seus
  `problem_sha256` e `plan_id` mudam; um job retomado mantém o checkpoint de
  plano que tem;
- em `enforce`, um catálogo sem eles descarta os dois métodos: uma obrigação
  `verbalize-formula` cai para `human-review`, e uma `normalize-formula` para
  `latex-normalizer`.

Todo outro método sem requisitos de Toolbox está classificado em
`planning/toolbox_gate.py`:
- `LOCAL_METHODS` associa cada um a um papel e um motivo. Os papéis são
  `transitional` (computação documental ainda no Core, que a ADR-0028 leva
  para a Toolbox, #804), `validation` (confere trabalho feito antes do
  planejamento) e `symbolic` (`human-review`);
- `NEVER_AVAILABLE_METHODS` guarda `table-specialist`, que tem custo mas não
  tem handler.

Testes falham para um método, com custo ou handler, que não esteja declarado
nem classificado, e o conjunto transitório só encolhe.

## 0.3.9 — o catálogo da Toolbox como fatos de planejamento (domínio 2.4)

A ADR-0029 torna a disponibilidade de capacidades e providers predicado do
problema de planejamento (#640, PR 1). O domínio PDDL vai para **2.4**:
- tipos `capability` e `provider`;
- fatos `(requires m c p)` e `(offered c p)`;
- um `(runnable m)` derivado: o método está `available` (o Core tem um
  handler) e o catálogo oferece todo requisito.

`execute-obligation` passa a exigir `runnable` no lugar de `available`. O
domínio 2.3 continua distribuído.

`PddlProblemCompiler.compile`, `PlannerAgent` e `PlanningProblem` recebem um
`catalogue` (`CatalogueFacts`). O gate de disponibilidade o monta a partir do
snapshot do catálogo (`AvailabilityDecision.catalogue_facts()`):
- em `observe`, todo requisito é oferecido, então o catálogo fica visível no
  problema e os planos não mudam. Esses fatos são presumidos, não observados:
  o metadado do gate diz `offered_source: assumed` e lista os métodos que o
  snapshot descarta (`assumed_runnable_methods`); `off` não acrescenta fatos
  de catálogo;
- em `enforce`, o snapshot decide o que é oferecido, e sem snapshot nada é
  (falha fechada). O gate não exclui mais métodos pelo nome
  (`unavailable_methods` fica vazio), e os mesmos métodos são excluídos pelos
  fatos.

Os requisitos e os pares oferecidos da decisão são salvos com o checkpoint
do plano (`AvailabilityDecision.from_metadata`, que substitui o
`_availability_from` do orquestrador), então um replanejamento depois de um
reinício vê o mesmo catálogo. Um checkpoint anterior à 2.4 mantém sua própria
lista de métodos excluídos.

A identidade do checkpoint de planejamento passa a incluir os hashes do
domínio. O executor recusa um plano feito com outro domínio, então, depois
deste deploy, um job retomado planeja de novo em vez de falhar.
Um job retomado reutiliza a decisão de catálogo do checkpoint de plano e não
lê o catálogo de novo (revalidação na retomada: #640, PR 3).

Os símbolos PDDL são únicos no problema inteiro: valores de tipos diferentes
que se normalizam igual (um método e um provider chamados `docling`) recebem
símbolos distintos, e o validador recusa um objeto declarado duas vezes.

O planejador interno é testado com o domínio 2.4. O Fast Downward 26.6 foi
conferido localmente e concorda com ele; o CI ainda não o roda (#790).
`tests/test_fast_downward_domain.py` compara os dois backends. Ele leva o
marcador `fast_downward`, fora da seleção por padrão porque o CI recusa testes
pulados: rode-o com `-m fast_downward` e `ACESSILIA_FAST_DOWNWARD` definido.

## 0.3.8 — o compilador PDDL recusa dependências cíclicas e desconhecidas

O modelo do manifesto recusa dependências cíclicas e desconhecidas entre
obrigações, mas um replanejamento altera o manifesto no lugar. Antes, o
compilador deixava as duas passarem:
- um ciclo compilava, e só o planejador interno o recusava, ao ordenar; o
  Fast Downward apenas não encontrava plano;
- uma dependência desconhecida levantava um `KeyError` cru.

O `PddlProblemCompiler` agora recusa as duas antes de qualquer planejador
rodar, com um `ValueError` que nomeia o ciclo ou a obrigação ausente (#783).
A verificação cobre o fecho selecionado: um ciclo abaixo de uma raiz nomeia só
o ciclo, e uma dependência desconhecida nomeia a obrigação que a tem. O modelo e
o compilador compartilham um percurso (`acessilia_core.manifest.dependencies`),
então reportam o mesmo ciclo; a mensagem do modelo agora também o nomeia.

## 0.3.7 — uma interface de motor de planejamento

Os planos padrão não mudam. `acessilia_core.planning.engine` cria a interface
entre o planejamento e a coordenação do workflow (#632, PR 3; ADR-0029):
- `PlanningProblem` (manifesto, raízes selecionadas, métodos indisponíveis);
- `PlanningResult` (plano, problema compilado, comparação opcional);
- o protocolo `PlanningEngine`;
- `PddlPlanningEngine`, o adaptador sobre o `PlannerAgent`.

O adaptador agora concentra a escolha do backend (`internal`,
`fast-downward`, `both`), que antes ficava no orquestrador. O
`PddlAccessibilityOrchestrator` planeja por `planning_engine`: um motor passado
ao construtor ou, por padrão, um `PddlPlanningEngine` montado a partir das suas
opções de backend a cada chamada de planejamento. Assim, um teste pode
substituir o planejador por um fake.

O contrato do motor:
- `plan` é síncrono e o motor não guarda estado entre chamadas; a propriedade
  aceita atribuição e rejeita um objeto que não segue o protocolo.
- Um motor tem uma `identity`. O `mode` do relatório é `pddl-<identity>`, que
  para o motor padrão é `pddl-<backend>`, como antes. A identidade de um motor
  injetado também entra na identidade do checkpoint de planejamento, então um
  job retomado com outro motor planeja de novo. Os checkpoints do motor padrão
  mantêm sua identidade.
- O coordenador rejeita um resultado cujo plano não confere com o hash do
  problema compilado.
- `PlanningProblem` e `PlanningResult` são imutáveis só superficialmente:
  compartilham o manifesto e o plano (#751).

Duas mudanças menores:
- O `PlannerAgent` é construído no primeiro uso, então um orquestrador com motor
  injetado não carrega o domínio PDDL para ele.
- A regra do plano preferido no modo both agora é `PlannerAgent.preferred`,
  compartilhada com o caminho da CLI; a mensagem de erro da CLI passa a ser a
  do catálogo.

Os padrões `DEFAULT_PLANNER_BACKEND` e `DEFAULT_FAST_DOWNWARD_SEARCH` ficam em
`planning.models`.

## 0.3.6 — descrições canônicas para os schemas PDDL

As descrições dos schemas PDDL agora usam as constantes canônicas em inglês em
vez do lookup do locale ativo, então gerar os schemas é determinístico
independentemente do locale do servidor. Os schemas de execution report,
nominal plan e planning comparison foram regenerados com essas descrições; suas
versões e estruturas não mudam. Os três msgids de descrição de schema foram
removidos dos catálogos de tradução porque são texto canônico de schema, não
strings localizadas. Um teste na raiz agora confere os quatro schemas
versionados contra seus geradores, nos dois locales suportados (#737).

## 0.3.5 — um único writer para os arquivos JSON Schema

Sem mudança de comportamento. As quatro funções `write_*_schema` agora delegam
para `acessilia_core.schema_files.write_schema`, que concentra a criação do
diretório pai e a formatação JSON em UTF-8 (#656).

## 0.3.4 — findings estruturados renderizados pelo SDK

Sem mudança de comportamento. `acessilia_core.pipeline.validators` renderiza
seus findings `(msgid, kwargs)` por
`acessilia_sdk.i18n.translation.resolve_findings` em vez de manter o loop de
formatação no Core. O core agora exige `acessilia-sdk>=0.6,<0.7` (#656).

## 0.3.3 — metadados de timeout da Toolbox pelo SDK

Sem mudança de comportamento. O Core lê os timeout keys próprios dos clientes
por `acessilia_sdk.toolbox.clients.client_timeout_keys()` em vez de introspectar
os internos do módulo de clientes do SDK; `TIMEOUT_KEYS` continua o nome público
do Core usado pela configuração do serviço. O core agora exige
`acessilia-sdk>=0.5,<0.6` (#656).

## 0.3.2 — reexportações da docstruct em formula_tools depreciadas

Sem mudança de comportamento para consumidores migrados; os nomes antigos agora
emitem `DeprecationWarning`. `acessilia_core.formula_tools` mantém `wrap_latex`
e `label_spoken_formula`. Importe os substitutos de `docstruct.text.latex`:
`bare_latex` para `normalize_latex` e `ensure_math_delimiters` para o nome
homônimo. Os consumidores do repositório foram migrados, e os nomes de
compatibilidade ficam até uma versão incompatível posterior removê-los (#656).

## 0.3.1 — reexportações da docstruct depreciadas nas bridges do pipeline

Sem mudança de comportamento. `acessilia_core.pipeline.table_ast` e
`acessilia_core.pipeline.validators` mantêm suas funções localizadas, mas as
funções puras e os msgids da docstruct que eles reexportavam agora emitem
`DeprecationWarning`; importe de `docstruct.tables.ast` e
`docstruct.validation`. Os consumidores do repositório foram migrados, e os
nomes de compatibilidade ficam até uma versão incompatível posterior removê-los
(#656).

## 0.3.0 — o adaptador da Toolbox não reexporta mais o SDK

**Mudança incompatível** para quem importava nomes do SDK por
`acessilia_core.toolbox.toolbox_client`. Importe `PROVIDER_DEFAULTS`, os erros
`Toolbox*`, `ToolboxCapabilityClient`, `auth_headers`, `execute_capability` e
`require_capability` de `acessilia_sdk.toolbox`.

O comportamento em runtime não muda. O adaptador do Core agora só mapeia a
`ToolboxConfig` da execução para a configuração de cliente do SDK e constrói
clientes, então o Core não atua mais como fachada do SDK (#656).

## 0.2.6 — infraestrutura de i18n pelo SDK

Sem mudança de comportamento. A infraestrutura genérica de i18n agora vive em
`acessilia_sdk.i18n` (#712): parsing e normalização de locales, negociação,
contexto de requisição por tarefa, compilação de catálogo e lookup
gettext/plural. O core mantém seus catálogos, ids de mensagem, políticas de
locale e a API pública de tradução `t()`/`n()`. A fachada temporária
`acessilia_core.i18n.parse_locales` foi removida; os nomes existentes
`set_request_locale`/`reset_request_locale` permanecem como reexportações de
compatibilidade, e código novo deve importá-los do SDK. O core agora exige
`acessilia-sdk>=0.4,<0.5`. O novo piso também cobre as APIs do SDK que o Core
0.2.5 já consumia -- fusão dual, downscale/validação de render e `run_sync` --
que o SDK publica na 0.4.0; os metadados do 0.2.5 ainda apontavam para 0.3.x.

## 0.2.5 — fusão dual, downscale, validação de render e bridge sync/async via SDK e docstruct

Sem mudança de comportamento, exceto dois casos-limite menores descritos
abaixo. O core passa a delegar a extração com dois provedores, a
fusão/roteamento puro de payloads, a redução de escala de imagens, a
pré-validação de mídia renderizável e os bridges síncrono/assíncrono ao
`acessilia-sdk` e ao `acessilia-docstruct` (#612):

- `pipeline/fusion.py`: `extract_fused` delega para
  `acessilia_sdk.operations.fusion.extract_dual_fused` (preservando os logs de
  falhas por provedor e fallback de artefato via `DualFusionUnavailable`),
  enquanto `fuse_extraction_payloads` e `apply_page_routes` delegam para
  `docstruct.fusion.payload.fuse_extraction_payloads` e `route_pages`
  (preservando os logs de páginas roteadas e ausentes).
- `toolbox/vision_payload.py`: `downscale_image` delega a renderização para
  `acessilia_sdk.toolbox.clients.pdf.downscale_image`, mantendo no core o ciclo
  de vida do cliente com `ToolboxConfig`, o log localizado e o retorno `None`.
- `pipeline/toolbox.py` e `pipeline/judge.py`: substituem `_check_renderable`
  por `acessilia_sdk.toolbox.clients.pdf.check_renderable`.
- `pipeline/handlers/inspection.py` e `pipeline/handlers/fusion.py`: substituem
  os bridges síncrono/assíncrono duplicados por `acessilia_sdk.runtime.run_sync`.

Casos-limite menores:

- O `ValueError` de divergência de tipo de mídia em `check_renderable` passa a
  dizer `Source is <declared> but would be sent as <extension>` (sem o trecho
  `"in the manifest"`).
- `vision_payload.downscale_image` com `scale` não positivo ou não finito passa
  a devolver `None` sem construir cliente da Toolbox, em vez de renderizar uma
  imagem de 1 px.

O core passa a exigir `acessilia-docstruct>=0.5.8,<0.6` (#612).

## 0.2.4 — primitivas estruturais do docstruct 0.5.7

Sem mudança de comportamento, exceto um caso-limite mais estrito. As
implementações duplicadas do core passam a chamar o `acessilia-docstruct`
diretamente (#612): as verificações de tabela e o `DataOutput.table_ast`
(`docstruct.tables.structured`), a detecção e o reparo da hierarquia de
títulos (`docstruct.sections`), a ordenação pelo esqueleto
(`docstruct.fusion.skeleton`, mesmo limiar de 0.5), os helpers de caixa dos
slides (`docstruct.geometry.boxes`), a inspeção de cabeçalhos PNG/JPEG
(`docstruct.imaging`) e o `is_legitimate_text` (`docstruct.fusion.noise`).

O caso-limite mais estrito: um `table_ast` cujo `rowspan`/`colspan` traz um
booleano JSON sobrevivia ao `isinstance(span, int)`; o normalizador estrito o
descarta. Caracterizado em `libs/core/tests/test_docstruct_057_adoption.py`.

O core passa a exigir o docstruct 0.5.7 ou mais novo (#612).

## 0.2.3 — o juiz de página pela operação do SDK

O método `vlm-pairwise-judge` renderiza a página e consulta o juiz pela
operação do juiz de página do SDK (`acessilia_sdk.operations.page_judge`,
#470). O core mantém as suas decisões: a conferência da fonte, quais páginas, o
aviso de truncamento, o limiar e o que cada falha significa. As requisições,
as escolhas e as mensagens de falha não mudam, exceto num caso. Uma resposta
cujo documento não é um objeto (null, lista, texto, número, booleano) levantava
`AttributeError` para fora do método; agora faz o método falhar como uma
resposta sem `pB` válido.

## 0.2.2 — AST de tabela a partir das linhas, pelo docstruct

O construtor do payload e o preenchimento de tabelas montam o AST de uma tabela
a partir das linhas com o `docstruct.tables.ast.table_ast_from_rows`, em vez da
cópia do core (#470). Nas entradas do core, listas de células, as duas só
diferem nas linhas em que todas as células estão em branco: o docstruct as deixa de fora e devolve `None` quando não sobra
nenhuma. A única entrada que chega a isso é uma tabela cujo texto é só espaço
em branco e que não tem um AST de tabela aproveitável: o bloco dela no payload
passa a ter `table_ast: None` em vez de um AST de uma célula vazia. A tabela do
documento canônico e as exportações não mudam.

## 0.2.1 — geometria de caixas dos slides vinda do docstruct

Sem mudança de comportamento. O layout de slides (`manifest/slides.py`) usa a
geometria de caixas do docstruct em vez das suas próprias cópias:
`boxes_overlap` e `union_area`, novas em `docstruct.geometry.boxes`, e
`docstruct.fusion.similarity.area`. O core passa a exigir o docstruct 0.5.6 ou
mais novo (#470).

## 0.2.0 — validação canônica estrita na exportação

**Mudança incompatível de validação:** TXT, HTML, DOCX e PDF/UA exigem que o
documento normalizado inteiro corresponda ao schema empacotado do docstruct,
após a auditoria existente e antes da seleção de perfil. Tipos customizados,
IDs de bloco/seção ausentes e valores inválidos antes aceitos passam a gerar
`ValueError` localizado antes do renderer. Falhas de auditoria têm precedência.

Antes de adotar 0.2.0, construa árvores com `docstruct.canonical` ou forneça
todos os IDs/campos necessários. Corrija valores inválidos; represente semântica
customizada com um dos onze tipos suportados e metadados. Blocos customizados
em nível filtrado pelo TXT não contornam o gate. Células numéricas continuam
convertidas em texto pelo sanitizador; extensões de metadados são válidas.
Texto/Markdown continuam passando pelo builder.

Mappings persistidos/em cache, incluindo jobs retomados, são conferidos ao
exportar. Artefatos existentes e tokens não são revalidados.

Serializadores puros, fallback, schema, contratos do SDK, perfis, nomes e
downloads legados não mudam. Não há nova flag ou fallback. Veja o
[ADR 0026](../../docs/adr/0026-strict-canonical-export-gate.pt-br.md) e o
[corpus de compatibilidade](../../tests/fixtures/export_schema_gate/README.pt-br.md).
