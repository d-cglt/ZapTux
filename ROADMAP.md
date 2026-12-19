# Roadmap

Version **0.0.1 is published** in the private GitHub repository. **0.0.2 is in preparation**; the published AppImage predates recent changes. A local 0.0.2 beta AppImage passed host FUSE and extract-and-run package checks; clean-system validation and distribution clearance remain open. For implementation and historical observations, see [app/README.md](app/README.md), [mpv_handoff/README.md](mpv_handoff/README.md) and [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).

## Playback and reliability

- [ ] Verify the direct YouTube `/live` race on a real desktop, including audio handoff, cancellation, retries, timeout and shutdown. Direct yt-dlp extraction has encountered bot verification; Streamlink extracted and delivered bytes in isolated checks, and source-launch logs showed race wins. Watch URLs do not use the race; one reported channel recovered, another was unavailable on YouTube. A non-YouTube stream timed out and also failed in mpv and VLC; its current working URL remains unknown.
- [ ] Establish production-ready worker teardown, bounded overlap and failure handling, including resolver cleanup, network cancellation, abrupt GUI death and detached descendants. Investigate earlier intermittent process-inspection failures.
- [ ] Investigate the intermittent offline-static frame-change test failure; later passes do not explain earlier failures. Expand coverage for stale events, rapid switches and shutdown, and complete sanitized logging without exposing extractor details or source URLs.
- [ ] Investigate YouTube startup latency and validate any caching approach before implementation. Adapt rendering to physical display pixels and scaling without interrupting playback; sustained performance and display fidelity remain unverified.
- [ ] Test the separate OpenGL prototype on native X11 with video and audio, and resolve its threading, callback and lifecycle risks before production. Offscreen OpenGL failures do not constitute graphical verification.

## Channels, setup and sources

- [ ] Investigate the unexplained channel 1→2 switch and reproduce and fix the deferred offline-then-live Setup observation that can deactivate and switch a recovered channel. Check remaining navigation edge cases and consider in-app recovery for damaged configuration.
- [ ] Verify numeric and keypad selection, F2 random selection, channel deletion/moves, and Setup's drag insertion, swap indicators and edited-number moves on the desktop. The previously reported `SetupDialog.result_settings` diagnostic no longer reproduces; its cause is unknown.
- [ ] Verify recovery when local folders or YouTube playlists change, including equal-count playlist changes that can go undetected. Investigate intermittent GOG uploads offline failures and recovery after updates.
- [ ] Implement generic local and remote playlist playback; test looping, invalid sources, retries, transitions and resource release. Virtual-TV scheduling and recovery remain experimental; see [app/README.md](app/README.md) for session and cache limitations.
- [ ] Consider configurable YouTube video filters, missing metadata, changing results and discovery performance.

## Verification and release preparation

- [ ] Run targeted automated tests and broader regression checks on the release candidate; investigate intermittent failures rather than treating later passes as explanations. Complete graphical verification of playback, audio, resizing, fullscreen, focus, setup, recovery and shutdown under real failures. Prior user desktop checks and offscreen suites are historical evidence, not verification of the current candidate.
- [ ] Document supported dependency versions and verify installation and playback on a clean Linux system, including native display backends. Verify the eventual AppImage's package checks and compatibility on isolated hosts; earlier host FUSE and extract-and-run checks apply to an older candidate.
- [ ] Complete the README with verified installation, controls, configuration, source formats and limitations; review remaining acceptance criteria.
- [ ] Before distribution, inventory and audit the exact artifact, including Streamlink's resolved and transitive dependencies, native libraries and AppImage runtime. Verify licenses, bundled notices, corresponding sources, patches, build inputs, GPL/LGPL replacement and relinking obligations, and codec patent considerations; obtain qualified advice where needed. Verify the static asset's origin and the logo's source and terms. Existing candidate-specific evidence and unresolved FDK/GPL and other licensing concerns are in [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md); it is not clearance.
- [ ] Before distributing the candidate, complete artifact privacy review. The working-tree scan found five synthetic test fixtures. The 0.0.2 artifact contains build-account paths in mpv runtime configuration and many untriaged third-party scanner matches; inspected high-priority matches were not confirmed personal credentials. A neutral-prefix mpv rebuild did not complete. See [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).
