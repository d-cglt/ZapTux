# ZapTux architecture

ZapTux is an experimental Linux desktop virtual TV built with Python, PySide6 and libmpv. The integrated application uses process-isolated playback; the separate OpenGL prototype is a development experiment, not the current backend. See [ROADMAP.md](ROADMAP.md) for outstanding work and verification.

## Components

| Component | Responsibility |
| --- | --- |
| Application and viewer (`app/`) | Coordinate selection, playback, window state, the channel banner and shutdown. |
| Channels (`channels/`) | Validate and navigate numbered channels; inactive channels are skipped. |
| Setup (`setup_ui/`) | Edit channels and settings, import or export channel lists, and save validated changes. |
| Playback (`mpv_handoff/`) | Run libmpv players in separate subprocesses and deliver video frames to Qt. |
| Virtual TV (`virtual_tv/`) | Discover and schedule local-folder and supported YouTube playlist or uploads sessions. |
| Packaging (`packaging/`) | Build and check the local AppImage and track distribution review. |

Qt owns the interface and event loop. There is no server, user account or database. JSON stores settings; virtual-TV sessions provide experimental scheduling without a separate service.

## Playback and sources

Direct files and streams are attempted with libmpv. Supported YouTube playlists and channel uploads, and local folders, use virtual-TV sessions; explicit YouTube live URLs are attempted directly. Folder discovery uses `ffprobe`; YouTube discovery uses `yt-dlp` and may require a JavaScript runtime. Importing an M3U channel list is not generic playlist playback. Generic local and remote playlist playback is not yet supported; HLS URLs are treated as streams.

Each playback attempt runs a libmpv core in its own subprocess. The worker renders software frames into shared memory; Qt paints the latest frame and its overlays. The default frame size is 1280 × 720; 1080p, 1440p and 2160p YouTube preferences use matching 16:9 render frames. Frames do not adapt to the display while playing. See [mpv_handoff/README.md](mpv_handoff/README.md) for IPC, resource limits and limitations.

During a channel change, the previous player remains active while the incoming player loads. After a loaded event and rendered frame, the backend coordinates mute and unmute before displaying the new player and retiring the old one. A failed or timed-out selection normally shows offline static and hiss when available; some transitions explicitly preserve the current player. Offline virtual channels periodically retry discovery. Shutdown and player retirement are asynchronous.

Process limits and cancellation reduce overlap, but do not guarantee cleanup of stuck processes or detached resolver descendants. Audible handoff timing, real network failures, sustained rendering performance and shutdown under stress need further verification. Source URLs may be exposed to extractors or external services; playback is not a security sandbox.

## Configuration and interface

Settings are saved as `settings.json` under Qt's per-user `AppConfigLocation` for ZapTux. Writes are validated and atomic; malformed or unreadable settings are not automatically overwritten and currently require manual repair or relocation. Session and discovery caches can contain URLs, local paths and titles in plaintext. See [app/README.md](app/README.md) for cache and session details.

The viewer supports fullscreen and windowed modes, a channel banner, volume and navigation controls. Setup edits a working copy and applies changes on save. Numeric channel entry is not implemented. See [README.md](README.md) for controls and supported sources.

## Development and distribution constraints

- Keep modules focused and document non-obvious decisions; address errors and warnings rather than concealing them.
- ZapTux's own code is MIT licensed; third-party components have separate terms.
- Review dependency versions, transitive components, notices and source obligations before distribution. The user-supplied logo's provenance and license also need verification.
- The local AppImage is host-derived, not a general Linux compatibility or distribution-compliance claim. See [packaging/BUILDING.txt](packaging/BUILDING.txt) and [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).

## Verification

Use unit tests for channels, configuration and scheduling; integration tests for handoff, failures, retries and shutdown; and graphical Linux tests for playback, sound, resizing, fullscreen and focus. Qt's offscreen backend cannot verify the OpenGL prototype or replace desktop testing. Clean-system installation, native display backends and production-grade cleanup remain open; see [ROADMAP.md](ROADMAP.md) for current results.
