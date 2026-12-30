# TinTin Mark 3 🐾

> **EXPERIMENTAL • Windows desktop companion • MIT-licensed source**
>
> This is a working research/development prototype, not a finished consumer assistant or a portable packaged installer. Local features are usable without an AI account. Provider voice, hardware audio, and cross-provider command routing have different capabilities and are not universally verified.

**Repository description:** Experimental Windows desktop companion with model-free study tools and optional local/native AI voice integrations.

TinTin is a small desktop assistant with an animated kitten, focus timers, a local checklist, and optional AI backends. Choose Companion only for a quiet model-free workflow, or deliberately connect a supported agent. This source release contains no accounts, credentials, private settings, logs, model weights, provider histories or personal documents.

## What it looks like

![TinTin dashboard coat choices from the actual approved renderer](docs/images/kitten-coats.png)

*Actual staged dashboard, offscreen demo: choose from 15 approved artwork coats and local kitten controls. The desktop kitten's physical appearance is not represented as a live screenshot.*

![Local Study checklist and running focus session](docs/images/study-focus.png)

*Actual staged local Study dashboard with sample tasks and a running focus timer; no account or model required.*

## Choose your agent

| Mode | What it provides | Important limit |
| --- | --- | --- |
| Companion only (default for new profiles) | Kitten, local checklist, focus/Pomodoro, manual controls | No AI model, API key, account or microphone needed |
| Codex (TinTin local voice) | Managed read-only native CLI text turns using TinTin's selected local audio; explicit completed-conversation handoff to Codex | May read accessible files. Handoff only after guarded completed/resumed TinTin session; TinTin pauses its writer. Actual native text + exact desktop thread handoff tested, physical foreground and voice not verified. |
| Codex native voice (terminal) | Owner Start opens a fresh owned native Codex CLI terminal with scoped persona; `/voice` or F8 is operated manually | Native provider mic state unknown to TinTin. No shared TinTin local-action dispatcher or automatic mic. Use `/voice stop` and `/quit` before switching. Scope instruction discourages file/tool use, not a guarantee of no file reads. Physical native TUI/voice untested. |
| Claude Code | Installed Claude Code's own voice and permission flow | Audio and data follow that provider's policy. Direct voice/typed provider windows do not have a verified shared TinTin action dispatcher. |
| OpenCode | Choose an available model from explicitly connected API providers, free catalog or compatible local servers | Account/API access and usage limits differ; model compatibility checks may use allowance. No automatic provider fallback. A provider or model that is not offered is not claimed supported. |

NVIDIA, Gemini, OpenRouter, OpenAI and Anthropic API connections are optional through OpenCode, as are Ollama and compatible servers. Mistral or DeepSeek models may appear if a connected provider actually lists them; there is no invented native DeepSeek/Mistral harness. Native Codex uses its own default model, separate from OpenCode selection. No API credentials are needed in Companion mode. A provider's subscription login is not interchangeable with an API key.

**Named-browser example (TinTin-managed local commands):** An explicit owner request such as “Open YouTube in Comet” uses one guarded launch of the verified standard machine-installed Comet executable with the fixed YouTube homepage. It does not substitute the isolated browser or run a generic shell command. If the registration is missing or inconsistent, it refuses rather than choosing another browser. TinTin reports that it asked Comet to open the page; actual physical browser/page loading was not verified. Other browser destinations and native-provider direct voice routes do not inherit this special-case guarantee.

## Quick start (source release)

Requirements: Windows x64, Python 3.13 (the verified local environment used 3.13.5), WebView2 runtime, Git for Windows if using OpenCode, and optional Node.js/npm plus installed provider CLIs. No proprietary or model binaries are bundled. These are source installation steps, not an unattended installer; a brand-new downloaded environment has not been independently physical-tested.

1. Extract/clone the source to any local folder you control. Do not copy private runtime files from another installation.
2. In that folder create a Python environment:

   ```powershell
   py -3.13 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-core.txt
   ```

   Versions record the verified environment; if a platform/build is unavailable, stop and resolve dependencies explicitly rather than bypassing safety pins. You may set `TINTIN_PYTHON` to an existing reviewed Python executable instead of creating another environment.
3. Device-off preflight:

   ```powershell
   .\run_tintin.cmd --check
   ```

4. Open `run_tintin.cmd`. New profile defaults to Companion only, audio off, no provider started. Right-click the dot and open Dashboard for the first-run guide. Walk through Models, Voice, Kitten, Study, Safety, Activity; skip now or choose not to show automatically, and reopen Setup guide any time. No account is created or connected by the guide.

![First dashboard setup guide](docs/images/setup-guide.png)

*Actual staged first-run setup window, rendered in the offscreen fixture with sample/default state.*

### Optional live audio and agents

