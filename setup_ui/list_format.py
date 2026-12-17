"""Pure import/export of channel lists; no paths or URLs are accessed.

Native lists contain ``format``, ``version``, ``channels`` and ``separators``.
Both functions accept/return the plain channel dictionaries used by setup_ui.
Invalid input raises channels.ValidationError. M3U import must be opted into
by the caller and is intended for adding channels, not replacing a list.
"""

import json
import re
from dataclasses import asdict
from urllib.parse import unquote, urlsplit

from channels import Settings, ValidationError
from channels.config import _unique_object

_FORMAT = "zaptux-channel-list"
_VERSION = 1
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _validated(channels, separators):
    settings = Settings.from_dict({"fullscreen": True, "last_channel": None,
                                   "channels": channels, "separators": separators})
    return {"channels": [asdict(channel) for channel in settings.channels],
            "separators": list(settings.separators)}


def apply_import_shuffle(channels, enabled, is_eligible):
    """Enable shuffle on eligible imported channels when the preference is set.

    Call after resolving imported sources. A disabled preference leaves the
    imported values intact, including explicit shuffle settings in native lists.
    """
    if enabled:
        for channel in channels:
            if is_eligible(channel):
                channel["shuffle"] = True


def serialize_list(channels, separators):
    """Return a versioned JSON list without local offline history."""
    data = _validated(channels, separators)
    for channel in data["channels"]:
        channel.pop("offline_count", None)
        channel.pop("offline_last_date", None)
    return json.dumps({"format": _FORMAT, "version": _VERSION, **data},
                      ensure_ascii=False, indent=2) + "\n"


def parse_list(text, allow_m3u=False):
    """Parse a native list or, when allowed, an M3U playlist.

    Return a dict with lists of channel dictionaries and separator boundaries.
    M3U channels are numbered consecutively from 1, including duplicate sources.
    Relative M3U paths are preserved, not resolved against the playlist or the
    current working directory. Callers with a playlist location must resolve
    them before saving if playback needs playlist-relative paths. Local file URIs
    are decoded to absolute filesystem paths; remote file authorities are rejected.
    """
    if not isinstance(text, str):
        raise ValidationError("channel list must be text")
    text = text.lstrip("\ufeff \t\r\n")
    if not text:
        raise ValidationError("channel list is empty")
    if text.startswith(("{", "[")) or not allow_m3u:
        try:
            data = json.loads(text, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError) as exc:
            raise ValidationError(f"invalid channel list JSON: {exc}") from exc
        if (not isinstance(data, dict) or
                set(data) != {"format", "version", "channels", "separators"} or
                data["format"] != _FORMAT or type(data["version"]) is not int or
                data["version"] != _VERSION):
            raise ValidationError("unsupported or invalid channel list format")
        return _validated(data["channels"], data["separators"])
    # JSON scalars are not playlists; otherwise they become bogus file channels.
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        pass
    else:
        raise ValidationError("channel list JSON must be an object")
    if text.startswith('"'):
        raise ValidationError("invalid channel list JSON")
    return _parse_m3u(text)


def _extinf_name(line):
    if not re.match(r"(?i)^#EXTINF:\s*-?\d+(?:\.\d+)?(?:\s|,)", line):
        raise ValidationError("invalid M3U EXTINF duration")
    # Commas in quoted attributes are not the title delimiter.
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            return line[index + 1:].strip()
    raise ValidationError("invalid M3U EXTINF: missing title delimiter")


def _file_uri_path(uri):
    try:
        parts = urlsplit(uri)
        if (parts.netloc.lower() not in ("", "localhost") or not parts.path.startswith("/")
                or parts.query or parts.fragment or re.search(r"%(?![0-9a-fA-F]{2})", parts.path)):
            raise ValidationError("M3U file URI must identify an absolute local path")
        path = unquote(parts.path, encoding="utf-8", errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise ValidationError(f"invalid M3U file URI: {exc}") from exc
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise ValidationError("M3U file path contains a control character")
    return path


def _parse_m3u(text):
    channels = []
    name = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if any(ord(char) < 32 or ord(char) == 127 for char in line):
            raise ValidationError("M3U line contains a control character")
        if line.startswith("#"):
            if line.upper().startswith("#EXTINF:"):
                if name is not None:
                    raise ValidationError("M3U EXTINF has no source")
                name = _extinf_name(line)
            elif line.upper().startswith("#EXTINF"):
                raise ValidationError("invalid M3U EXTINF directive")
            continue
        kind = "url" if _SCHEME.match(line) and not _DRIVE.match(line) else "file"
        source = line
        if line.lower().startswith("file:"):
            kind = "file"
            source = _file_uri_path(line)
        channels.append({"number": len(channels) + 1, "name": name or source,
                         "type": kind, "source": source})
        name = None
    if name is not None:
        raise ValidationError("M3U EXTINF has no source")
    return _validated(channels, [])
