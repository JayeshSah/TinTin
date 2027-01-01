# Optional Nemotron CPU recognizer assets (not bundled)

The source wrapper `audio/nemotron_local.py` exposes Nemotron only when expected external local assets are present. It verifies the pinned adapter digest and file presence/sizes for display, then validates the archive/model/runtime binary inventory and SHA-256 on actual selected recognizer load. No model is downloaded or automatically selected. Pinned assets can disappear or be corrupted; change to Whisper explicitly if unavailable.

Set `TINTIN_NEMOTRON_LAB` to an external directory if you already have the exact compatible CPU runtime and model. The default is `~/TinTinModels/nemotron`. The expected structure is:

```text
nemotron/
  voice-ab-nemotron/nemotron_adapter.py
  nemotron-speech-streaming-en-0.6b.q8_0.gguf
  nemo-speech-0.4.0-windows-x86_64-cpu.zip
  runtime/nemo-speech-0.4.0-windows-x86_64-cpu/bin/...
```

The exact project-owned adapter source is provided in this directory (`nemotron_adapter.py`), SHA-256 `a80af19d976e392eb73af5a756e6ff58e61fd08eafa498a0d0ddab5b35325944`. Copy that source unchanged into the external `voice-ab-nemotron/` directory. The pinned Windows CPU runtime archive SHA-256 is `4b63d229e79ac286db87f9363e319eba04054011c8b6b03db7efbfcaf2634918`; model SHA-256 is `d9a01898d2a611c8764e23a1c2f45e70bbd5a425dc4de93692ac951dd603812d`. Obtain compatible assets only from their actual official source following their own licenses. Runtime/model binaries are independently licensed and intentionally excluded from this MIT source package. No redistribution rights are asserted or automatic download provided. Physical owner speech recognition remains unverified.
