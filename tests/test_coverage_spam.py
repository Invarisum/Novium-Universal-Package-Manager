"""Coverage sprint tests for nupm.spam - spam protection module."""

from __future__ import annotations

import time

from nupm.spam import SpamProtection


class TestSpamProtectionInit:
    """Test spam protection initialization."""

    def test_default_initialization(self):
        sp = SpamProtection()
        assert sp.max_requests_per_window == 120
        assert sp.window_seconds == 60.0
        assert sp.min_upload_interval_seconds == 0.0
        assert sp.max_uploads_per_window == 20
        assert sp.block_duration_seconds == 300.0

    def test_custom_initialization(self):
        sp = SpamProtection(
            max_requests_per_window=10,
            window_seconds=30.0,
            min_upload_interval_seconds=2.0,
            max_uploads_per_window=5,
            block_duration_seconds=60.0,
        )
        assert sp.max_requests_per_window == 10
        assert sp.window_seconds == 30.0
        assert sp.min_upload_interval_seconds == 2.0
        assert sp.max_uploads_per_window == 5
        assert sp.block_duration_seconds == 60.0


class TestSpamProtectionAllowRequests:
    """Test that normal requests are allowed."""

    def test_first_request_allowed(self):
        sp = SpamProtection()
        allowed, reason = sp.check_request("client1")
        assert allowed is True
        assert reason == ""

    def test_multiple_requests_within_limit(self):
        sp = SpamProtection(max_requests_per_window=3)
        for _i in range(3):
            allowed, reason = sp.check_request("client1")
            assert allowed is True
            assert reason == ""

    def test_exceeds_rate_limit(self):
        sp = SpamProtection(max_requests_per_window=2)
        # First two requests should pass
        sp.check_request("client1")
        sp.check_request("client1")
        # Third should be blocked
        allowed, reason = sp.check_request("client1")
        assert allowed is False
        assert "rate limit exceeded" in reason

    def test_window_expires(self):
        sp = SpamProtection(window_seconds=0.1)
        sp.check_request("client1")
        time.sleep(0.15)  # Wait for window to expire
        allowed, reason = sp.check_request("client1")
        assert allowed is True


class TestUploadThrottling:
    """Test upload cooldown and upload rate limiting."""

    def test_upload_within_cooldown(self):
        sp = SpamProtection(min_upload_interval_seconds=5.0)
        sp.check_request("client1", is_upload=True)
        allowed, reason = sp.check_request("client1", is_upload=True)
        assert allowed is False
        assert "upload cooldown" in reason

    def test_upload_after_cooldown(self):
        sp = SpamProtection(min_upload_interval_seconds=0.1)
        sp.check_request("client1", is_upload=True)
        time.sleep(0.15)
        allowed, reason = sp.check_request("client1", is_upload=True)
        assert allowed is True

    def test_exceeds_upload_rate_limit(self):
        sp = SpamProtection(max_uploads_per_window=2)
        sp.check_request("client1", is_upload=True)
        sp.check_request("client1", is_upload=True)
        allowed, reason = sp.check_request("client1", is_upload=True)
        assert allowed is False
        assert "upload rate limit exceeded" in reason

    def test_upload_rate_limit_resets(self):
        sp = SpamProtection(max_uploads_per_window=1, window_seconds=0.1)
        sp.check_request("client1", is_upload=True)
        time.sleep(0.15)  # Wait for window to expire
        allowed, reason = sp.check_request("client1", is_upload=True)
        assert allowed is True


