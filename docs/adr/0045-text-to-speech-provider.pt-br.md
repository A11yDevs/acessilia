# 0045. O Piper fala os documentos; o edge-tts é um provedor secundário, desligado por padrão

Você também pode ler esta documentação em **inglês**: [English](0045-text-to-speech-provider.md)

- **Status:** Aceita
- **Data:** 2026-12-25
- **Componentes:** core, SDK, Toolbox
- **Issues:** [#643](https://github.com/A11yDevs/acessilia/issues/643),
  [#818](https://github.com/A11yDevs/acessilia/issues/818),
  [acessilia-toolbox#73](https://github.com/A11yDevs/acessilia-toolbox/issues/73)

## Contexto

`audio.synthesize@1` tem dois provedores. O `edge-tts` era o padrão porque
mantinha paridade com o exportador que o core executava. Ele envia o texto do
documento à Microsoft, e a aplicação não avisa o usuário disso nem tem uma opção
própria para desligar o MP3. O `piper-tts` roda no servidor, mas respondia só
WAV, enquanto o core entrega MP3. Uma voz existe em um único provedor, e o core
sempre pedia uma voz da Microsoft.

## Decisão

1. O `piper-tts` é o provedor padrão de `audio.synthesize`.
2. O `edge-tts` é um provedor secundário. A Toolbox não deve servi-lo, a menos
   que o operador da implantação o ligue (`TOOLBOX_EDGE_TTS_ENABLED=true`).
3. Nada troca o Piper pelo `edge-tts` por conta própria. Quando o Piper falha, o
   job informa que o MP3 ficou faltando ([ADR-0006](0006-availability-and-failover.pt-br.md)).
4. Usar o `edge-tts` exige duas escolhas explícitas: ligá-lo na Toolbox e
   selecioná-lo no core (`TOOLBOX_AUDIO_PROVIDER`). Quem as faz deve antes avisar
   os usuários de que o texto vai à Microsoft.
5. O core só nomeia uma voz quando a implantação define `TTS_VOICE`. Sem isso,
   vale a voz padrão do provedor.

## Consequências

- Por padrão, nenhum texto sai do servidor para virar áudio.
- A voz do MP3 muda, de Francisca (Microsoft) para Faber (Piper).
- O Piper fala um documento por vez, e a espera conta no limite de 300 segundos.
  Em uma máquina de 4 núcleos, 12 minutos de áudio levaram 25 segundos; o tempo
  no servidor do projeto não foi medido.
- Uma troca automática, ou um aviso na interface, exigiria uma nova decisão.
- **Verificado por** `tests/test_audio_export.py` e `tests/test_audio_exporter_voice.py`
  aqui, e por `tests/unit/test_provider_registry.py` na Toolbox.
