"""Bounded, allowlisted hints from libmpv logs; never expose log text."""

import re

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

# libmpv prefixes are exact allowlisted component names, not source strings.
_NETWORK_PREFIXES = frozenset((b'ffmpeg', b'ffmpeg/http', b'ffmpeg/https',
                               b'ffmpeg/tcp', b'ffmpeg/tls', b'stream', b'ytdl_hook'))
_HTTP = re.compile(rb'\b(?:http (?:error |status |status code )?|server returned )(403|404|429|5[0-9][0-9])(?![0-9])')
_NETWORK_PATTERNS = (
    (b'connection refused', 'connection_refused'),
    (b'connection timed out', 'connection_timed_out'),
    (b'operation timed out', 'connection_timed_out'),
    (b'failed to resolve hostname', 'dns_error'),
    (b'temporary failure in name resolution', 'dns_error'),
    (b'name or service not known', 'dns_error'),
    (b'certificate verify failed', 'tls_error'),
    (b'certificate verification failed', 'tls_error'),
    (b'tls handshake failed', 'tls_error'),
)
PLAYBACK_LOG_CLASSES = frozenset(('http_403', 'http_404', 'http_429', 'http_5xx', 'extraction_error',
                                  *(label for _, label in _NETWORK_PATTERNS)))


def classify_playback_log(prefix, text):
    """Return a fixed, best-effort hint; log messages can contain untrusted text."""
    if not isinstance(prefix, bytes) or prefix not in _NETWORK_PREFIXES or not isinstance(text, bytes):
        return None
    text = text[:16384].lower()
    match = _HTTP.search(text)
    if match:
        code = match.group(1)
        return 'http_5xx' if code.startswith(b'5') else 'http_' + code.decode('ascii')
    for phrase, label in _NETWORK_PATTERNS:
        if phrase in text:
            return label
    if prefix == b'ytdl_hook' and (b'unable to extract' in text or b'extraction error' in text):
        return 'extraction_error'
    return None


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
