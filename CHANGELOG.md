# Changelog

## 0.0.2 (beta)

### Replacement

The following changes are in the replacement for the privately released 0.0.2, not in the original release. The replacement passed a package check and Ubuntu Xvfb checks of playback, resizing and options persistence; physical-desktop testing and the artifact-specific audit remain incomplete. Its application runtime matches the previously user-tested Auto 30 FPS build, but Qt PrintSupport has been removed and mpv was compiled with Wayland, EGL and JPEG disabled. See [ROADMAP.md](ROADMAP.md) for its hash and verification status.

- For new configurations, enable borderless windowed mode and shuffle for newly imported folders and playlists, deactivate channels after three counted offline days, and check eligible active offline channels every three days while running. Deactivated channels require manual reactivation. Existing settings and legacy missing-field behavior are preserved.

- Add rendering-resolution caps and adaptive Auto modes, which can lower the render size when GUI throughput is below 95% of the source frame rate or 30 FPS, whichever is lower. This does not cap playback FPS. Auto can retry per video or retain its cap until restart. An optional overlay shows actual render dimensions, GUI FPS and its percentage of the reported source FPS; this is not physical presentation FPS.
- Fix discovery and YouTube session workers on the bundled Python 3.10 runtime.

### Original 0.0.2 release

The following notes and test results describe the original private release, not verification of the replacement.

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
