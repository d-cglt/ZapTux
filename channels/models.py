"""Value objects for the setup interface and its persisted settings."""

import json
import re
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date
from uuid import NAMESPACE_URL, uuid5


class ValidationError(ValueError):
    """A channel or settings value is not valid."""


def legacy_shuffle_seed(number, name, kind, source):
    """Derive a repeatable identity for records created before shuffle existed."""
    value = json.dumps([number, name, kind, source], ensure_ascii=True, separators=(',', ':'))
    return str(uuid5(NAMESPACE_URL, 'zaptux:channel:' + value))


@dataclass(frozen=True)
class Channel:
    number: int
    name: str
    type: str
    source: str
    locked: bool = False
    active: bool = True
    shuffle: bool = False
    shuffle_seed: str | None = None
    offline_count: int = dataclass_field(default=0, compare=False)
    offline_last_date: str | None = dataclass_field(default=None, compare=False)

    def __post_init__(self):
        if type(self.number) is not int or self.number < 0:
            raise ValidationError("channel number must be a non-negative integer")
        for field in ("name", "source"):
            value = getattr(self, field)
            if not isinstance(value, str):
                raise ValidationError(f"channel {field} must be a string")
        if not isinstance(self.type, str) or self.type not in {"url", "file", "playlist", "directory"}:
            raise ValidationError("unsupported channel type")
        for field in ("locked", "active", "shuffle"):
            if type(getattr(self, field)) is not bool:
                raise ValidationError(f"channel {field} must be a boolean")
        if type(self.offline_count) is not int or self.offline_count < 0:
            raise ValidationError("channel offline_count must be a non-negative integer")
        if self.offline_last_date is not None:
            value = self.offline_last_date
            if not isinstance(value, str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
                raise ValidationError("channel offline_last_date must be an ISO date or null")
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValidationError("channel offline_last_date must be an ISO date or null") from exc
        if self.shuffle_seed is None:
            object.__setattr__(self, "shuffle_seed", legacy_shuffle_seed(self.number, self.name, self.type, self.source))
        elif not isinstance(self.shuffle_seed, str) or not self.shuffle_seed.strip():
            raise ValidationError("channel shuffle_seed must be a non-empty string")


@dataclass(frozen=True)
class Settings:
    fullscreen: bool = True
    last_channel: int | None = None
    channels: tuple[Channel, ...] = ()
    separators: tuple[int, ...] = ()
    startup_window: str = "last"
    startup_channel: str = "last"
    startup_channel_number: int = 1
    always_on_top: bool = False
    import_shuffle: bool = True
    aspect_ratio: str = "16:9"
    borderless_windowed: bool = True
    borderless_geometry: tuple[int, int, int, int] | None = None
    auto_remove_after: int = 3
    offline_check_interval_days: int = 3
    banner_mode: str = "auto"
    youtube_max_height: int = 0
    auto_renumber: bool = False
    volume: int = 100
    render_resolution: str = "auto"
    playback_diagnostics: bool = False
    render_mode: str | None = "hardware"


    def __post_init__(self):
        if type(self.fullscreen) is not bool:
            raise ValidationError("fullscreen must be a boolean")
        if self.last_channel is not None and (type(self.last_channel) is not int or self.last_channel < 0):
            raise ValidationError("last_channel must be a non-negative integer or null")
        if not isinstance(self.channels, (list, tuple)) or not all(isinstance(c, Channel) for c in self.channels):
            raise ValidationError("channels must be a list of channel records")
        if len({c.number for c in self.channels}) != len(self.channels):
            raise ValidationError("channel numbers must be unique")
        if not isinstance(self.separators, (list, tuple)) or any(
            type(boundary) is not int or boundary < 0 for boundary in self.separators
        ):
            raise ValidationError("separators must be a list of non-negative integers")
        for field, choices in (
            ("startup_window", {"last", "fullscreen", "windowed"}),
            ("startup_channel", {"last", "channel"}),
            ("aspect_ratio", {"auto", "16:9", "4:3"}),
            ("banner_mode", {"auto", "always"}),
            ("render_resolution", {"auto", "auto_session", "720p", "1080p", "1440p", "2160p"}),

        ):
            value = getattr(self, field)
            if not isinstance(value, str) or value not in choices:
                raise ValidationError(f"invalid {field}")
        if self.render_mode is not None and (not isinstance(self.render_mode, str) or self.render_mode not in {"auto", "hardware", "software", "software_low"}):
            raise ValidationError("invalid render_mode")
        if type(self.startup_channel_number) is not int or not 0 <= self.startup_channel_number <= 2147483647:
            raise ValidationError("startup_channel_number must be a non-negative 32-bit integer")
        if type(self.auto_remove_after) is not int or not 0 <= self.auto_remove_after <= 2147483647:
            raise ValidationError("auto_remove_after must be a non-negative 32-bit integer")
        if type(self.youtube_max_height) is not int or self.youtube_max_height not in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
            raise ValidationError("youtube_max_height must be 0, 144, 240, 360, 480, 720, 1080, 1440, or 2160")
        if type(self.volume) is not int or not 0 <= self.volume <= 100:
            raise ValidationError("volume must be an integer from 0 to 100")
        if type(self.offline_check_interval_days) is not int or not 0 <= self.offline_check_interval_days <= 2147483647:
            raise ValidationError("offline_check_interval_days must be a non-negative 32-bit integer")
        for field in ("always_on_top", "import_shuffle", "borderless_windowed", "auto_renumber", "playback_diagnostics"):
            if type(getattr(self, field)) is not bool:
                raise ValidationError(f"{field} must be a boolean")
        geometry = self.borderless_geometry
        if geometry is not None:
            if (not isinstance(geometry, (list, tuple)) or len(geometry) != 4
                    or any(type(value) is not int for value in geometry)
                    or any(not -2147483648 <= value <= 2147483647 for value in geometry[:2])
                    or any(not 1 <= value <= 2147483647 for value in geometry[2:])):
                raise ValidationError("borderless_geometry must contain two signed 32-bit coordinates and two positive 32-bit dimensions")
            object.__setattr__(self, "borderless_geometry", tuple(geometry))
        object.__setattr__(self, "channels", tuple(sorted(self.channels, key=lambda c: c.number)))
        object.__setattr__(self, "separators", tuple(self.separators))

    @classmethod
    def from_dict(cls, data):
        required = {"fullscreen", "last_channel", "channels"}
        optional = {"separators", "startup_window", "startup_channel", "startup_channel_number",
                    "always_on_top", "import_shuffle", "aspect_ratio", "borderless_windowed", "borderless_geometry",
                    "auto_remove_after", "offline_check_interval_days", "banner_mode", "youtube_max_height", "auto_renumber", "volume", "render_resolution", "playback_diagnostics", "render_mode"}
        if not isinstance(data, dict) or not required <= set(data) or set(data) - required - optional - {"full_reload_channels"}:
            raise ValidationError("settings must contain fullscreen, last_channel and channels, with only known optional fields")
        if not isinstance(data["channels"], list):
            raise ValidationError("channels must be a list")
        if "separators" in data and not isinstance(data["separators"], list):
            raise ValidationError("separators must be a list")
        channels = []
        for item in data["channels"]:
            required = {"number", "name", "type", "source"}
            optional_channel = {"locked", "active", "shuffle", "shuffle_seed", "offline_count", "offline_last_date"}
            if not isinstance(item, dict) or not required <= set(item) or set(item) - required - optional_channel:
                raise ValidationError("each channel must contain number, name, type and source, with only known optional fields")
            channels.append(Channel(**item))
        options = {key: data[key] for key in optional if key in data}
        # Missing fields in existing files keep their historical behavior.
        for key, value in (("import_shuffle", False), ("borderless_windowed", False),
                           ("auto_remove_after", 0), ("offline_check_interval_days", 0),
                           ("render_mode", None)):
            options.setdefault(key, value)
        if options.get("aspect_ratio") == "auto":
            options["aspect_ratio"] = "16:9"
        return cls(data["fullscreen"], data["last_channel"], tuple(channels), **options)
