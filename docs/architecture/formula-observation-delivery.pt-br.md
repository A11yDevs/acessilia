# Entrega de observações de fórmulas (#639)

`formula-recognizer` possui um adaptador opcional de entrega para outcomes
**já retidos** de `math.recognize@1`. O padrão de
`RunPorts.formula_recognition_delivery` é `None`. O serviço não configura
esse port: execuções existentes mantêm o enriquecimento legado. A mudança
não habilita submissão durável nem altera configurações de observação ou
enforcement do contrato de saída.

Um port `FormulaRecognitionDelivery` fornecido explicitamente oferece dois
métodos síncronos, chamados na thread de execução do handler:

- `read(obligation_id)` retorna uma sequência de `RetainedOperationOutcome`
  sem consumi-los. Cada valor contém o `CallBinding` original e o mapping do
  outcome observado, além da tentativa HTTP e do vínculo ao plano somente
  quando retidos. O host responde pela autorização e pela origem dos dados.
- `deliver(observation)` recebe um `CorrelatedObservation` validado. Esse
  destino deve apenas expor os dados; não pode submeter trabalho, reconhecer
  consumo lógico, aplicar efeito ou atualizar workflow/progresso.

O adaptador exige que `RunPorts.operations` exponha o port de leitura
`lookup_call` do journal existente. Ele usa `deliver_operation_outcome`, que
usa `operation_call_binding` e `deliver_correlated_observation` para conferir
a operação original, a autoridade verificada e o selo do comando/contexto.
Não cria journal, identidade, submissão remota ou tentativa. O journal é
lido novamente no limite final de entrega.

O leitor do proprietário valida o outcome tipado e o payload/referência
LaTeX. Correlação ausente ou inconclusiva gera `CallCorrelationUnavailable`;
vínculos conflitantes geram `ObservationBindingMismatch`; contratos inválidos
geram `ObservationContractError`. Esses erros propagam sem executar o
enriquecimento legado nem autorizar outra operação.

Uma entrega válida, inclusive uma leitura vazia, retorna
`MethodResult(success=False, validated=False)` com mensagem de consumo
pendente. Ela não satisfaz obrigação, altera conteúdo de fórmula, atualiza
progresso/checkpoints nem classifica tentativa lógica. O executor existente
não foi estendido com uma nova política de consumo de observações; esse
adaptador isolado não ativa essa política.

Replays preservam a chamada/contexto original mesmo após revisão do manifest
ou substituição do plano. Um outcome repetido pode ser entregue novamente.
Resultados válidos diferentes da mesma chamada correlacionada também são
entregues como dados: #640 responde por decisões de replay/conflito, S1–S5,
compromisso autorizado, efeitos e progresso. O adaptador não valida novo
consumo contra o manifest atual. Se um item posterior ou o destino falhar,
observações anteriores podem já ter sido expostas; trata-se de entrega
somente de leitura, sem compromisso lógico atômico.

`tests/test_formula_recognition_delivery.py` exercita o handler planejado com
fixtures sintéticos de outcomes de #632 e o journal real existente do Core.
A evidência de reinício/replay recria o registry em processo preservando o
journal. Ela não qualifica persistência da Toolbox, execução de provider,
recuperação ponta a ponta, gates compartilhados nem habilitação padrão.
