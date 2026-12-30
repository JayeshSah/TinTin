# TinTin Mark 3

> **BETA / EXPERIMENTAL** Windows desktop companion. MIT-licensed TinTin source; third-party dependencies and model assets have separate licenses.

TinTin combines an animated kitten, local focus timer and study checklist, and optional AI calls. It is an evolving developer prototype, not a production-ready assistant, installer, or guarantee of computer control. You can use Companion only without a model, API key, or microphone.

## Current workflow

1. Start TinTin in preview mode. Open the dashboard and Setup Guide, select a harness, and configure only the account and audio settings you need. The public fresh profile starts in Companion only; OpenCode is the recommended general-purpose harness after choosing to connect a model. The kitten can be enabled and customized independently. Setup may be skipped and reopened.
2. Install/sign in to the selected provider's own CLI or connect a model supported by OpenCode. A provider subscription is not an interchangeable API key. Never copy another user's settings or keys.
3. For an explicit voice test, start with `--live` and select **Start Call**. Use only one microphone application at a time. Native Claude Code and native Codex use their own voice services; OpenCode uses TinTin's selected local speech recognition and synthesis.
4. Local kitten and Study controls work without a provider. Native provider voice does not yet have a validated bridge to those actions. Use the dashboard controls, not a promise from the model.
5. End/close the call deliberately and check the microphone indicator, particularly during experimental native voice testing. Stop the application before changing source or audio assets.

```mermaid
flowchart TD
  A[Launch TinTin: preview, mic off] --> B[Dashboard and Setup Guide]
  B --> C{Choose harness}
  C --> D[Companion only]
  D --> E[Kitten + local Study timer/checklist]
  C --> F[OpenCode + chosen model]
  C --> G[Claude Code subscription]
  C --> H[Codex native voice + local Git project]
  F --> I[Explicit start call]
  I --> J[Local STT: Whisper / optional Voz or Nemotron]
  J --> K[Validated local commands or selected agent]
  K --> L[Windows TTS default / optional local voices]
  G --> M[Explicit start: provider CLI voice]
  H --> N[Explicit start: owned Codex terminal + native F8]
  M --> O[Provider handles speech and replies]
  N --> O
  L --> P[End call]
  O --> P
  P --> Q[Verify microphone stopped; return to idle]
```

The native paths do not use Piper or Whisper. Direct speech and typed provider commands do not pass through TinTin's local action dispatcher. The current native F8 launch is experimental, not a validated general computer-use bridge.

## What it looks like

![Kitten coat preview](docs/images/kitten-coats.png)

![Setup guide](docs/images/setup-guide.png)

![Study checklist and focus timer](docs/images/study-focus.png)

These are previously captured synthetic-data dashboard previews; exact appearance may differ in this beta. No personal account data or live microphone is shown. The kitten uses approved artwork and supports local customization and interaction.

## Run the source (Windows)

Requirements: Windows x64, Python 3.13 (the verified environment used 3.13.5), WebView2, Git, and optional provider-specific runtimes. Native Codex currently targets CLI 0.180.0 at the standard Windows installation path; other versions have not been verified. This is a source-only beta; a fresh installation is not physically verified.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-core.txt
.\run_tintin.cmd --check
.\run_tintin.cmd
```

You can set `TINTIN_PYTHON` to an existing reviewed Python environment. The portable launcher opens the app in device-off preview unless you deliberately pass `--live`. To try managed voice, install only the compatible audio/recognition dependencies you need, configure external pinned model assets, and run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt
.\run_tintin.cmd --live
```

Managed speech detection currently also needs the separately installed compatible `openwakeword` VAD package (the local tested version is 0.6.0), even when wake listening is off. Review that component and asset license before installation. No wake models are distributed here.

The selected audio runtime may be explicitly configured with `TINTIN_AUDIO_VENV`. `TINTIN_MODEL_HOME`, `TINTIN_WHISPER_DIR`, `TINTIN_ARU_DIR`, `TINTIN_KOKORO_DIR`, `TINTIN_LEGACY_PIPER_DIR`, `TINTIN_VOZ_CLI_DIR`, `TINTIN_VOZ_WEIGHTS_DIR`, and `TINTIN_NEMOTRON_LAB` refer to external assets. Configure only the assets you have lawfully obtained under their own licenses. There are no model weights, voice files, wake-word assets, DLLs, generated logs or provider histories in this repository. Windows SAPI is the default managed voice; Piper and Kokoro are optional separately installed components, not default bundled voices. Whisper CUDA is the initial local recognizer; see [optional Nemotron setup](optional/NEMOTRON.md) for the separately obtained CPU option.

