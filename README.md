# TinTin Mark 3

> **BETA / EXPERIMENTAL** Windows desktop companion. MIT-licensed TinTin source; third-party dependencies and model assets have separate licenses.

TinTin combines an animated kitten, local focus timer and study checklist, and optional AI calls. It is an evolving developer prototype, not a production-ready assistant, installer, or guarantee of computer control. You can use Companion only without a model, API key, or microphone.

## Quick start (Windows)

**Want just the kitten and focus timer?** Use Companion only. No account, API key, model or microphone is needed.

1. Clone or download this repository and open PowerShell in its root folder.
2. Install Python 3.13 (the previously tested version is 3.13.5), Git if cloning, and Microsoft WebView2.
3. Create the local Python environment, install the core dependencies, and run the preflight:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-core.txt
.\run_tintin.cmd --check
.\run_tintin.cmd
```

4. In the first-run Setup guide, choose **Use without AI** or configure an installed agent. **Skip for now** leaves setup available from the dashboard. The fresh public profile defaults to Companion only.
5. Open **Kitten** to choose a coat, size and local actions; open **Study** to save a goal, checklist and focus/break timer. Use the dashboard's information menu to quit.

For voice, choose a harness below and follow the optional setup instructions. The default launcher is a device-off preview; voice testing requires a deliberate `--live` launch and **Start call**. This remains a source-only beta; a fresh installation is not physically verified.

## Choose a workflow

| Mode | Use it for | Requirements |
| --- | --- | --- |
| Companion only | Kitten, focus timer, checklist and local controls | Core installation only; no account or audio |
| OpenCode (recommended general-purpose agent) | AI-assisted tasks through the managed TinTin pipeline | Installed OpenCode, provider/model configuration, optional local voice dependencies |
| Native Claude Code | Provider's native conversation/voice | Installed Claude Code and its own authorised sign-in; supervised live beta |
| Native Codex | Provider's native conversation/voice | Installed compatible Codex CLI, selected local Git project, authorised sign-in; supervised live beta |

A provider subscription is not an API key. Configure accounts only through the supported provider sign-in or settings. Don't copy another user's credentials.

## How to use a call

1. Quit the preview, then start with `.\run_tintin.cmd --live` after configuring the appropriate harness. Use only one microphone application at a time.
2. On the dashboard select the configured agent and explicitly choose **Start call**. Managed OpenCode voice uses local recognition and synthesis; native Claude/Codex use their own voice services.
3. For Companion or Study actions, use their dashboard controls. Native voice does not yet have a validated bridge to these actions. Clicks on messages/tiles are not permission to open a microphone.
4. End the call deliberately; verify that the microphone indicator has stopped. If a native call fails to close or mute, stop voice directly in its owned provider terminal. See [known limitations](#current-beta-status-and-pending-work).

## Workflow diagram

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

These screenshots were refreshed on 1 January 2027 from the current dashboard HTML with synthetic local fixture data. The capture checked all 15 coat thumbnails and the sample focus countdown; it produced no external requests or JavaScript errors. No real account data or microphone was used. They show the UI, not proof of a physical voice call.

## Optional voice and provider setup (Windows)

Windows x64, Python 3.13, WebView2 and Git are the core requirements. Native Codex currently targets CLI 0.180.0 at the standard Windows installation path; other versions have not been verified. See Quick start above for the core installation.

You can set `TINTIN_PYTHON` to an existing reviewed Python environment. The portable launcher opens the app in device-off preview unless you deliberately pass `--live`. To try managed voice, install only the compatible audio/recognition dependencies you need, configure external pinned model assets, and run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt
.\run_tintin.cmd --live
```

Managed speech detection currently also needs the separately installed compatible `openwakeword` VAD package (the local tested version is 0.6.0), even when wake listening is off. Review that component and asset license before installation. No wake models are distributed here.

The selected audio runtime may be explicitly configured with `TINTIN_AUDIO_VENV`. `TINTIN_MODEL_HOME`, `TINTIN_WHISPER_DIR`, `TINTIN_ARU_DIR`, `TINTIN_KOKORO_DIR`, `TINTIN_LEGACY_PIPER_DIR`, `TINTIN_VOZ_CLI_DIR`, `TINTIN_VOZ_WEIGHTS_DIR`, and `TINTIN_NEMOTRON_LAB` refer to external assets. Configure only the assets you have lawfully obtained under their own licenses. There are no model weights, voice files, wake-word assets, DLLs, generated logs or provider histories in this repository. Windows SAPI is the default managed voice; Piper and Kokoro are optional separately installed components, not default bundled voices. Whisper CUDA is the initial local recognizer; see [optional Nemotron setup](optional/NEMOTRON.md) for the separately obtained CPU option.

For OpenCode, install its supported CLI separately and choose a model actually offered by your provider. Native CLI sign-ins, subscriptions and API usage may be subject to their own terms/charges. No credentials are needed in Companion-only mode. TinTin does not download the speech model artifacts or collect login secrets for publication.

## Current beta status and pending work

The first 1 January 2027 update refreshed documentation and screenshots; the subsequent source layout and naming cleanup preserves the existing workflow. Current source regression and physical acceptance remain incomplete.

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

### Source layout

- `tintin.py`: canonical application controller and launcher entry point; `listener.py` owns the native Claude call adapter.
- `audio/`: local speech recognition, text-to-speech, device routing and pinned audio/native status helpers. Model weights remain external.
- `agent/`, `coders/`, `kitten/`: existing desktop/browser tooling, provider CLI adapters and kitten renderer.
- `tests/`: isolated and fixture-driven regression tests; not required for normal companion use.
- `jarvis.py` and the two root audio pin helpers are tiny backwards-compatible import aliases for older launchers, not separate implementations. Existing settings, credential targets, work directories and IPC identifiers are not migrated with this source reorganisation.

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

TinTin-owned contributions are [MIT](LICENSE). Credit to **JOhnsonKC201 / PixelPets** for the original MIT-licensed kitten behaviour, palettes and animation ideas on which TinTin's renderer builds, and **Saad Kamal and Opensky contributors** for MIT-licensed command phrases adapted from [Opensky](https://github.com/saadkamal/opensky). See the [complete third-party notices](THIRD_PARTY.md) and [PixelPets artwork license](kitten/LICENSE-pixelpets.txt). Windows voices are provided by the OS. Optional voice models (Piper, Kokoro, ASR and wake models), provider software and dependencies have their own terms; e.g. the optional phonemizer dependency is GPL-3.0. MIT does not grant rights to separately licensed models or software. Obtain assets yourself from lawful sources and review their applicable licenses before use. This repository distributes source only, not those external assets.
