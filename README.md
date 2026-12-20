# ZapTux

ZapTux is a keyboard-driven virtual TV for Linux. Create a channel lineup from local files and folders, online streams, and supported YouTube playlists and channel uploads. See [CHANGELOG.md](CHANGELOG.md) for release notes and [ROADMAP.md](ROADMAP.md) for current status.

## 0.0.2 beta

Version 0.0.2 was released privately; this release metadata describes its replacement AppImage. The replacement passed a package check and Ubuntu Xvfb checks of playback, resizing and options persistence, but has not been tested on a physical desktop. Its application runtime matches the previously user-tested Auto 30 FPS build; the replacement removes Qt PrintSupport and uses mpv compiled with Wayland, EGL and JPEG disabled. Those packaging differences mean the earlier desktop result cannot be assumed to verify the replacement. Its dependency, source, license and privacy audit remains incomplete. See [ROADMAP.md](ROADMAP.md) for the artifact identity and outstanding checks.

The x86-64 AppImage bundles mpv/libmpv, yt-dlp and Streamlink; they do not need to be installed separately. Playback still depends on the source, network, drivers and system compatibility.

[packaging/BUILDING.txt](packaging/BUILDING.txt) describes the experimental Ubuntu 22.04 x86_64 baseline recipe and the host-derived builder; `build/` outputs and local review materials are not included in a fresh checkout. The previously released Ubuntu-baseline 0.0.2 build passed package checks in Ubuntu 22.04 and Fedora 45 containers, an offline Ubuntu VM playback and digital-audio test, and instrumented online playback checks on both systems. These checks do not establish compatibility on all installations: physical desktop and audible-audio behavior, native Wayland and broader Linux compatibility remain unverified. Input provenance and artifact-specific dependency, source, license and privacy review remain incomplete; see [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).

The current packaging recipe supplies yt-dlp, `yt-dlp-ejs` and Node; its yt-dlp wrapper selects the bundled Node, ignores yt-dlp configuration and disables remote component downloads. This policy applies to packaged launches, not source launches. The previously released 0.0.2 build passed an offline solver check and extracted a public YouTube watch page in both test containers. A test live race loaded video in both; these results do not verify the replacement artifact. Service restrictions and availability can still prevent playback.

## Run from source

Use a Linux graphical session with Python 3, PySide6, a libmpv build supporting software rendering and its yt-dlp hook, OpenGL, and working audio/video drivers. Install `yt-dlp` on `PATH` for YouTube sources and `ffprobe` for folder discovery; YouTube extraction may also need a supported JavaScript runtime and yt-dlp's supporting components. Optional background offline checks use the `mpv` executable. Exact minimum versions and clean-system installation have not been established; codecs and dependency availability depend on your distribution and libmpv build.

For the optional Streamlink candidate in direct YouTube `/live` playback, provide a compatible isolated Python package stage and its dependencies. `./scripts/launch.sh` discovers `build/streamlink-site` when it contains `streamlink`, unless `ZAPTUX_STREAMLINK_SITE` is explicitly set; set that variable to a compatible stage for direct `python3 app/main.py` launches. The worker uses the current Python interpreter and does not install dependencies. Streamlink 8.6.3 was tested in a local stage, which is not included in a fresh checkout. Without a usable stage or packaged runtime, the Streamlink candidate cannot run; direct mpv playback is still attempted. Third-party components have their own licensing and compatibility requirements.

From the project directory:

```sh
./scripts/launch.sh
# Alternatively:
python3 app/main.py
```

The app may choose XWayland automatically on KDE Wayland; explicit Qt platform selections are respected. To request XWayland explicitly, use `./scripts/launch-xwayland.sh`. A graphical session and suitable Qt platform plugin are required.

On a new configuration, borderless windowed mode and shuffle for newly imported folders and playlists are enabled. Channels are deactivated after three counted offline days, and eligible active offline channels are checked every three days while ZapTux runs; inactive channels must be reactivated manually. Either offline option can be disabled by setting it to zero. Existing saved settings are preserved, including historical defaults for fields absent from older settings files.

