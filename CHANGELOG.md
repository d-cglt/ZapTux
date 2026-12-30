# Changelog

## 0.0.4 (beta)

- Default new configurations to Hardware rendering and add a Diagnostics tab with channel-load timing and an F5 fresh channel reload.
- Keep volume-slider gestures from moving the window in windowed mode.
- Start new YouTube sessions from a random usable video among the first 16 entries, then prepare the program in the background.
- Check basic connectivity after terminal YouTube virtual-TV failures; the check is advisory and contacts a third-party endpoint.
- The user confirmed candidate video and audio, the windowed volume slider, F5 and normal close. Clean process shutdown, hardware decoding and broader compatibility remain unverified.
- Known limitations include unconfirmed YouTube playback failures, software-rendering issues and outstanding third-party source and notice review.

## 0.0.3 (beta)

Published as a public regular release, tag `0.0.3` at commit `1d0b622`, with AppImage asset `zaptux-0.0.3-linux-x86_64.appimage`.

- Add rendering modes: **Auto** attempts native X11 and can fall back to software during startup; **Hardware** requires native X11; **Software** and **Software (low)** use adaptive frame-copy rendering, with the latter capped at 720p. Changes apply to the next load.
- Improve native video window interaction and rounded corners. Hardware decoding is requested but not guaranteed. Changing always-on-top or borderless settings with native video restarts a source launch; AppImages require a manual restart.
- Improve compatibility between packaged native video and host graphics libraries, including a Fedora Mesa mismatch.
- Add adaptive render sizing and optional playback diagnostics; improve worker event handling and fix Python 3.10 discovery and YouTube session workers.
- For new configurations, default to borderless windows and shuffle for newly imported folders and playlists. Offline channels are periodically checked and can be deactivated after three counted offline days; reactivation is manual.
- Preserve legacy rendering settings. Back up settings before downgrading: older versions may not understand the new modes.

**Beta testing:** Software and Software (low) have not been fully tested on Ubuntu; feedback on playback, performance and stability is welcome. The user confirmed video on one Fedora desktop with the graphics-fix candidate; the Ubuntu VM check showed changing native-X11 video pixels. These checks do not establish compatibility across Linux systems, hardware decoding, online playback or audible handoff. See [ROADMAP.md](ROADMAP.md) for details.


## 0.0.2 (beta)

- Dynamically resize software rendering and independently select YouTube source quality.
- Improve direct YouTube live playback with an optional Streamlink fallback and preserve the previous channel while loading when possible.
- Bundle mpv, yt-dlp, Streamlink, Node and yt-dlp EJS in the x86-64 AppImage.
- Add numeric channel entry, random channel selection with F2 and persistent application volume.
- Replace the channel editor with numbered rows, gaps, drag-and-drop and renumbering; skip unfinished channels during playback.

## 0.0.1

The first ZapTux release lets you build your own virtual TV lineup on Linux.

### Highlights

- Create numbered channels from local videos, folders and online streams.
- Turn supported YouTube playlists and channel uploads into virtual TV channels.
- Watch in fullscreen or a resizable window, with a channel banner and volume control.
- Choose your preferred YouTube quality, up to 2160p when available.
- Enjoy smooth channel switching, with automatic retries for some temporary streaming failures.
- See and hear TV static when a channel is unavailable.
- Organize channels with drag-and-drop, and import or export channel lists.

### Good to know

- Availability and playback depend on the source, network and installed media support.
- Generic playlists as a single channel and numeric channel entry are not yet supported.
- High-resolution playback can require more system resources.
