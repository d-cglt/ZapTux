# ZapTux architecture

ZapTux is an experimental Linux virtual TV built with Python, PySide6 and libmpv. Qt owns the interface and event loop; settings are stored as JSON, with no server or database. The integrated app uses process-isolated playback; the separate OpenGL prototype is not its backend. See [ROADMAP.md](ROADMAP.md) for unresolved work and verification.

## Components and playback

- `app/` coordinates the viewer, selection, playback and shutdown; `channels/` validates and navigates numbered channels; `setup_ui/` edits settings and channel lists.
- `mpv_handoff/` runs libmpv players in worker subprocesses, using shared frames for Qt painting or native X11 output. `virtual_tv/` discovers and schedules local folders and supported YouTube playlists or uploads. `packaging/` builds and reviews AppImage candidates.
- Files and streams are attempted directly; virtual-TV sources use discovery (`ffprobe` for folders, `yt-dlp` for YouTube). Importing an M3U channel list is not generic playlist playback, which is not yet supported; HLS URLs are streams.

During handoff the previous player stays active where possible until the incoming player is loaded and has rendered a frame or reached the native readiness heuristic; audio is coordinated before the old player is retired. Direct YouTube `/live` URL channels race direct mpv against Streamlink: the first candidate ready for handoff wins, the loser is retired, and handoff errors are terminal. Up to five rounds run, with three seconds between failed rounds and a 60-second timeout per round including capacity waits; at least three workers are required. Other direct URLs and virtual-TV sources do not use this race. Source launches can discover a local Streamlink stage; a new AppImage passed host package checks, but real desktop race playback remains unverified. See [app/README.md](app/README.md) for behavior and historical evidence.

Retirement and shutdown are asynchronous. Process limits, cancellation and exclusive worker reaping reduce overlap but do not guarantee cleanup after abrupt GUI death, of stuck processes or of detached resolver descendants. Playback is not a security sandbox; external tools and services can see source URLs. Network failures, audible handoff and cleanup under stress need further verification. The widget API defaults to fixed 1280 × 720 frames, while the app enables `VideoWidget(dynamic_resize=True)`: debounced physical-pixel sizes are bounded to 3840 per dimension and 3840 × 2160 pixels total, independently of YouTube quality. Fixed per-load overrides remain fixed. Before each worker launch, `posix_fallocate` reserves the entire maximum-sized shared mapping (about 31.6 MiB per worker, 94.9 MiB for three); failure prevents launch. Frame dimensions and pixels are synchronized for frame-copy rendering; native X11 renders into a separate child window. Desktop behavior, fidelity and sustained performance are unverified. See [mpv_handoff/README.md](mpv_handoff/README.md).

## Configuration and interface

Settings are validated and atomically saved under Qt's per-user `AppConfigLocation`; unreadable or malformed settings require manual repair or relocation rather than automatic overwrite. Setup edits a working copy and applies it on save. Session and discovery caches can contain URLs, local paths and titles in plaintext; [app/README.md](app/README.md) describes their limitations.

The viewer provides fullscreen, volume, navigation and a channel banner. Number keys, including the keypad, preview digits and select an active channel with a source one second after the last digit; invalid numbers do not select a channel. F2 selects a random playable channel. Desktop verification of these recent controls remains pending.

## Distribution and verification

ZapTux's code is MIT licensed; dependencies and assets have separate terms. The published 0.0.3 AppImage is not proof of broad Linux compatibility. The user confirmed video on one Fedora desktop, and an Ubuntu VM check showed changing native-X11 video pixels; Software and Software (low) remain incompletely tested on Ubuntu. Clean-system installation, native display backends, graphical behavior and production-grade cleanup remain open. A Streamlink-enabled candidate passed host package checks but has not been audited; exact-artifact dependency, source, notice, asset-rights and licensing obligations remain unresolved. See [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md) for historical candidate-specific evidence, not distribution clearance.