On an empty configuration, Setup opens automatically. Under Channels, enter a name and source in the desired numbered row, then save. Source type is inferred when edited: network URLs, existing local folders and other file paths are classified separately. You can also drag local folders into the table. F12 reopens Setup; changes take effect after a successful save. Inactive channels are skipped during navigation. See [app/README.md](app/README.md) for detailed behavior and [setup_ui/README.md](setup_ui/README.md) for list editing.

## Sources and channel lists

- **Files and streams:** local files and direct URLs are attempted through libmpv, including HTTP HLS streams. Supported containers, codecs and protocols depend on the installed build; a `.m3u8` HLS stream is not a generic channel playlist.
- **Folders:** existing local directories become experimental virtual-TV channels. Discovery is non-recursive and probes files with these extensions: `.mp4`, `.mkv`, `.webm`, `.avi`, `.mov`, `.m4v`, `.mpeg`, `.mpg`, `.ts`, `.m2ts`, `.ogv`, `.wmv` and `.flv`. A matching extension does not guarantee playback; files without video are excluded.
- **YouTube:** playlist URLs containing `list=` and supported channel homepages or `/videos` pages use virtual-TV scheduling of playlist entries or uploads. Explicit `/live` URLs are attempted directly.
- **Other online services:** URLs supported by yt-dlp can also be attempted through mpv; the user confirmed a Twitch live stream worked. Support varies by site, stream, installed tools and available formats; not every yt-dlp-supported source is guaranteed to work.
- **Channel-list import/export:** Setup exports and replaces lists using ZapTux's versioned JSON format. “Add from list” inserts channels from JSON or M3U, from a local file or HTTP(S) URL. This imports entries as separate channels; it is **not** generic M3U playlist playback as one channel. Other generic local/remote playlist playback is not supported.

Folder and YouTube sessions start at a random video and offset, retain their order while active, and can optionally shuffle. They advance while away and renew after three hours away; clean shutdown checkpoints sessions. Discovery and startup can be slow, and changes to a source may not be reflected immediately.

## Controls

| Key or action | Effect in the viewing window |
| --- | --- |
| Up / Down | Select next / previous active channel; the final selection loads after a one-second pause. |
| Digits | Show the entered number in the banner and select the channel 1 second after the last digit; invalid or inactive channels are ignored. |
| F2 | Select a random playable channel. |
| F12 | Open Setup. |
| F11 or Alt+Enter | Toggle fullscreen. Double-clicking the viewing area also toggles it. |
| Space | Toggle the channel banner between always shown and auto-hide. |
| Escape | Exit. The window hides while cleanup finishes. |
| Move mouse | Reveal the banner, with navigation, volume and menu controls. |

The banner slider controls ZapTux playback and offline noise, not system volume. Its setting is saved between sessions. Setup's YouTube quality preference applies on the next video load. Auto leaves selection to mpv; other choices prefer the nearest available reported resolution, which may be higher or lower. The preference affects source selection independently of render-frame size; the actual source may differ. The app enables dynamic physical-pixel sizing independently of that preference; see [ROADMAP.md](ROADMAP.md). In the 0.0.2 replacement, Setup's Rendering resolution option independently caps the physical render height at 720p, 1080p, 1440p or 2160p; Both Auto modes start at the viewing area's size and step down after each stable two-second interval below 95% of their FPS target, to a minimum 360p render-height cap. The target is the reported source FPS or 30 FPS, whichever is lower; playback itself is not capped. Auto (each video) retries at the viewing-area size for each new player; Auto (until restart) retains the reduced cap across videos and channels, then retries when the app restarts. Switching to another mode and back also resets the cap. Neither mode increases its cap automatically during a player session. If source FPS is unavailable or unstable, Auto waits rather than guessing. Changes apply after saving and may trade image detail for smoother playback. Higher-resolution software rendering can use substantially more resources.

