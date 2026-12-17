"""Asynchronous, GUI-independent virtual-TV metadata discovery."""

from .discovery import Discovery, DiscoveryError, Media, youtube_channel_url

__all__ = ["Discovery", "DiscoveryError", "Media", "youtube_channel_url"]
