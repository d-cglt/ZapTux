"""Best-effort connectivity and HTTP source diagnostics, not playback tests.

The connectivity probe contacts Cloudflare's 1.1.1.1:443, disclosing the
client IP. Failure is inconclusive. HTTP requests may contact private hosts,
redirect targets and configured proxies; use only sources trusted by the
caller. No response body is read, and URLs and exceptions are never logged.

System DNS and some network operations cannot be cancelled reliably. A shared
cap limits daemon workers that may outlive the caller's deadline.
"""

import ipaddress
import math
import queue
import re
import socket
import threading
import time
from dataclasses import dataclass
from enum import Enum
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class Status(str, Enum):
    CONFIRMED = 'confirmed'
    REACHABLE = 'reachable'
    UNAVAILABLE = 'unavailable'
    UNKNOWN = 'unknown'
    NOT_CHECKED = 'not_checked'
    INVALID_URL = 'invalid_url'


@dataclass(frozen=True)
class DiagnosticResult:
    connectivity: Status
    source: Status


_WORKERS = threading.BoundedSemaphore(4)
_LABEL = re.compile(r'^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$')
_MAX_REDIRECTS = 5


def _valid_url(url):
    if (not isinstance(url, str) or not url or len(url) > 8192
            or any(ord(c) <= 32 or ord(c) == 127 for c in url) or '\\' in url):
        return False
    try:
        parsed = urlsplit(url)
        if (parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc
                or parsed.username is not None or parsed.password is not None
                or '%' in parsed.netloc or parsed.netloc.endswith(':')):
            return False
        host, port = parsed.hostname, parsed.port
        if not host or port == 0:
            return False
        if ':' in host:
            ipaddress.IPv6Address(host)
        elif len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.rstrip('.').split('.')):
            return False
        return True
    except (ValueError, UnicodeError):
        return False


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _source_probe(url, deadline):
    opener = build_opener(_NoRedirect())
    for redirects in range(_MAX_REDIRECTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return Status.UNKNOWN
        try:
            response = opener.open(Request(url, method='GET'), timeout=remaining)
        except HTTPError as response:
            # HTTPError is also a response and must be closed without reading it.
            with response:
                code = response.code
                location = response.headers.get('Location')
        else:
            with response:
                code = response.status
                location = response.headers.get('Location')
        if code in (301, 302, 303, 307, 308):
            if not location or redirects == _MAX_REDIRECTS:
                return Status.UNKNOWN
            url = urljoin(url, location)
            if not _valid_url(url):
                return Status.UNKNOWN
            continue
        if 200 <= code < 300:
            return Status.REACHABLE
        if 400 <= code < 600:
            return Status.UNAVAILABLE
        return Status.UNKNOWN
    return Status.UNKNOWN


def _run(url, deadline, results):
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        try:
            with socket.create_connection(('1.1.1.1', 443), timeout=remaining):
                pass
        except OSError:
            results.put(DiagnosticResult(Status.UNKNOWN, Status.NOT_CHECKED))
            return
        if url is None:
            results.put(DiagnosticResult(Status.CONFIRMED, Status.NOT_CHECKED))
            return
        results.put(('connectivity', Status.CONFIRMED))
        if deadline - time.monotonic() <= 0:
            return
        try:
            source = _source_probe(url, deadline)
        except Exception:  # noqa: BLE001 - diagnostics must not interrupt playback
            source = Status.UNKNOWN
        results.put(DiagnosticResult(Status.CONFIRMED, source))
    except Exception:  # noqa: BLE001 - diagnostics must not leak exception details
        results.put(DiagnosticResult(Status.UNKNOWN, Status.NOT_CHECKED))
    finally:
        _WORKERS.release()


def diagnose(url, *, timeout=2.0):
    """Return a bounded DiagnosticResult; this call may wait up to ``timeout``.

    ``timeout`` is a finite number in (0, 5] seconds. Invalid URLs cause no
    network activity. Connectivity CONFIRMED means only that the TCP probe
    succeeded; UNKNOWN does not mean the internet is down. Source REACHABLE
    means HTTP 2xx, UNAVAILABLE means HTTP 4xx/5xx, and UNKNOWN covers errors,
    other responses, and redirect failures. None implies playable media.
    A saturated worker cap yields UNKNOWN/NOT_CHECKED without waiting.
    """
    if not _valid_url(url):
        _validate_timeout(timeout)
        return DiagnosticResult(Status.NOT_CHECKED, Status.INVALID_URL)
    return _diagnose(url, timeout)


def diagnose_connectivity(*, timeout=2.0):
    """Probe basic TCP connectivity only; UNKNOWN is inconclusive, not offline."""
    return _diagnose(None, timeout).connectivity


def _validate_timeout(timeout):
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 5:
        raise ValueError('timeout must be a finite number in (0, 5]')


def _diagnose(url, timeout):
    _validate_timeout(timeout)
    if not _WORKERS.acquire(blocking=False):
        return DiagnosticResult(Status.UNKNOWN, Status.NOT_CHECKED)
    deadline = time.monotonic() + timeout
    results = queue.Queue()
    try:
        threading.Thread(target=_run, args=(url, deadline, results), daemon=True).start()
    except RuntimeError:
        _WORKERS.release()
        return DiagnosticResult(Status.UNKNOWN, Status.NOT_CHECKED)
    connectivity = Status.UNKNOWN
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = results.get(timeout=remaining)
        except queue.Empty:
            break
        if isinstance(result, DiagnosticResult):
            return result
        connectivity = result[1]
    return DiagnosticResult(connectivity, Status.UNKNOWN if connectivity == Status.CONFIRMED else Status.NOT_CHECKED)