For OpenCode, install its supported CLI separately and choose a model actually offered by your provider. Native CLI sign-ins, subscriptions and API usage may be subject to their own terms/charges. No credentials are needed in Companion-only mode. TinTin does not download the speech model artifacts or collect login secrets for publication.

## Current beta status and pending work

| Feature | Status |
| --- | --- |
| Local kitten and study controls | Implemented; prior offline interaction/timer tests passed. Physical behavior can vary. |
| Setup and harness selection | Implemented; physical fresh-install acceptance remains pending. |
| OpenCode managed call | Existing local pipeline. Broad real-world provider/model, microphone, latency and interruption tests remain pending. |
| Claude Code native voice | Existing provider CLI route. Final live mute/hang-up test and exact target validation pending. |
| Codex native voice | Local test observed F8, capture/render sessions, listening/speaking states and closure. Automatic native voice, current mute and cleanup behavior, CLI compatibility and spoken task execution are NOT fully verified. |
| Companion-only microphone | Not implemented; this mode uses local UI controls. |
| Native provider TinTin persona and companion/Study actions | Planned; no verified common native local-action bridge. |
| Wake-word, talk-over and queue/cancellation | Idle wake is not validated; interruption heuristics are experimental and may miss instructions or hear speaker echo. No claim of full duplex/AEC or zero-loss delivery. |
| Study planning | Local focus timer/checklist implemented; calendar sync, expanded planning and scheduling are future work. |
| Additional harnesses | DeepSeek Harness and additional native integrations are future work, not supported options in this release. |

**Important:** use native Codex/Claude voice only for supervised beta testing. Keep the provider terminal visible; if mute/hang-up is not confirmed or the mic indicator remains active, stop voice in that terminal and close the owned session manually. Do not rely on the call tile alone for microphone privacy. Do not grant administrator privileges or weaken provider/OS safeguards. The task queue and native cleanup are not production reliability guarantees. Known source-test gaps are recorded in [release notes](RELEASE_NOTES.md).

### Development workflow

Reproduce the exact issue in the existing working Mark 3, record a small acceptance checklist, keep the patch focused, run isolated offline tests, and have an independent reviewer challenge the result. Physical microphone/provider behavior requires an explicit owner test. Preserve working routes, do not claim untested functionality, and publish only reviewed source and notices. No user settings, handover files, temporary artifacts or secrets belong in Git.

```mermaid
flowchart LR
  A[Reported issue] --> B[Reproduce and narrow cause]
  B --> C[Minimal change in working source]
  C --> D[Offline regression + independent review]
  D --> E{Pass?}
  E -- No --> B
  E -- Yes --> F[Owner live test if needed]
  F --> G[Document limits and check public inventory]
  G --> H[Source-only beta release]
```

## Privacy, updates and rollback

Runtime settings, local logs, memories, browser profiles, API keys, generated provider instructions and private handovers are excluded by an allowlist. Keep them out of source control. Native provider audio/text is subject to that provider's policy. Local approval controls only govern operations routed through TinTin, not arbitrary native-provider actions. Stop TinTin before updating, retain a rollback and do not overwrite existing working settings/model assets. `SOURCE_MANIFEST.csv` records the release inventory and exact hashes.

## License and credits

TinTin-owned contributions are [MIT](LICENSE). Existing [third-party notices](THIRD_PARTY.md) and [PixelPets artwork license](kitten/LICENSE-pixelpets.txt) are preserved. Windows voices are provided by the OS. Optional voice models (Piper, Kokoro, ASR and wake models), provider software and dependencies have their own terms; e.g. the optional phonemizer dependency is GPL-3.0. MIT does not grant rights to separately licensed models or software. Obtain assets yourself from lawful sources and review their applicable licenses before use. This repository distributes source only, not those external assets.
