# 0045. Piper speaks the documents; edge-tts is a secondary provider, off by default

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](0045-text-to-speech-provider.pt-br.md)

- **Status:** Accepted
- **Date:** 2026-12-25
- **Components:** core, SDK, Toolbox
- **Issues:** [#643](https://github.com/A11yDevs/acessilia/issues/643),
  [#818](https://github.com/A11yDevs/acessilia/issues/818),
  [acessilia-toolbox#73](https://github.com/A11yDevs/acessilia-toolbox/issues/73)

## Context

`audio.synthesize@1` has two providers. `edge-tts` was the default because it
kept parity with the exporter that the core used to run. It sends the text of
the document to Microsoft, and the application neither tells the user so nor
has an option of its own to turn the MP3 off. `piper-tts` runs on the server,
but answered only WAV, while the core delivers MP3. A voice exists in one
provider only, and the core always asked for a Microsoft voice.

## Decision

1. `piper-tts` is the default provider of `audio.synthesize`.
2. `edge-tts` is a secondary provider. The Toolbox must not serve it unless the
   operator of the deployment turns it on (`TOOLBOX_EDGE_TTS_ENABLED=true`).
3. Nothing switches from Piper to `edge-tts` by itself. When Piper fails, the
   job reports that the MP3 is missing ([ADR-0006](0006-availability-and-failover.md)).
4. Using `edge-tts` takes two explicit choices: turning it on in the Toolbox and
   selecting it in the core (`TOOLBOX_AUDIO_PROVIDER`). Who makes them must first
   tell the users that the text goes to Microsoft.
5. The core names a voice only when the deployment sets `TTS_VOICE`. Otherwise
   the default voice of the provider applies.

## Consequences

- By default no text leaves the server to become audio.
- The voice of the MP3 changes, from Francisca (Microsoft) to Faber (Piper).
- Piper speaks one document at a time, and the wait counts in the 300-second
  timeout. On a 4-core machine, 12 minutes of audio took 25 seconds; the time on
  the project's server is not measured.
- An automatic switch, or a notice in the interface, would need a new decision.
- **Verified by** `tests/test_audio_export.py` and `tests/test_audio_exporter_voice.py`
  here, and by `tests/unit/test_provider_registry.py` in the Toolbox.
