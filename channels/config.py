"""Explicit-path JSON persistence; never replace an unreadable configuration."""

import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path

from .models import Settings, ValidationError


class ConfigError(Exception):
    """Configuration could not be read, validated, or written."""


class ConfigStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        """Return defaults for a missing file; report all other read failures."""
        try:
            with self.path.open("r", encoding="utf-8") as file:
                data = json.load(file, object_pairs_hook=_unique_object)
            return Settings.from_dict(data)
        except FileNotFoundError:
            return Settings()
        except (OSError, UnicodeError, ValueError, RecursionError) as exc:
            raise ConfigError(f"Cannot load configuration {self.path}: {exc}") from exc

    def save(self, settings):
        """Atomically save settings, refusing to overwrite invalid existing data."""
        if not isinstance(settings, Settings):
            raise ValidationError("settings must be a Settings instance")
        # Reading first prevents a fresh store from overwriting damaged data too.
        self.load()
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".zaptux-", suffix=".tmp", delete=False) as file:
                temporary = Path(file.name)
                json.dump(asdict(settings), file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except OSError as exc:
            raise ConfigError(f"Cannot save configuration {self.path}: {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result
