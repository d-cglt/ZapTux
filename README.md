# ZapTux

ZapTux is an experimental, keyboard-driven virtual TV for Linux. The **0.0.1 beta** is an early, incomplete MVP: playback, platform compatibility, installation and resource cleanup still need broader verification. Source availability and performance can vary. See [ROADMAP.md](ROADMAP.md) for outstanding work and [CHANGELOG.md](CHANGELOG.md) for beta notes and development history.

## Local AppImage candidate

See [packaging/BUILDING.txt](packaging/BUILDING.txt) for the host-derived AppImage build recipe. Build outputs and local review materials under `build/` are excluded from Git; a fresh checkout does not include them. The current local x86-64 candidate passed package checks; earlier candidates played YouTube uploads, live and playlist sources with sound on the development machine running Fedora 45 KDE. The project owner considers this a beta candidate, while the dependency notice and corresponding-source review remains incomplete; see [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md). No legal compliance determination is claimed. Fedora 45 is the proposed first target, not a general Linux compatibility claim. Earlier candidates failed on Ubuntu 22.04 and Alpine; clean desktop launch and Setup persistence remain unverified.

## Run from source

Use a Linux graphical session with Python 3, PySide6, libmpv, OpenGL and working audio/video drivers installed. Install `yt-dlp` on `PATH` for YouTube sources and `ffprobe` for folder discovery; YouTube extraction may also need a supported JavaScript runtime and yt-dlp's supporting components. Optional background offline checks use the `mpv` executable. Exact minimum versions and clean-system installation have not been established; dependency availability and codecs depend on your distribution and libmpv build.

From the project directory:

```sh
./scripts/launch.sh
# Alternatively:
python3 app/main.py
```

The app may choose XWayland automatically on KDE Wayland; explicit Qt platform selections are respected. To request XWayland explicitly, use `./scripts/launch-xwayland.sh`. A graphical session and suitable Qt platform plugin are required.

On an empty configuration, Setup opens automatically. Under Channels, insert a channel, enter a unique number, name and source, then save. Source type is inferred when edited: network URLs, existing local folders and other file paths are classified separately. You can also drag local folders into the table. F12 reopens Setup; changes take effect after a successful save. Inactive channels are skipped during navigation. See [app/README.md](app/README.md) for detailed behavior and [setup_ui/README.md](setup_ui/README.md) for list editing.

## Sources and channel lists

- **Files and streams:** local files and direct URLs are attempted through libmpv, including HTTP HLS streams. Supported containers, codecs and protocols depend on the installed build; a `.m3u8` HLS stream is not a generic channel playlist.
- **Folders:** existing local directories become experimental virtual-TV channels. Discovery is non-recursive and probes files with these extensions: `.mp4`, `.mkv`, `.webm`, `.avi`, `.mov`, `.m4v`, `.mpeg`, `.mpg`, `.ts`, `.m2ts`, `.ogv`, `.wmv` and `.flv`. A matching extension does not guarantee playback; files without video are excluded.
- **YouTube:** playlist URLs containing `list=` and supported channel homepages or `/videos` pages use experimental virtual-TV scheduling of playlist entries or uploads. Explicit `/live` URLs are attempted directly. Site availability, authentication, DRM, extraction changes and installed tools can prevent playback.
- **Channel-list import/export:** Setup exports and replaces lists using ZapTux's versioned JSON format. “Add from list” inserts channels from JSON or M3U, from a local file or HTTP(S) URL. This imports entries as separate channels; it is **not** generic M3U playlist playback as one channel. Other generic local/remote playlist playback is not supported.

Folder and YouTube sessions start at a random video and offset, retain their order while active, and can optionally shuffle. They advance while away and renew after three hours away; clean shutdown checkpoints sessions. Discovery and startup can be slow, and changes to a source may not be reflected immediately.

## Controls

| Key or action | Effect in the viewing window |
| --- | --- |
| Up / Down | Select next / previous active channel; the final selection loads after a one-second pause. |
| F12 | Open Setup. |
| F11 or Alt+Enter | Toggle fullscreen. Double-clicking the viewing area also toggles it. |
| Space | Toggle the channel banner between always shown and auto-hide. |
| Escape | Exit. The window hides while cleanup finishes. |
| Move mouse | Reveal the banner, with navigation, volume and menu controls. |

Numeric channel entry is not implemented. Volume starts at 100% each launch; the banner slider affects ZapTux playback and offline noise, not system volume. Setup's YouTube quality preference applies on the next video load. Auto leaves selection to mpv; other choices prefer the nearest available reported resolution, which may be higher or lower. For 1080p, 1440p and 2160p preferences, the render frame matches the requested height; other choices use the default 720p frame. The actual source may differ, and rendering at higher resolutions can use substantially more resources. The frame does not adapt to window or display size.

## Beta limitations and data

- Failed or unavailable sources show offline static and noise when available, otherwise a dark status screen. Selected offline folder and YouTube virtual channels retry discovery periodically while the app runs. Direct URL loads that report an extractor sign-in hint retry up to five times, three seconds apart, while keeping the previous player when possible; after exhaustion they show Offline. Recovery from changed playlists and directories is experimental; equal-count YouTube changes can go unnoticed. Playback can lag the virtual schedule, and real-world network cancellation, resource cleanup, audio handoff and sustained rendering performance need further verification.
- The current video backend uses software frames at 1280 × 720 by default. Display backend, compositor and hardware differences can affect rendering, window controls and always-on-top behavior. The Qt offscreen platform is not a substitute for graphical playback testing.
- Settings are stored as `settings.json` under Qt's per-user `AppConfigLocation` for organization/application `ZapTux`. Invalid or unreadable settings are not automatically overwritten: back up and repair or move the file manually, then restart. Avoid concurrent writers.
- Private per-launch `audio-<pid>.log` files in Qt's ZapTux cache record playback channel numbers, failure categories and player events without source URLs or error text. They can reveal viewing activity and are not automatically deleted.
- Discovery and session caches live under Qt's per-user `CacheLocation` for ZapTux. They can contain media URLs, local paths and titles **in plaintext**, including sensitive URL parameters; avoid secrets in sources if this is unacceptable. Abrupt termination does not checkpoint sessions. See [app/README.md](app/README.md) for cache details and recovery.
- No complete clean-system installation, native X11/Wayland acceptance, or AppImage distribution and third-party license compliance is claimed. This beta is not a production-ready release.

## License and development

ZapTux's own code is MIT licensed; see [LICENSE](LICENSE). Third-party dependencies have separate licenses and distribution requirements; consult [ARCHITECTURE.md](ARCHITECTURE.md#development-and-distribution-constraints). The setup About information is preliminary, not a distribution compliance review.

For component documentation and test commands, see [app/README.md](app/README.md), [virtual_tv/README.md](virtual_tv/README.md), and [ROADMAP.md](ROADMAP.md). The separate [rendering prototype](prototype/) and [isolation experiment](isolation/README.md) are development experiments, not the current app backend.
