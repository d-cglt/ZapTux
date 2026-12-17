# Channel data layer

Data support for F12 setup. The [experimental integrated app](../app/README.md) connects this layer to setup and attempts playback for file and URL channels; it is not a complete MVP. Import `Channel`, `Settings`, `ValidationError`, `ConfigStore`, and `ConfigError` from `channels`. The caller supplies the path; the integrated app uses `settings.json` under Qt's `AppConfigLocation` for ZapTux.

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

The top-level `youtube_max_height` is an integer: `0` (Auto, the default), `144`, `240`, `360`, `480`, `720`, `1080`, `1440`, or `2160`. Older files may omit it. This layer only stores and validates the setting; it does not apply playback quality.

Each channel also persists `shuffle` (boolean, default `false`) and `shuffle_seed` (non-empty string). The seed is an opaque stable identity for deterministic ordering, independent of subsequent renumbering or edits. Legacy records without a seed derive one deterministically from their original number, name, type, and source; save the loaded record to retain that identity through future edits. A caller creating a distinct channel with identical initial fields should supply a unique seed. `shuffle` is metadata; this layer does not shuffle playback.

Each channel also persists `offline_count` (non-negative integer, default `0`) and `offline_last_date` (canonical calendar date `YYYY-MM-DD` or `null`, default `null`). These metadata fields do not affect channel equality or hashing. The top-level `auto_remove_after` setting is an integer from `0` to `2147483647`, defaulting to `0` (disabled); its historical name is retained for compatibility, but it now controls automatic deactivation, not deletion. The top-level `offline_check_interval_days` setting is also an integer from `0` to `2147483647`, defaulting to `0` (automatic checking disabled); a positive value specifies the interval in days. Older files may omit these fields. This layer only stores and validates these values; it does not schedule checks, track offline events, or remove channels.

Records require a unique non-negative integer number, non-blank name and source, and type `url`, `file`, `playlist`, or `directory`. Boolean `locked` and `active` fields persist with each channel; older records default to unlocked (`false`) and active (`true`). Locking is metadata only and does not restrict playback or editing. Inactive channels are retained but skipped by the integrated app. Sources are not checked for existence, validity, availability, or playability. Settings are immutable and channels are sorted by number; `last_channel` need not exist in the list. Invalid values raise `ValidationError`. `load()` and `save()` raise `ConfigError` on malformed/unreadable files or I/O errors; no automatic recovery overwrites the original. The UI can use `Settings()` in memory after reporting an error, but saving remains blocked until the user repairs or moves the original file. Back it up before replacing it manually. Writes use a temporary file and atomic replacement, but concurrent external edits are not coordinated; only one writer should operate on a config file at a time.

JSON settings also contain a top-level `"separators"` list, for example `"separators": [3, 14]`. Each non-negative integer marks a boundary after that channel number; the next segment's numbering starts at the next decade plus one (after `3`, at `11`; after `14`, at `21`). Boundaries are metadata, not playable channels; they need not refer to an existing channel, and their order and duplicates are preserved. Missing `separators` in older files defaults to an empty list. The data layer stores this metadata but does not renumber channels. The current setup interface does not edit separators, so channel edits can leave boundaries needing adjustment.

Run from the project root: `python3 -m unittest discover -s channels -t . -v`. Tests cover validation, JSON round trips, malformed-file preservation, and simulated I/O errors. They do not test Qt integration, playback, concurrent writers, or crash durability of the containing directory.
