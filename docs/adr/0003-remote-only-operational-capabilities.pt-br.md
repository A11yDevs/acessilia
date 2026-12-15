# 0003. Capacidades operacionais rodam remotamente, sem fallbacks locais

Também disponível em **inglês (EUA)**: [English version](0003-remote-only-operational-capabilities.md)

- **Status:** Aceito
- **Data:** 2026-10-18
- **Componentes:** core, SDK, Toolbox
- **Issues:** [#150](https://github.com/A11yDevs/acessilia/issues/150), [#152](https://github.com/A11yDevs/acessilia/issues/152)
- **Esclarecida pela:** [ADR-0017](0017-operational-sdk-and-agentic-core.pt-br.md) (uma operação do SDK pode compor capacidades remotas; isso não muda a política `remote_only`, e o SDK continua sem rodar localmente nenhuma capacidade pesada)
- **Emendada pela:** [ADR-0028](0028-operational-execution-in-the-toolbox.pt-br.md) (o que "operacional" abrange)

## Contexto

Cinco pontos do core tentavam a Toolbox primeiro e depois caíam para uma
implementação local:

- exportação PDF/UA (pandoc + TeX Live);
- `media.inspect` (Pillow + PyMuPDF);
- divisão de PDF e renderização de página (PyMuPDF);
- os structurers de estrutura e de layout (PyMuPDF).

Cada ponto tinha a própria chave de ativação, a própria regra sobre quais
erros disparam o fallback e o próprio jeito de reportar falhas. Para sustentar
esses fallbacks, a imagem do core instala pandoc, TeX Live e a toolchain do
veraPDF. As cópias locais também divergiram: a inspeção de mídias do core não
consegue mais classificar páginas escaneadas, e o template PDF/UA do core
ignora o idioma pedido.

## Decisão

- **Capacidades operacionais rodam na Toolbox.** "Operacional" quer dizer
  tudo o que precisa de uma ferramenta externa, um modelo ou infraestrutura
  especializada: Pandoc, TeX Live, veraPDF, renderização com PyMuPDF,
  inspeção de mídias, Docling, MinerU, Nougat, modelos de IA.
- **A política de produção é `remote_only`.** O core não roda essas
  capacidades no próprio processo.
- **Sem fallbacks locais.** O core não acrescenta fallback local para uma
  capacidade operacional e não instala dependências pesadas só para oferecer
  um.
- **A indisponibilidade é explícita.** Quando uma capacidade está
  indisponível, o core faz a etapa falhar ou a degrada como decisão de negócio
  visível e documentada. Nos dois casos a causa é registrada (veja o
  [ADR-0006](0006-availability-and-failover.pt-br.md)). Ele nunca produz um
  resultado silenciosamente por outra implementação.
- **As chaves significam "executar ou pular".** As configurações
  `TOOLBOX_*_ENABLED` decidem se o core executa uma capacidade. Elas nunca
  escolhem uma implementação local.
- **Exceções exigem um ADR.** Um executor local ou offline precisa de um ADR
  com justificativa, escopo, responsável e critério de saída (veja o
  [processo de ADR](README.pt-br.md#processo)).
- **A docstruct não é afetada.** Algoritmos puros da docstruct chamados no
  próprio processo não são capacidades operacionais, então esta decisão não
  os cobre.

## Consequências

- A #150 remove os caminhos locais, uma capacidade por pull request, e depois
  tira pandoc, TeX Live e veraPDF/JRE do `infra/Dockerfile`. O tamanho da
  imagem é medido antes e depois.
- A #150 removeu um a um os executores locais que cobria; os últimos, os
  extratores locais de manifesto, saíram na
  [#176](https://github.com/A11yDevs/acessilia/pull/176), e o `pymupdf`
  virou uma dependência de desenvolvimento, usada pelos testes para gerar PDFs.
- **O desvio de áudio está encerrado
  ([acessilia-toolbox#73](https://github.com/A11yDevs/acessilia-toolbox/issues/73)):**
  o `libs/core/src/acessilia_core/export/exporters/audio_exporter.py` não
  sintetiza mais MP3 no próprio processo: delega à capacidade
  `audio.synthesize@1` da Toolbox pelo `ToolboxAudioClient` do SDK e baixa o
  artefato verificado. O `edge_tts` deixou as dependências de runtime do core,
  então toda capacidade operacional roda remotamente e o `remote_only` está
  completo (#643).
- **O renderizador local de PDF saiu.** Desde o
  [f424a75](https://github.com/A11yDevs/acessilia/commit/f424a75) ("PDF/UA is
  the only PDF"), todo PDF é renderizado pelo `document.export.pdf_ua`, e o
  `reportlab` saiu das dependências do core.
- **Verificação (#152):** o `tests/test_architecture_layers.py` falha se
  `backend/` ou `frontend/` importar uma biblioteca operacional (`fitz`,
  `PIL`, `cv2`, `docling`, `pypdf`, `docx`, `rapidocr`, `pypandoc`,
  `reportlab`, `edge_tts`).
  Ele não tem ofensores, então não mantém allowlist. Ele não verifica chamadas
  `subprocess`; pandoc, TeX Live e veraPDF já não estão na imagem.
