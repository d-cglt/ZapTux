# Standalone setup dialog

Requires Python and PySide6. From the project root, a host with an existing `QApplication` can bind F12 to:

```python
from PySide6.QtWidgets import QDialog
from setup_ui import SetupDialog

dialog = SetupDialog(settings, parent=window, current_channel_number=current_channel_number)
if dialog.exec() == QDialog.DialogCode.Accepted:
    updated_settings = dialog.result_settings()
    # Remove and handle _channel_number_map before validating or persisting settings.
```

The optional keyword-only `current_channel_number` selects and scrolls to the matching channel when the dialog opens, including inactive channels. Omit it or pass `None` for no initial selection; an unmatched number also leaves nothing selected. This is a UI hint only, not a setting, and does not change `last_channel` or persist the selection.

The input is a plain dictionary. `channels` and `separators` default to empty lists. Each channel has a non-negative integer `number`, string `name`, `type` (`url`, `file`, `playlist`, or `directory`), and string `source`. Names and sources may be blank; a record with both blank is treated as an empty row. File and directory existence, URL syntax, and playability are not validated. Invalid settings, channel-list, separator-list or fullscreen types raise `TypeError`; malformed channel records or separator boundaries raise `ValueError`. Duplicate occupied channel numbers or a list that cannot fit the spreadsheet disable editing and Save instead of being silently overwritten.

## Spreadsheet

An empty list shows numbered rows 1–100; a channel's number is its row position. Edit the number of an occupied row to move it: a free destination moves it directly, while an occupied destination offers Insert, Swap positions, or Cancel. Insert shifts the intervening rows as in drag-and-drop; Swap exchanges the two positions. The moved channel is selected and brought into view. Empty rows' number cells are read-only. Existing numbers leave visible empty rows for gaps, and 100 blank rows are displayed after the last occupied row. Enter a name or source in an empty row to create a channel; clearing both removes it. A name-only or source-only row can be saved. Source edits infer `url` for HTTP(S) or other network locations, `directory` for an existing local directory, and otherwise `file`; clearing a source retains the previous type. Existing playlist types are retained until a nonblank source is edited. Inactive channels are struck out; Activate / Deactivate toggles selected occupied rows together. Insert creates an empty row at the first selected position and shifts all following channels down one number; it refuses to move a channel past 10,000. Delete removes selected empty rows and shifts later rows up. Selected occupied rows still require confirmation and are cleared without independently shifting rows; in a mixed selection, cancelling leaves all rows unchanged.

Drag selected rows over the top or bottom of a row to insert above or below, indicated by a line. With a single selected row, hover over the middle of a row to swap, indicated by a highlight; multiple-row drags use the top and bottom halves for insertion. Selected empty rows move too. Insert moves the selected rows together in their original order and shifts intervening rows; Swap exchanges two rows, including an empty one. Numbers follow the resulting positions. Drops on a selected row are rejected. Renumber compacts occupied rows within the range from the first to the last selected row, including unselected rows in that range, leaving other rows alone. With no selection it asks for confirmation before compacting the entire list from row 1.

The maximum occupied channel row is 10,000; displayed rows beyond that are not editable. Lists with numbers above this limit cannot be edited or saved in Setup, and imports or moves that would place an occupied row beyond it are rejected. Legacy channel 0 is placed in the first free positive row, or after the last occupied row if none is free; its number changes on save. A full 1–10,000 list plus channel 0 cannot fit.

Legacy separator boundaries are accepted but not displayed or converted into rows: gaps are the spreadsheet's spacing. Saving clears `separators`. Likewise, legacy `locked` values are cleared; there is no lock control or lock protection for row moves or renumbering. `auto_renumber` has no control or automatic behavior here and is saved as `false`. `active`, shuffle identity, offline history, and other channel fields travel with their channel when rows move; `locked` and `number` are updated as described above.

The Shuffle checkbox is editable for directory channels and supported YouTube channel or playlist URLs; it defaults to off. For other sources it is disabled, but a previously saved value is retained if the source or type changes. Each channel has a persistent opaque `shuffle_seed` string that survives edits, renumbering, and native list import/export. Legacy rows get a deterministic identity; newly created rows get a unique identity. Playback is responsible for interpreting these fields.

