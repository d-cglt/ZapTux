"""Allowlisted, best-effort classification of ytdl-hook error messages."""

# Phrases are deliberately mapped to fixed labels; never return message content.
_PATTERNS = (
    (b'requested format is not available', 'format_unavailable'),
    (b'sign in to confirm', 'authentication_required'),
    (b'video unavailable', 'video_unavailable'),
    (b'http error 403', 'http_403'),
    (b'http error 429', 'http_429'),
    (b'unable to download webpage', 'webpage_download_failed'),
    (b'unsupported url', 'unsupported_url'),
    (b'unable to extract', 'extraction_failed'),
)
EXTRACTOR_CLASSES = frozenset(label for _, label in _PATTERNS)


def classify_extractor_log(prefix, text):
    """Return a fixed hint, never a substring or copy of an unrecognized message."""
    if prefix != b'ytdl_hook' or not isinstance(text, bytes):
        return None
    # Bound work on unusually long lines. A match is only a heuristic: even the
    # recognized phrase could have appeared in attacker-controlled source text.
    text = text[:16384].lower()
    for phrase, label in _PATTERNS:
        if phrase in text:
            return label
    return None
