# Changelog

## 0.0.2 (beta)

- Enable dynamic software-rendering resize in the app, debounced to the viewing area's physical pixels and bounded to 3840 per dimension and 3840 × 2160 pixels total. YouTube quality affects source selection independently of frame size. The widget API retains its fixed default and fixed per-load overrides. Each worker reserves about 31.6 MiB of frame storage before launch (about 94.9 MiB for three); reservation can fail. Desktop behavior, fidelity and sustained performance are unverified.

- Race direct mpv and an optional isolated Streamlink candidate for direct YouTube `/live` URLs only, preserving the previous channel during loading where possible. Retry up to five rounds; handoff errors are terminal. The source launcher can detect a local Streamlink stage; see [README.md](README.md) for dependencies and limitations. Real desktop playback remains unverified.
- Bundle mpv, yt-dlp, Streamlink, Node and the yt-dlp EJS components in the x86-64 AppImage. Ubuntu 22.04 and Fedora 45 container checks and an offline Ubuntu VM playback and digital-audio test passed; broader desktop compatibility remains unverified. Artifact-specific dependency, source, license and privacy review remains incomplete; see [packaging/SOURCE-REVIEW.md](packaging/SOURCE-REVIEW.md).

- Select channels with numeric keys and see the entered number in the banner; selection occurs after a one-second pause. F2 chooses a random channel. Application volume is remembered between sessions.

- Replace the channel editor with numbered spreadsheet rows, explicit gaps, drag-and-drop insert or swap, and selected-range or whole-list renumbering. Edit a channel number to move it to a free row or choose insertion or swapping at an occupied row. Insert an empty row to shift later channels down, or delete an empty row to shift them back up.
- Skip unfinished channels without a source during playback; preserve the selected channel when rows move. Saving Setup removes legacy separators and locks.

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
