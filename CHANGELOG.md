# Changelog

## 0.0.1 beta — in preparation

ZapTux is an experimental Linux virtual TV. A local AppImage candidate is available; nothing has been published.

### Added

- Numbered channels with setup, editing, import/export and persistent settings.
- Playback of local files and direct streams, plus experimental virtual-TV sessions for local folders, YouTube playlists and supported channel uploads.
- Fullscreen and borderless viewing, channel navigation, a configurable banner and volume control.
- Optional YouTube source-resolution preferences with fallback, applied on the next video load; higher preferences use render frames up to 2160p.
- Offline static and hiss, automatic retry for offline virtual channels, and experimental recovery when sources change.
- Process-isolated playback with frame-gated channel handoff and asynchronous cleanup.
- A local AppImage build and the user-supplied retro TV logo for the application window.

### Improved

- Borderless window dragging, resizing, rounded corners and fullscreen transitions.
- Session restoration, YouTube discovery and same-channel transitions.
- Channel setup with drag-and-drop, separators, locked numbers and activation controls.
- Playback failure handling, loading timeouts and audio handoffs, including bounded retries for extractor sign-in hints.

### Known limitations

- Numeric channel entry and generic playlist playback are not implemented.
- Virtual-TV recovery, source changes, cancellation, cleanup and rendering performance need further verification. Equal-count YouTube playlist changes may be missed.
- Configuration repair is manual. Discovery and session caches may contain source URLs, local paths and titles in plaintext.
- Supported dependency versions and clean-system compatibility are not established. Distribution review, including the logo's license, remains open.

See [README.md](README.md), [app/README.md](app/README.md) and [ROADMAP.md](ROADMAP.md) for usage, limitations and remaining work.
