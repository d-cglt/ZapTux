 # MVP roadmap

The MVP remains experimental. The current local build is `build/ZapTux-0.0.1-beta-logo-x86_64.AppImage`; earlier AppImages were removed. See [ARCHITECTURE.md](ARCHITECTURE.md), [app/README.md](app/README.md), and [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md) for technical details and limitations.

## 1. Playback foundation

- [x] Build and test a Qt-owned libmpv prototype.
- [x] Test the mpv yt-dlp hook with local fixtures and a YouTube live source.
- [x] Implement the experimental [process-per-player backend](mpv_handoff/README.md), including handoff, cancellation and timeouts.
- [x] Record distorted audio as resolved after a reboot; reopen if it recurs.
- [ ] Document supported dependency versions and verify installation on a clean Linux system.
- [ ] Test the prototype on native X11 with video and audio.
- [ ] Resolve prototype threading, callback and lifecycle risks before production.
- [ ] Verify resolver cleanup, network cancellation, audio handoff and shutdown under real failures. 
- [ ] Adapt the render surface to the video area's physical pixels and display scaling without interrupting playback. A running broadcast used a 3840 × 2160 frame buffer, and the user reported improved picture quality; sustained performance and physical-display fidelity remain unverified.
- [ ] Investigate YouTube startup time and verify any caching approach before implementation.
- [ ] Monitor direct YouTube live recovery and extractor failures. The user confirmed the previous-channel handoff now looks smooth; the underlying extractor failure remains unconfirmed.
- [ ] Establish production-ready teardown, resource-overlap bounds and failure handling.

## 2. Channels and persistence

- [x] Implement channel records, validation, navigation and startup fallback.
- [x] Implement validated, atomic JSON configuration and non-destructive error handling.
- [x] Add focused configuration and navigation tests.
- [ ] Check remaining navigation edge cases and consider in-app recovery for damaged configuration.

## 3. Viewing experience

- [x] Implement the viewing window, fullscreen, channel controls and banner; use the ZapTux title and logo.
- [x] Implement offline static and hiss, loading timeouts and asynchronous cleanup.
- [ ] Implement one-second numeric channel input, including keypad and invalid-number handling.
- [ ] Complete sanitized logging and verify responsiveness under real-world failures. The mpv handoff records source-free failure and lifecycle diagnostics; its 55-test suite passed on 2026-12-17. External extractor logs and status details remain separate privacy considerations.
- [ ] Add tests for numeric input, stale events, rapid switches, timeout and shutdown.

## 4. Setup and sources

- [x] Implement direct files and streams, virtual-TV sources and channel-list import.
- [x] Complete user-reported desktop checks for setup, editing, deletion and persistence.
- [ ] Complete remaining setup verification and distribution attribution.
- [ ] Verify recovery when local directory contents or YouTube playlists change during a session. Equal-count YouTube changes can still go undetected.
- [ ] Investigate the intermittent GOG uploads offline failure and verify recovery after channel updates.
- [ ] Implement generic local and remote playlist playback; test looping, invalid sources and retries.
- [ ] Verify playlist transitions and player resource release during handoff.

## 5. Verification and distribution

- [x] Complete user-reported desktop checks for resizing, static, playback, sound, switching, recovery, persistence, fullscreen, focus and shutdown.
- [x] Establish `CHANGELOG.md` and record meaningful changes and limitations.
- [x] Build and test reduced-runtime, LGPL-mode mpv and standard-theme AppImage candidates.
- [ ] Complete graphical automated verification. On 2026-12-16, offscreen suites passed for app (213, one skipped), setup (103), virtual TV (70), channels (17), mpv handoff (34), isolation (23), packaging (18), handoff lab (5) and timeline (6). The prototype suite ran 9 tests with 2 OpenGL failures under the unsupported offscreen backend; graphical verification remains open.
- [ ] Investigate the intermittent offline-static frame-change failure. The app suite and six isolated reruns passed, but the earlier two failures remain unexplained.
- [ ] Complete the README with verified installation, controls, configuration, source formats and limitations.
- [ ] Prepare the local 0.0.1 beta AppImage without publishing. The current logo build passed its host extract-and-run package check; broader compatibility is not established.
- [ ] Review remaining acceptance criteria and document any blockers.
- [ ] Before distribution, complete dependency, source and license review. The user reports that the static video was generated and the logo was adapted from SVG Repo; verify the icon's source and terms. See [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).
- [ ] Before sharing on GitHub, review the initial staged files and run a dedicated secret scanner; a limited local pattern scan found no matches in 109 text files.

## Deferred

- [ ] Consider configurable YouTube video filters, including missing metadata, changing results and discovery performance.

Virtual-TV scheduling and recovery remain experimental. See [app/README.md](app/README.md) for session and cache limitations.
