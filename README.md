# ZapTux

ZapTux is a keyboard-driven virtual TV for Linux. Create a channel lineup from local files and folders, online streams, and supported YouTube playlists and channel uploads. See [CHANGELOG.md](CHANGELOG.md) for release notes and [ROADMAP.md](ROADMAP.md) for current status.

## 0.0.4 beta

The 0.0.4 beta is being prepared for release; its [versioned AppImage](https://github.com/d-cglt/ZapTux/releases/download/0.0.4/zaptux-0.0.4-linux-x86_64.appimage) will be available when published. Until then, see the [0.0.3 release](https://github.com/d-cglt/ZapTux/releases/tag/0.0.3).

```sh
chmod +x zaptux-0.0.4-linux-x86_64.appimage
./zaptux-0.0.4-linux-x86_64.appimage
```

The AppImage bundles mpv/libmpv, yt-dlp and Streamlink; they do not need to be installed separately. Playback still depends on the source, network, drivers and system compatibility.

For the 0.0.4 candidate, the user confirmed video and audio, the windowed volume slider, F5 and normal close. These checks do not establish hardware decoding, clean process shutdown or broader compatibility. Third-party source and notice review remains outstanding. See [ROADMAP.md](ROADMAP.md) for the scope of testing and [packaging/BUILDING.txt](packaging/BUILDING.txt) for build instructions.

## Run from source

Use a Linux graphical session with Python 3, PySide6, a libmpv build supporting software rendering and its yt-dlp hook, OpenGL, and working audio/video drivers. Install `yt-dlp` on `PATH` for YouTube sources and `ffprobe` for folder discovery; YouTube extraction may also need a supported JavaScript runtime and yt-dlp's supporting components. Optional background offline checks use the `mpv` executable. Exact minimum versions and clean-system installation have not been established; codecs and dependency availability depend on your distribution and libmpv build.

For the optional Streamlink candidate in direct YouTube `/live` playback, provide a compatible isolated Python package stage and its dependencies. `./scripts/launch.sh` discovers `build/streamlink-site` when it contains `streamlink`, unless `ZAPTUX_STREAMLINK_SITE` is explicitly set; set that variable to a compatible stage for direct `python3 app/main.py` launches. The worker uses the current Python interpreter and does not install dependencies. Streamlink 8.6.3 was tested in a local stage, which is not included in a fresh checkout. Without a usable stage or packaged runtime, the Streamlink candidate cannot run; direct mpv playback is still attempted. Third-party components have their own licensing and compatibility requirements.

From the project directory:

```sh
./scripts/launch.sh
# Legacy configurations: request the experimental native renderer:
./scripts/launch-hw.sh
# Alternatively:
python3 app/main.py
```

**0.0.3 beta testing:** Software and Software (low) rendering have not been fully tested on Ubuntu; feedback on playback, performance and stability is welcome. The Ubuntu VM check showed changing video pixels using native X11, not those software modes. An earlier 0.0.3 AppImage candidate failed native playback on one Fedora host; the user confirmed video with the newer graphics-fix candidate there. Broader packaged graphics compatibility remains under investigation.

In 0.0.4, Setup → Options → Rendering offers **Hardware**, **Software**, and **Software (low)**; new configurations default to Hardware. Previously saved Auto continues to run until Setup is saved; Setup selects Hardware by default for it, or you can select a software mode before saving. The released 0.0.3 AppImage does not include these selector changes. Saved Auto tries native X11/XWayland on Qt XCB and uses software on other Qt platforms; on XCB it retries with software for native host/overlay or native child-window creation failures and pre-ready native load errors. This is bounded, not a general recovery mechanism: other initialization errors, hangs, later runtime failures and handoff failures are not automatically retried. Hardware requires XCB and reports failures rather than falling back. Software uses per-video adaptive sizing; Software (low) also caps render height at 720p. Saving a mode change alone does not reload the current player: the choice is captured on the next video load, including channel changes and both live-race candidates.

Existing settings without `render_mode` retain legacy behavior and Setup displays **Legacy (keep previous resolution)**. Their saved `render_resolution` and session-cap behavior remain in effect until an explicit mode is selected; an already-saved explicit `software` cannot be distinguished from an earlier automatic migration. In legacy mode, `./scripts/launch.sh` requests the older worker-side X11/EGL renderer, which reads frames back to CPU memory; clean EGL initialization failure falls back to software, but hangs and later failures do not. `ZAPTUX_GL_WORKER=0 ./scripts/launch.sh` requests software in legacy mode, and direct `python3 app/main.py` defaults to software there. `./scripts/launch-hw.sh` requests the native path for legacy settings; explicit Setup modes take precedence. `ZAPTUX_HWDEC=no` disables hardware decoding on the older EGL path. These source settings may not be accepted by older versions: back up `settings.json` before downgrading, and do not assume older versions understand or preserve the new mode or its behavior.

Native mpv output avoids ZapTux's CPU video-frame readback and requests copy-back hardware decoding, but OpenGL output does not guarantee hardware decoding. A separate full-surface X11 overlay routes pointer gestures and HUD controls to the app; a press on an inactive host requests activation, while movement does not. The overlay remains in use if playback later switches to software. Borderless native video uses a binary rounded clip, not the antialiased edge used for Qt-composited content; the separate overlay is not clipped. A failed runtime clip update is logged and can leave the previous shape until a successful refresh. Virtual pointer-injection results are inconclusive; real pointer routing, activation, stacking, fullscreen, online streams and audible handoff need desktop testing. Native readiness is a playback-progress heuristic, not proof of a presented frame; GUI-copy FPS and adaptive rendering measurements are unavailable on this path. Saving a changed always-on-top or borderless setting with a native host causes a source-launched app to clean up and restart, interrupting playback; startup preferences apply and session restoration is best effort. An AppImage invocation requests a manual restart instead.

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
| F5 | Immediately request a stop of current playback, then reload the selected channel fresh once. |
| F12 | Open Setup. |
| F11 or Alt+Enter | Toggle fullscreen. Double-clicking the viewing area also toggles it. |
| Space | Toggle the channel banner between always shown and auto-hide. |
| Escape | Exit. The window hides while cleanup finishes. |
| Move mouse | Reveal the banner, with navigation, volume and menu controls. |

The banner slider controls ZapTux playback and offline noise, not system volume. Its setting is saved between sessions. Setup's YouTube quality preference applies on the next video load. Auto leaves selection to mpv; other choices prefer the nearest available reported resolution, which may be higher or lower. The preference affects source selection independently of render-frame size; the actual source may differ. Render sizing is independent of that preference. Explicit software modes adapt per video, reducing render height after stable two-second intervals below 95% of the lesser of source FPS and 30 FPS, down to 360p; Software (low) starts no higher than 720p. They wait for valid buffering and stable source-FPS observations rather than guessing, and do not increase the cap during a player session. Playback FPS itself is not capped. Legacy configurations retain their saved fixed 720p–2160p cap or per-video/session Auto sizing; session Auto retains its reduced cap until restart or a mode reset. Higher-resolution software rendering can use substantially more resources. See [ROADMAP.md](ROADMAP.md) for the existing buffering IPC risk.

In 0.0.4, the **Playback diagnostics** checkbox in Setup → Diagnostics shows the actual current render dimensions, GUI frame-copy FPS, the source FPS reported by mpv, and their ratio (capped at 100%). It also reports mpv's current video decoder as `SW`, `HW` with the selected method, or `—` when unavailable. This is separate from the rendering backend; the diagnostics display itself does not change decoder selection. In Auto modes it also shows the separate Auto FPS target. An unavailable source rate is shown as `—`. Source FPS can be inaccurate for live or variable-frame-rate content; GUI copies are not necessarily unique or presented frames. Consequently, 100% is not a guarantee of smooth display. The overlay is off by default; its setting is saved between sessions. Unlike smooth channel switches, F5 immediately requests a stop of current playback, then starts a one-shot fresh load of the selected channel, discarding its in-memory virtual-TV session; other sessions remain and normal background playlist preparation continues. Worker retirement is asynchronous; the user confirmed F5 on the candidate, but desktop silence and broader behavior remain unverified. Session changes are checkpointed on clean shutdown, so an abrupt exit may restore an older snapshot. The tab also shows a live, read-only log of the latest 200 channel-load events in memory for this process; applicable staged timings include YouTube channel resolution, initial page and metadata, plus playback handoff and repeated attempts. Outcomes are broad categories without source URLs or extractor error details; overlapping stages cannot be summed, and not every load has every stage. The existing per-launch file log remains separate. These Diagnostics changes are not in the released 0.0.3 AppImage.

After a terminal YouTube virtual-TV failure, 0.0.4 may run an internet-only TCP probe and show `internet=confirmed` or `internet=inconclusive` in Setup → Diagnostics. It connects to Cloudflare's `1.1.1.1:443`, disclosing the client IP to that endpoint; it sends no request to the channel. A failed probe does not prove that the internet is down, and a successful connection does not establish YouTube or playback availability. This is separate from the existing direct-URL failure diagnostic, which can also make an HTTP request to the source. Real-network verification of the new YouTube probe remains pending.

## Beta limitations and data

- Failed or unavailable sources show offline static and noise when available, otherwise a dark status screen. Selected offline folder and YouTube virtual channels retry discovery periodically while the app runs. Direct YouTube `/live` URLs race mpv against Streamlink, if available, for up to five rounds, with a three-second delay after both fail and a 60-second timeout per round, including capacity waits. The previous channel stays active where possible; handoff errors are terminal. Other direct URLs and virtual-TV sources do not use this race. Some direct extractor sign-in failures also retry. Site restrictions and network failures can still prevent playback.
- Recovery from changed playlists and directories is experimental; equal-count YouTube changes can go unnoticed. Playback can lag the virtual schedule. Real-world cancellation, cleanup, audio handoff and sustained rendering performance need further verification; abrupt GUI termination or detached descendants can escape process cleanup.
- The software and legacy EGL frame-copy paths use dynamic resizing, debouncing changes to the viewing area's physical-pixel dimensions and scaling them down to at most 3840 per dimension and 3840 × 2160 pixels total. Each worker reserves about 31.6 MiB of backing storage before launch (about 94.9 MiB for three workers); allocation failure prevents that worker from starting. Desktop behavior, display fidelity and sustained performance remain unverified. Display backend, compositor and hardware differences can affect rendering, window controls and always-on-top behavior. The Qt offscreen platform is not a substitute for graphical playback testing.
- Settings are stored as `settings.json` under Qt's per-user `AppConfigLocation` for organization/application `ZapTux`. Invalid or unreadable settings are not automatically overwritten: back up and repair or move the file manually, then restart. Avoid concurrent writers.
- Per-launch `audio-<pid>.log` files and discovery/session caches are stored under Qt's per-user `CacheLocation` for ZapTux. In 0.0.4, channel-load result entries record channel number, trigger, status and elapsed time without source URLs or extractor error details; this describes those entries, not the entire log. Logs also include player events; caches can contain media URLs, URL parameters, local paths and titles in plaintext. Streamlink plugins may store additional cache data, including cookies or tokens. Decoded video frames use temporary file-backed storage. See [app/README.md](app/README.md) for cache details and recovery.
- The current worker enables libmpv TLS certificate verification. Self-signed or private-CA streams can fail unless the relevant certificate or CA is trusted; do not disable verification as a workaround. The packaged launcher selects one CA bundle for OpenSSL, Requests and mpv, preferring a usable OS bundle file over bundled certifi. Roots found only in hashed directories are not included: provide a combined bundle through `SSL_CERT_FILE` if they are needed. Nonempty `SSL_CERT_DIR` or `OPENSSL_CONF`, and nonempty Requests/cURL CA overrides that name a different file, cause the packaged launcher to refuse to start. Other TLS libraries may behave differently; the updated package and real online TLS behavior remain unverified. See [packaging/BUILDING.txt](packaging/BUILDING.txt).
- Compatibility varies across Linux distributions, display backends, drivers, codecs and third-party tool versions; supported minimum versions are not yet established.

## License and development

ZapTux's own code is MIT licensed; see [LICENSE](LICENSE). Third-party components have their own licenses. A license statement here is not distribution clearance: review the actual bundled dependencies, notices, source obligations and asset terms for each build before sharing it.

The 0.0.3 AppImage includes mpv 0.36.0 and its license notices. Its [upstream source](https://github.com/mpv-player/mpv/tree/v0.36.0), ZapTux's [0.0.3 build recipe](https://github.com/d-cglt/ZapTux/blob/0.0.3/packaging/build-ubuntu-2204.sh), and [input hashes](https://github.com/d-cglt/ZapTux/blob/0.0.3/packaging/ubuntu-2204-inputs.sha256) are available online. The broader corresponding-source and dependency review remains open; see [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).

For component documentation and test commands, see [app/README.md](app/README.md), [virtual_tv/README.md](virtual_tv/README.md), and [ROADMAP.md](ROADMAP.md). The separate [rendering prototype](prototype/) and [isolation experiment](isolation/README.md) are development experiments, not the current app backend.