Drag one or more local folders from a file manager onto the table to add directory channels at the drop position. Folder names become channel names, and the order supplied by the file manager is preserved. The folders are references only; no files are moved. All entries must be existing local directories. Additions remain unsaved until Save and are subject to the 10,000-row limit.

The read-only Offline counter shows each channel's local offline count (zero for older records). Options provides an auto-deactivation threshold for the offline counter and `offline_check_interval_days` for checking offline channels every X days; zero disables the respective feature. The host is responsible for applying these settings and scheduling checks; the dialog does not perform them. Export list writes the current working list as versioned ZapTux JSON, excluding application settings and local offline history (`offline_count` and `offline_last_date`) for compatibility with older readers. Import list loads JSON from a local file or HTTP(S) URL and asks before replacing the list. Add from list loads JSON or M3U from a local file or HTTP(S) URL, targeting the first selected row or the row after the last occupied channel. It preserves gaps within the imported number span, fills the target span if empty, or inserts the span and shifts existing rows otherwise. Imported locks and separators are not retained. Relative M3U sources resolve against the playlist location (including the final URL after redirects). M3U metadata beyond channel names and sources is not preserved. Downloads are limited to 5 MiB and 30 seconds; loading can be canceled. Imported lists remain unsaved until Save.

## Host integration

For missing `borderless_windowed` and `import_shuffle`, the standalone dialog uses `true`; for missing `auto_remove_after` and `offline_check_interval_days`, it uses `3`. These are new-configuration defaults, not legacy defaults. Before passing an older settings dictionary to the dialog, hosts that want to preserve historical behavior must supply those missing values as `false`, `false`, `0`, and `0`, respectively. The integrated app's settings data layer performs this legacy normalization when loading existing settings.

On Save, `result_settings()` includes a transient `_channel_number_map` mapping each original channel number to its current number, or `None` if the original channel was deleted or replaced. It tracks original channel identity, not merely the contents of a numbered row. The integrated app removes this key before `Settings.from_dict` and persistence, uses it to follow the selected channel, and falls back to the first active channel with a nonblank source if the mapped selection is no longer playable. Hosts using the result must likewise remove this key before passing it to the strict settings data layer or persisting it. The dialog itself preserves `last_channel`; applying any selection fallback is the host's responsibility.

The dialog has no Start fullscreen checkbox and does not control fullscreen mode: the legacy `fullscreen` field, if supplied, is preserved unchanged on save, and if omitted remains absent. Options offers YouTube quality Auto, 144p, 240p, 360p, 480p, 720p, 1080p, 1440p, and 2160p, saved as `youtube_max_height` values `0`, `144`, `240`, `360`, `480`, `720`, `1080`, `1440`, and `2160` respectively. Missing or unrecognized values default to Auto. Playback prefers the closest reported resolution; changes apply on the next load.

Options offers a rendering-mode preference: Auto, Hardware, Software, or Software (low). Existing settings without a mode show Legacy, preserving their previous `render_resolution` (`auto`, `auto_session`, `720p`, `1080p`, `1440p`, or `2160p`) until a new mode is explicitly selected. The previous resolution is retained in the saved settings even after selection, but is no longer editable in Setup. The integrated app applies a saved mode on the next video load; a mode-only save does not reload the current player. The standalone dialog only returns the preference; other hosts must apply it themselves. Rendering is separate from YouTube source quality. The Playback diagnostics checkbox controls the saved diagnostics overlay preference; GUI-copy measurements are unavailable on the native path. See [app/README.md](../app/README.md) for mode, fallback and migration limitations.

Options offers aspect ratios `16:9` and `4:3`, defaulting to `16:9`; legacy `auto` and other unrecognized values fall back to `16:9` on save. Channel banner selects `banner_mode`: `auto` (Auto-hide, the default) or `always` (Always shown). The host is responsible for applying these settings.

Input is never mutated. `result_settings()` returns `None` until Save and after Cancel; otherwise it returns a fresh independent copy. Closing the window is cancellation. This module does not bind F12, restore viewing focus, persist settings, validate configuration files, or play sources. The host owns those responsibilities. About text is informational, not distribution compliance; consult the project's license and the actual dependencies' licenses and notices before distributing.

Run the headless interaction tests from the project root:

```sh
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s setup_ui -p 'test_*.py' -v
```
