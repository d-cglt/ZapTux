# Channel data layer

Data support for F12 setup. The [integrated application](../app/README.md) connects this layer to setup and playback. Import `Channel`, `Settings`, `ValidationError`, `ConfigStore`, and `ConfigError` from `channels`. The caller supplies the path; the integrated app uses `settings.json` under Qt's `AppConfigLocation` for ZapTux.

```python
from channels import Channel, Settings, ConfigStore

store = ConfigStore('/path/to/config.json')
settings = store.load()  # defaults if absent
updated = Settings(settings.fullscreen, settings.last_channel,
                   (*settings.channels, Channel(12, 'News', 'url', 'https://example.com/live')),
                   settings.separators)
store.save(updated)
```

The top-level `banner_mode` is `"auto"` (the default) or `"always"`. The top-level `aspect_ratio` defaults to `"16:9"` and also accepts `"4:3"`. Older files may omit either setting; a persisted legacy `"auto"` aspect ratio is normalized to `"16:9"` on load and saved as such on the next save. For compatibility, constructing `Settings(aspect_ratio="auto")` directly remains supported, but loading it normalizes the value. These settings are stored and validated here; this layer does not implement display behavior.

The legacy top-level `auto_renumber` is a boolean, defaulting to `false` when absent from older files. The data layer stores it but does not renumber channels. The current setup spreadsheet has no automatic-renumber option and saves it as `false`; its Renumber action is manual.

The top-level `volume` is an integer from 0 to 100, defaulting to 100 for older settings. The application restores and saves it independently of system volume.

The top-level `render_resolution` is `"auto"` (the default, resets per player), `"auto_session"` (retains the cap until restart), `"720p"`, `"1080p"`, `"1440p"`, or `"2160p"`. Older files may omit it. In legacy mode it selects adaptive dynamic sizing or an aspect-preserving render-height cap, independently of YouTube source quality. New settings default to `render_mode: "auto"`; existing files without that field load as `null` (legacy behavior) and retain it across saves. Explicit modes are `"auto"`, `"hardware"`, `"software"` and `"software_low"`. The integrated app applies the selected mode on the next load; explicit software modes use per-video adaptive sizing, with `software_low` capped at 720p. Previously saved explicit `"software"` cannot be distinguished from an earlier automatic migration. The `playback_diagnostics` boolean controls the diagnostics overlay and defaults to `false` when absent. Older ZapTux versions may reject or handle these fields differently; back up settings before downgrading. See [app/README.md](../app/README.md) for mode behavior and limitations.

The top-level `youtube_max_height` is an integer: `0` (Auto, the default), `144`, `240`, `360`, `480`, `720`, `1080`, `1440`, or `2160`. Older files may omit it. This layer only stores and validates the setting; it does not apply playback quality.

Each channel also persists `shuffle` (boolean, default `false`) and `shuffle_seed` (non-empty string). The seed is an opaque stable identity for deterministic ordering, independent of subsequent renumbering or edits. Legacy records without a seed derive one deterministically from their original number, name, type, and source; save the loaded record to retain that identity through future edits. A caller creating a distinct channel with identical initial fields should supply a unique seed. `shuffle` is metadata; this layer does not shuffle playback.

Each channel also persists `offline_count` (non-negative integer, default `0`) and `offline_last_date` (canonical calendar date `YYYY-MM-DD` or `null`, default `null`). These metadata fields do not affect channel equality or hashing. The top-level `auto_remove_after` setting is an integer from `0` to `2147483647`, defaulting to `3` for new configurations (`0` disables it); its historical name is retained for compatibility, but it controls automatic deactivation, not deletion. The top-level `offline_check_interval_days` setting is also an integer from `0` to `2147483647`, defaulting to `3` for new configurations (`0` disables checking); a positive value specifies the interval in days. Older files missing these fields retain the previous disabled defaults. This layer only stores and validates these values; it does not schedule checks, track offline events, or remove channels.

Records require a unique non-negative integer number, string name and source (either may be blank), and type `url`, `file`, `playlist`, or `directory`. Boolean `locked` and `active` fields persist with each channel; older records default to unlocked (`false`) and active (`true`). The data layer treats locking as metadata; the current setup spreadsheet clears legacy locks. The integrated app skips inactive channels and channels with blank sources. Sources are not checked for existence, validity, availability, or playability. Settings are immutable and channels are sorted by number; `last_channel` need not exist in the list. Invalid values raise `ValidationError`. `load()` and `save()` raise `ConfigError` on malformed/unreadable files or I/O errors; no automatic recovery overwrites the original. The UI can use `Settings()` in memory after reporting an error, but saving remains blocked until the user repairs or moves the original file. Back it up before replacing it manually. Writes use a temporary file and atomic replacement, but concurrent external edits are not coordinated; only one writer should operate on a config file at a time.

JSON settings also contain a legacy top-level `"separators"` list, for example `"separators": [3, 14]`. Each non-negative integer denotes a boundary after that channel number. Boundaries are metadata, not playable channels; they need not refer to an existing channel, and their order and duplicates are preserved by the data layer. Missing `separators` defaults to an empty list. The data layer does not renumber channels. Current setup uses empty numbered rows for gaps instead of separators and clears this list on Save.

Setup numbers occupied rows by position, supports rows 1–10,000, and migrates legacy channel 0 into a free positive row. The data layer itself accepts non-negative numbers beyond that UI limit. Setup returns a transient `_channel_number_map` from original numbers to current numbers (or `None` for deleted or replaced channels). The integrated app removes it before strict `Settings.from_dict` validation and persistence and uses it to follow the selected channel; it falls back to the first active channel with a nonblank source if necessary. Other hosts must consume or discard this map rather than persist it. See [setup_ui/README.md](../setup_ui/README.md) for spreadsheet operations and migration details.

Run from the project root: `python3 -m unittest discover -s channels -t . -v`. Tests cover validation, JSON round trips, malformed-file preservation, and simulated I/O errors. They do not test Qt integration, playback, concurrent writers, or crash durability of the containing directory.