Install only the optional dependencies and independently licensed exact model assets you want. The local audio path is explicitly gated and validates pinned DLLs/model hashes. Do not disable the checks or download arbitrary replacements to get around them.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt
.\run_tintin.cmd --live
```

`--live` is a deliberate user action; it enables the existing live route, not idle wake. End an active local call before changing audio engines. **Whisper (NVIDIA GPU) remains the initial local recognizer. Nemotron (local CPU) is an optional selectable recognizer only when its assets are present; full verification runs on start.** No fallback secretly changes the user's selection. Voz and voices also require their pinned assets. Configure external directories outside the repo with the environment variables below; no model is downloaded by TinTin itself.

| Variable | Purpose |
| --- | --- |
| `TINTIN_PYTHON` | Optional path to chosen Python executable |
| `TINTIN_AUDIO_VENV` | Explicit reviewed local audio environment; default is the project's `.venv` |
| `TINTIN_MODEL_HOME` | External local model root (default `~/TinTinModels`) |
| `TINTIN_WHISPER_DIR`, `TINTIN_ARU_DIR`, `TINTIN_KOKORO_DIR`, `TINTIN_LEGACY_PIPER_DIR` | Existing pinned local recognition / TTS asset folders |
| `TINTIN_VOZ_CLI_DIR`, `TINTIN_VOZ_WEIGHTS_DIR` | External pinned Voz CLI and model directories |
| `TINTIN_NEMOTRON_LAB` | External Nemotron root (default `~/TinTinModels/nemotron`); see [optional Nemotron setup](optional/NEMOTRON.md) |
| `TINTIN_OPENCODE_PROGRAM` | Optional installed OpenCode CLI path; provider sign-in and keys stay user-controlled |

Optional OpenCode users must install and sign in to their own compatible CLI, e.g. via its official instructions; the app does not fetch models, reuse unrelated credentials silently, or start a provider before explicit selection. Provider use may cost money. For native Codex and Claude install/authenticate their official CLI independently. Codex local voice requires an existing project path; native Codex voice opens a dedicated bundled companion workspace, not a user's arbitrary existing project. To end the native session use its own `/voice stop` then `/quit`. Do not assume it can manipulate local kitten/Study commands.

## Safety and privacy

- Companion tools and study countdown run locally. Local recognition/synthesis use the selected verified assets; model-provider text or native voice may leave the PC according to the selected route. Native code does not imply a guarantee of private audio or file access.
- Saved settings, Windows Credential Manager keys, logs and memory remain local and are intentionally excluded from source publication. No credentials in configuration templates. Do not publish a working runtime folder or its generated `talk/CLAUDE.md` (contains local paths).
- Review native provider permission prompts. TinTin-managed tools retain their existing approval guard; no guarantee is claimed that a native provider session uses these same controls. Private mode/document sharing restrictions are route-specific.
- No wake listener is activated in this build. The legacy preference cannot enable an unverified idle capture. Manual terminal or call activation is required. Simultaneous voice while TTS is playing, acoustic echo cancellation, continuous active microphone and zero-loss queue behavior are **not release-verified**.
- Do not give the app administrator rights or weaken sandbox, safety or audio verification to work around an installation error.

## Testing and known limitations

The existing local source build passed broad offline/regression and independent review, including headless Chromium and the actual localhost dashboard endpoint. Native Codex read-only CLI text smoke and exact desktop-thread handoff were separately verified. Nemotron has a small synthetic WAV smoke, not a physical speech accuracy guarantee. New native terminal routing and persona were independently evaluated using mocked/offscreen tests. No actual provider subscription/model use is required to run the clean offline suite.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m playwright install chromium
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PYTHONDONTWRITEBYTECODE = '1'
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests
```

The explicit Playwright browser install is optional for browser tests only; it is not part of app startup. `TINTIN_TEST_CHROMIUM` can point at an already installed headless executable. Test fixtures use synthetic local data; do not run them against a live app or real credentials. See `RELEASE_NOTES.md` for the precise clean candidate checks and exclusions.

Still experimental: physical owner acceptance of the clean dashboard, actual native Codex voice and foreground window, external native provider command execution, integrated live audio/selected Nemotron, full-duplex/AEC, and broad cross-harness compatibility remain unverified. A model-free companion and local focus timer do not imply calendar sync or a proven always-listening system. The first-dashboard-run wizard is implemented; there is no separate install-time desktop popup or self-updating installer.

## Updates and rollback

Keep your runtime/settings privately outside Git history and retain a backup before updating source. Never replace a live runtime folder wholesale from this repository. Stop TinTin before updating the exact source allowlist; do not remove personal settings, history or model assets. Reuse an existing Python/model setup if it already works. If optional Nemotron was selected and a rollback version does not support it, switch explicitly back to Whisper before restoring code. `SOURCE_MANIFEST.csv` records the reviewed source-only files and hashes (the manifest does not hash itself). Generated runtime data is excluded by a deny-by-default `.gitignore`.

## License and credits

TinTin-owned source contributions are MIT licensed: [LICENSE](LICENSE). Existing upstream notices are preserved in [THIRD_PARTY.md](THIRD_PARTY.md) and [kitten/LICENSE-pixelpets.txt](kitten/LICENSE-pixelpets.txt). The included renderer artwork is the reviewed approved variant; its original PixelPets-derived behaviour/coat attribution is preserved in the source files. Screenshots are actual offscreen dashboard renders with sample data, not a claim of physical/live acceptance. External dependencies, providers, voices, models and native runtimes are separately licensed; no binary/model redistribution is implied by the project's MIT license.
