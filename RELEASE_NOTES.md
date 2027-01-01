# Release notes - Mark 3 experimental beta (2026-12-30)

This is a reviewed source-only export of the current experimental Mark 3, not an installer or a physical deployment. The existing working desktop copy remains untouched. Native Codex startup uses the current owned-terminal F8 path with `--no-daemon`, exact prompt checks, read-only CLI mode and explicit call start. The earlier failed prompt matching was corrected to handle the CLI's braille display decoration. A local call observed capture and render session activity, listening/speaking transitions and closure; the latest native mute/hang-up, output quality, interruption and arbitrary project behavior remain unverified. Keep native voice under supervision. In particular, if cleanup is unconfirmed or the mic remains active, verify the terminal and OS microphone indicator and close the owned session manually. Do not claim successful cleanup from the tile alone.

The Windows built-in voice is the current default for managed calls. Piper, Kokoro and other model weights are not bundled, and the project's MIT license does not apply to separately licensed voice/model assets. Native provider voice bypasses TinTin's local speech and command pipeline. Local Study and kitten actions remain available through local controls; native persona/action integration, full-duplex echo cancellation, continuous wake listening, and expanded Study planning remain pending.

The portable release keeps its source launcher, documented external model paths, guarded explicit Comet/YouTube route, license/credit files and reviewed sample-data images. Private integration handovers, progress logs, local test artifacts, session/account data, personal paths, model binaries and discarded prototypes are excluded. This beta is not a guarantee of working voice or provider setup on a new Windows machine.

## Verification

The prior local Mark 3 work reported targeted offline checks and known previous test failures. An observed native-call state log supports capture/render activity, not a claim of spoken task or mute acceptance. Only the exact public candidate's completed tests should be treated as release evidence (see below). No live accounts, microphone, speaker or desktop provider process were started for publication.

Savepoint preflight: current Python sources parse and `run_tintin.cmd --check` passes, with no application, audio, or provider started. The previous narrow candidate is superseded by this current-source snapshot. Current focused offline integration checks are separate from physical acceptance. Some older dashboard and route fixtures still describe the earlier manual-native UI; reconciliation and full regression are pending. The obsolete manual-native test has been superseded by the current native F8 integration test; the earlier version remains in Git history.

Current focused offline test run: more than 150 checks progressed without reported failures, but the run stalled before completion and was stopped; overall suite status INCOMPLETE. Fresh managed speech setup additionally requires separately installed openwakeword VAD (local version 0.6.0); fresh-install acceptance is pending. This commit is an experimental source savepoint, not a fully validated release.

## 2027-01-01 documentation refresh

No production code, test, dependency, licence or provider setting was changed. The public source already includes the portable adaptations and the native F8 integration test. The README now separates Companion-only quick start, harness selection, explicit live calls and the remaining beta limitations, and credits PixelPets and Opensky. Three screenshots were regenerated from the exact published dashboard HTML using synthetic, intercepted local fixture data: setup guide, 15 coat thumbnails, and a sample 23-minute focus countdown. Capture completed with no external requests or JavaScript errors. Real microphone, speaker, provider, fresh installation and full source regression were not tested by this documentation update.

## Source layout and naming cleanup (experimental)

The canonical controller is now `tintin.py`. Local speech/device modules live in `audio/`; public tests remain grouped under `tests/`. Backwards-compatible root entry aliases preserve older launchers. Right-click, accessibility, call errors and user-facing helper labels use TinTin; genuine legacy migration labels and persistent identifiers remain intact. Three kitten source previews change only title/accessibility/legend text, not their scripts, artwork or licences; integrity pins are updated accordingly. No provider settings, credential IDs, model assets, audio safety gates or dashboard workflow are migrated. Physical device and live provider tests remain pending.

Verification of this isolated public source candidate: the exact source manifest/index and canonical launcher preflight passed. With the documented external audio environment selected, targeted mocked/offscreen regressions returned **335 passed, 3 failed, 3 deselected**. The three failures reproduced unchanged on the preceding public source commit:

- tests/test_bubble.py::test_companion_only_tile_expands_but_cannot_start_call
- tests/test_clean_release.py::test_existing_migration_preserves_harness_and_preferences
- tests/test_clean_release.py::test_native_terminal_pending_route_actual_hub_no_provider_or_mic

The excluded tests start child UI/helper processes; live devices, full regression, fresh install and real provider calls were not exercised. These pre-existing fixture/behavior discrepancies remain open, not hidden or weakened. The portable Nemotron regression requires the explicitly configured audio environment when using a non-project virtual environment and passed after configuration.