The **Playback diagnostics** checkbox in Setup → Options shows the actual current render dimensions, GUI frame-copy FPS, the source FPS reported by mpv, and their ratio (capped at 100%). In Auto modes it also shows the separate Auto FPS target. An unavailable source rate is shown as `—`. Source FPS can be inaccurate for live or variable-frame-rate content; GUI copies are not necessarily unique or presented frames. Consequently, 100% is not a guarantee of smooth display. The overlay is off by default; its setting is saved between sessions.

## Beta limitations and data

- Failed or unavailable sources show offline static and noise when available, otherwise a dark status screen. Selected offline folder and YouTube virtual channels retry discovery periodically while the app runs. Direct YouTube `/live` URLs race mpv against Streamlink, if available, for up to five rounds, with a three-second delay after both fail and a 60-second timeout per round, including capacity waits. The previous channel stays active where possible; handoff errors are terminal. Other direct URLs and virtual-TV sources do not use this race. Some direct extractor sign-in failures also retry. Site restrictions and network failures can still prevent playback.
- Recovery from changed playlists and directories is experimental; equal-count YouTube changes can go unnoticed. Playback can lag the virtual schedule. Real-world cancellation, cleanup, audio handoff and sustained rendering performance need further verification; abrupt GUI termination or detached descendants can escape process cleanup.
- The video backend uses software rendering. The app enables dynamic resizing, debouncing changes to the viewing area's physical-pixel dimensions and scaling them down to at most 3840 per dimension and 3840 × 2160 pixels total. Each worker reserves about 31.6 MiB of backing storage before launch (about 94.9 MiB for three workers); allocation failure prevents that worker from starting. Desktop behavior, display fidelity and sustained performance remain unverified. Display backend, compositor and hardware differences can affect rendering, window controls and always-on-top behavior. The Qt offscreen platform is not a substitute for graphical playback testing.
- Settings are stored as `settings.json` under Qt's per-user `AppConfigLocation` for organization/application `ZapTux`. Invalid or unreadable settings are not automatically overwritten: back up and repair or move the file manually, then restart. Avoid concurrent writers.
- Private per-launch `audio-<pid>.log` files in Qt's ZapTux cache record playback channel numbers, failure categories and player events without source URLs or error text. They can reveal viewing activity and are not automatically deleted.
- Discovery and session caches live under Qt's per-user `CacheLocation` for ZapTux. They can contain media URLs, local paths and titles **in plaintext**, including sensitive URL parameters; avoid secrets in sources if this is unacceptable. Abrupt termination does not checkpoint sessions. Streamlink plugins can also store cache data, potentially including cookies or tokens; the behavior depends on the plugin and has not been fully audited. See [app/README.md](app/README.md) for app cache details and recovery.
- Decoded video frames use temporary file-backed storage. Depending on the system, frame data may reach persistent storage or swap; removing the temporary file is not secure erasure.
- The current worker enables libmpv TLS certificate verification. Self-signed or private-CA streams can fail unless the relevant certificate or CA is trusted; do not disable verification as a workaround. The packaged launcher selects one CA bundle for OpenSSL, Requests and mpv, preferring a usable OS bundle file over bundled certifi. Roots found only in hashed directories are not included: provide a combined bundle through `SSL_CERT_FILE` if they are needed. Nonempty `SSL_CERT_DIR` or `OPENSSL_CONF`, and nonempty Requests/cURL CA overrides that name a different file, cause the packaged launcher to refuse to start. Other TLS libraries may behave differently; the updated package and real online TLS behavior remain unverified. See [packaging/BUILDING.txt](packaging/BUILDING.txt).
- Compatibility varies across Linux distributions, display backends, drivers, codecs and third-party tool versions; supported minimum versions are not yet established.

## License and development

ZapTux's own code is MIT licensed; see [LICENSE](LICENSE). Third-party components have their own licenses. A license statement here is not distribution clearance: review the actual bundled dependencies, notices, source obligations and asset terms for each build before sharing it.

For component documentation and test commands, see [app/README.md](app/README.md), [virtual_tv/README.md](virtual_tv/README.md), and [ROADMAP.md](ROADMAP.md). The separate [rendering prototype](prototype/) and [isolation experiment](isolation/README.md) are development experiments, not the current app backend.