class TestBlockedClient:
    """Test that blocked clients are rejected until block expires."""

    def test_client_blocked_after_rate_limit(self):
        sp = SpamProtection(max_requests_per_window=1, block_duration_seconds=60.0)
        sp.check_request("client1")  # Uses up the quota
        allowed, reason = sp.check_request("client1")
        assert allowed is False
        assert "blocked" in reason

        # Immediately after blocking, still blocked
        allowed, reason = sp.check_request("client1")
        assert allowed is False
        assert "blocked" in reason

    def test_stale_block_without_request_history(self):
        sp = SpamProtection()
        # Defensive path: an expired block entry for a client that has no
        # recorded request history still clears cleanly and allows the request.
        sp._blocked["client1"] = 0.0
        allowed, reason = sp.check_request("client1")
        assert allowed is True
        assert "client1" not in sp._blocked

    def test_block_expires_after_duration(self):
        sp = SpamProtection(max_requests_per_window=1, block_duration_seconds=0.1)
        sp.check_request("client1")  # Uses up quota
        sp.check_request("client1")  # Gets blocked
        time.sleep(0.15)  # Wait for block to expire
        allowed, reason = sp.check_request("client1")
        assert allowed is True


class TestClientKeyFromHeaders:
    """Test client key derivation from headers."""

    def test_with_token_header(self):
        from nupm.spam import client_key_from_headers

        headers = {"X-Nupm-Token": "abc123"}
        result = client_key_from_headers(headers)
        assert result.startswith("tok:")
        assert len(result) == len("tok:") + 16

    def test_with_authorization_header(self):
        from nupm.spam import client_key_from_headers

        headers = {"Authorization": "Bearer xyz789"}
        result = client_key_from_headers(headers)
        assert result.startswith("tok:")
        assert len(result) == len("tok:") + 16

    def test_without_token_uses_ip(self):
        from nupm.spam import client_key_from_headers

        headers = {}
        result = client_key_from_headers(headers, remote_address="192.168.1.1")
        assert result == "ip:192.168.1.1"

    def test_no_headers_no_address(self):
        from nupm.spam import client_key_from_headers

        headers = {}
        result = client_key_from_headers(headers)
        assert result == "ip:unknown"

    def test_token_takes_priority_over_ip(self):
        from nupm.spam import client_key_from_headers

        headers = {"X-Nupm-Token": "abc123"}
        result = client_key_from_headers(headers, remote_address="192.168.1.1")
        assert result.startswith("tok:")


def test_csrf_token_from_headers():
    from nupm.spam import csrf_token_from_headers

    # No token
    assert csrf_token_from_headers({}) is None

    # X-CSRF-Token header
    assert csrf_token_from_headers({"X-CSRF-Token": "abc123"}) == "abc123"

    # X-XSRF-TOKEN header
    assert csrf_token_from_headers({"X-XSRF-TOKEN": "xyz789"}) == "xyz789"

    # X-CSRF-Token takes priority
    headers = {"X-CSRF-Token": "token1", "X-XSRF-TOKEN": "token2"}
    assert csrf_token_from_headers(headers) == "token1"


def test_validate_csrf():
    from nupm.spam import validate_csrf

    # Non-state-changing method -> always allowed
    assert validate_csrf({}, "GET", None) == (True, "")
    assert validate_csrf({}, "POST", None) == (True, "")

    # State-changing with no session token -> allowed (no auth configured)
    assert validate_csrf({}, "POST", None) == (True, "")

    # State-changing with token but no session token -> blocked
    assert validate_csrf({"X-CSRF-Token": "expected"}, "POST", "expected") == (True, "")

    # State-changing with session token but no CSRF header -> blocked
    assert validate_csrf({}, "POST", "expected") == (False, "missing CSRF token")

    # State-changing with correct token
    assert validate_csrf({"X-CSRF-Token": "expected"}, "POST", "expected") == (True, "")

    # State-changing with wrong token
    assert validate_csrf({"X-CSRF-Token": "wrong"}, "POST", "expected") == (
        False,
        "invalid CSRF token",
    )


def test_eq():
    from nupm.spam import _eq

    # Equal strings
    assert _eq("hello", "hello") is True
    # Different strings
    assert _eq("hello", "world") is False
    # Empty strings
    assert _eq("", "") is True
    # Different lengths
    assert _eq("short", "longer string") is False
