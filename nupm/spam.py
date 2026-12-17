"""Spam and abuse protection for NUPM registry/share endpoints.

Provides rate limiting, upload cooldowns, and CSRF-style request validation
for the HTTP share/registry server. All state is in-memory and per-process,
suitable for the single-process stdlib HTTP server used by ``nupm share``.

Design goals:
* Stdlib-only (no third-party dependencies).
* Thread-safe (share server is multi-threaded).
* Minimal false positives for legitimate users.
* Configurable via environment variables.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any


class SpamProtection:
    """Per-client rate limiting and cooldown tracking.

    Tracks request timestamps per client key (IP address or auth token) and
    enforces:
      * Maximum requests per window (rate limit).
      * Minimum interval between state-changing requests (upload cooldown).
    """

    def __init__(
        self,
        *,
        max_requests_per_window: int = 120,
        window_seconds: float = 60.0,
        min_upload_interval_seconds: float = 0.0,
        max_uploads_per_window: int = 20,
        block_duration_seconds: float = 300.0,
    ) -> None:
        self.max_requests_per_window = max_requests_per_window
        self.window_seconds = window_seconds
        self.min_upload_interval_seconds = min_upload_interval_seconds
        self.max_uploads_per_window = max_uploads_per_window
        self.block_duration_seconds = block_duration_seconds

        self._lock = threading.Lock()
        # client_key -> deque of request timestamps
        self._request_times: dict[str, deque[float]] = {}
        # client_key -> deque of upload timestamps
        self._upload_times: dict[str, deque[float]] = {}
        # client_key -> block_until timestamp
        self._blocked: dict[str, float] = {}

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def check_request(self, client_key: str, *, is_upload: bool = False) -> tuple[bool, str]:
        """Return ``(allowed, reason)`` for a request from ``client_key``.

        If not allowed, ``reason`` is a human-readable message suitable for
        an HTTP error response.
        """
        now = time.monotonic()
        with self._lock:
            # Check if client is currently blocked.
            blocked_until = self._blocked.get(client_key, 0.0)
            if client_key in self._blocked:
                if now < blocked_until:
                    remaining = int(blocked_until - now)
                    return False, (
                        f"temporarily blocked due to abuse; retry after {remaining}s"
                    )
                # Block has expired — clear the block and request history so the
                # client gets a fresh start.
                del self._blocked[client_key]
                if client_key in self._request_times:
                    self._request_times[client_key].clear()

            # Prune old request timestamps.
            window_start = now - self.window_seconds
            req_times = self._request_times.setdefault(client_key, deque())
            while req_times and req_times[0] < window_start:
                req_times.popleft()

            # Enforce overall request rate limit.
            if len(req_times) >= self.max_requests_per_window:
                self._blocked[client_key] = now + self.block_duration_seconds
                return False, (
                    f"rate limit exceeded ({self.max_requests_per_window} "
                    f"requests/{int(self.window_seconds)}s); "
                    f"blocked for {int(self.block_duration_seconds)}s"
                )

            # For uploads, enforce cooldown and upload-specific rate limit.
            if is_upload:
                up_times = self._upload_times.setdefault(client_key, deque())
                while up_times and up_times[0] < window_start:
                    up_times.popleft()

                if len(up_times) >= self.max_uploads_per_window:
                    self._blocked[client_key] = now + self.block_duration_seconds
                    return False, (
                        f"upload rate limit exceeded "
                        f"({self.max_uploads_per_window} uploads/"
                        f"{int(self.window_seconds)}s); blocked for "
                        f"{int(self.block_duration_seconds)}s"
                    )

                if up_times:
                    since_last = now - up_times[-1]
                    if since_last < self.min_upload_interval_seconds:
                        remaining = int(
                            self.min_upload_interval_seconds - since_last
                        )
                        return False, (
                            f"upload cooldown: retry after {remaining}s"
                        )

            # Record the request.
            req_times.append(now)
            if is_upload:
                up_times.append(now)

        return True, ""


def client_key_from_headers(
    headers: Any,
    remote_address: str | None = None,
) -> str:
    """Derive a client key from HTTP headers and remote address.

    Prefers the authenticated token (``X-Nupm-Token`` or ``Authorization``)
    when present, falling back to the remote IP address. This ensures that
    authenticated clients are rate-limited by token (shared across their
    connections) while anonymous clients are limited by IP.
    """
    token = headers.get("X-Nupm-Token") or headers.get("Authorization")
    if token:
        # Hash the token so the raw value is never stored in memory.
        import hashlib
        return f"tok:{hashlib.sha256(token.encode()).hexdigest()[:16]}"
    if remote_address:
        return f"ip:{remote_address}"
    return "ip:unknown"


def csrf_token_from_headers(headers: Any) -> str | None:
    """Extract the CSRF token from request headers.

    Looks for ``X-CSRF-Token`` or ``X-XSRF-TOKEN``. Returns ``None`` if
    absent. Callers should compare against a session-bound token.
    """
    return (
        headers.get("X-CSRF-Token")
        or headers.get("X-XSRF-TOKEN")
        or None
    )


def validate_csrf(
    headers: Any,
    method: str,
    session_token: str | None,
    *,
    require_on: tuple[str, ...] = ("POST", "PUT", "DELETE", "PATCH"),
) -> tuple[bool, str]:
    """Validate CSRF protection for state-changing requests.

    Returns ``(allowed, reason)``. When ``session_token`` is ``None`` (no
    session/auth), CSRF is skipped and the request is allowed.
    """
    if method.upper() not in require_on:
        return True, ""
    if session_token is None:
        # No session/auth configured; CSRF cannot be meaningfully enforced.
        return True, ""
    client_token = csrf_token_from_headers(headers)
    if not client_token:
        return False, "missing CSRF token"
    if not _eq(client_token, session_token):
        return False, "invalid CSRF token"
    return True, ""


def _eq(left: str, right: str) -> bool:
    import hmac
    return hmac.compare_digest(
        left.encode("utf-8", "replace"), right.encode("utf-8", "replace")
    )
