"""
apps/api/tests/test_ssrf_transport.py
=====================================
Test suite for socket-level SSRF protection, DNS pinning, and safe URL fetching.
"""
from __future__ import annotations

import ipaddress
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.core.ssrf_transport import (
    DEFAULT_MAX_BYTES,
    ResponseSizeExceededError,
    SSRFProtectionError,
    SSRFSafeAsyncTransport,
    SSRFSafeTransport,
    resolve_and_validate_hostname,
    safe_fetch_url,
    validate_ip_address,
    validate_target_url,
)


# ── IP Address Filter Tests ───────────────────────────────────────────────────

@pytest.mark.parametrize(
    "forbidden_ip",
    [
        "127.0.0.1",
        "127.0.0.2",
        "10.0.0.1",
        "10.254.254.254",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.0.1",
        "192.168.1.100",
        "169.254.169.254",  # AWS/GCP Metadata
        "169.254.170.2",    # AWS ECS Task Metadata
        "100.64.0.1",       # Carrier-Grade NAT
        "0.0.0.0",          # Unspecified
        "255.255.255.255",  # Broadcast
        "224.0.0.1",        # Multicast
        "240.0.0.1",        # Reserved
        "192.0.2.1",        # Documentation TEST-NET-1
        "198.51.100.1",     # Documentation TEST-NET-2
        "203.0.113.1",      # Documentation TEST-NET-3
        "::1",              # IPv6 Loopback
        "fe80::1",          # IPv6 Link-Local
        "fc00::1",          # IPv6 Unique Local
        "fd00:ec2::254",    # AWS IPv6 Metadata
        "::ffff:127.0.0.1", # IPv4-mapped loopback
        "::ffff:10.0.0.1",  # IPv4-mapped private
        "::ffff:169.254.169.254",  # IPv4-mapped metadata
    ],
)
def test_validate_ip_address_blocks_forbidden(forbidden_ip: str) -> None:
    ip_obj = ipaddress.ip_address(forbidden_ip)
    with pytest.raises(SSRFProtectionError):
        validate_ip_address(ip_obj)


@pytest.mark.parametrize(
    "allowed_ip",
    [
        "8.8.8.8",
        "1.1.1.1",
        "93.184.216.34",
        "142.250.190.46",
        "2606:4700:4700::1111",
        "2001:4860:4860::8888",
    ],
)
def test_validate_ip_address_allows_global(allowed_ip: str) -> None:
    ip_obj = ipaddress.ip_address(allowed_ip)
    # Should not raise
    validate_ip_address(ip_obj)


# ── URL Target Filter Tests ───────────────────────────────────────────────────

@pytest.mark.parametrize(
    "prohibited_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/test",
        "gopher://example.com/",
        "http://localhost/admin",
        "http://localhost:8080/metrics",
        "https://metadata.google.internal/computeMetadata/v1/",
        "http://service.internal/api",
        "http://node.local/status",
        "http://router.lan/config",
        "http://hidden.onion/login",
        "http://127.0.0.1:8000/api",
        "http://169.254.169.254/latest/meta-data/",
    ],
)
def test_validate_target_url_blocks_forbidden(prohibited_url: str) -> None:
    with pytest.raises(SSRFProtectionError):
        validate_target_url(prohibited_url)


def test_validate_target_url_accepts_valid() -> None:
    scheme, host, port = validate_target_url("https://example.com/docs")
    assert scheme == "https"
    assert host == "example.com"
    assert port == 443

    scheme, host, port = validate_target_url("http://example.org:8080/path")
    assert scheme == "http"
    assert host == "example.org"
    assert port == 8080


# ── DNS Resolution & Pinning Tests ───────────────────────────────────────────

def test_resolve_and_validate_hostname_private_resolution() -> None:
    fake_dns_result = [
        (2, 1, 6, "", ("10.0.0.5", 80)),
    ]
    with patch("socket.getaddrinfo", return_value=fake_dns_result):
        with pytest.raises(SSRFProtectionError) as exc_info:
            resolve_and_validate_hostname("internal-service.com", 80)
        assert "private RFC 1918" in str(exc_info.value)


def test_resolve_and_validate_hostname_global_resolution() -> None:
    fake_dns_result = [
        (2, 1, 6, "", ("93.184.216.34", 443)),
    ]
    with patch("socket.getaddrinfo", return_value=fake_dns_result):
        safe_ips = resolve_and_validate_hostname("example.com", 443)
        assert safe_ips == ["93.184.216.34"]


# ── High-Level Safe URL Fetcher Tests ─────────────────────────────────────────

def test_safe_fetch_url_blocks_private_ip() -> None:
    with pytest.raises(SSRFProtectionError):
        safe_fetch_url("http://127.0.0.1:8000/secret")

    with pytest.raises(SSRFProtectionError):
        safe_fetch_url("http://169.254.169.254/latest/meta-data")


def test_safe_fetch_url_blocks_redirect_to_private() -> None:
    """A public URL redirecting to 127.0.0.1 must be caught and blocked on the redirect hop."""
    def mock_stream(request: httpx.Request, **kwargs):
        if "public.com" in str(request.url):
            # 302 redirect to loopback
            return httpx.Response(
                status_code=302,
                headers={"Location": "http://127.0.0.1:8000/stolen-token"},
                request=request,
            )
        return httpx.Response(status_code=200, content=b"forbidden", request=request)

    transport = httpx.MockTransport(mock_stream)
    with patch("app.core.ssrf_transport.SSRFSafeTransport", return_value=transport):
        with pytest.raises(SSRFProtectionError) as exc_info:
            safe_fetch_url("https://public.com/entrypoint")
        assert "Blocked access to loopback" in str(exc_info.value) or "127.0.0.1" in str(exc_info.value)


def test_safe_fetch_url_enforces_size_cap_content_length() -> None:
    """Content-Length header exceeding 15 MB must be rejected immediately."""
    oversized = DEFAULT_MAX_BYTES + 1024

    def mock_stream(request: httpx.Request, **kwargs):
        return httpx.Response(
            status_code=200,
            headers={"Content-Length": str(oversized)},
            content=b"x" * 1024,
            request=request,
        )

    transport = httpx.MockTransport(mock_stream)
    with patch("app.core.ssrf_transport.SSRFSafeTransport", return_value=transport):
        with pytest.raises(ResponseSizeExceededError) as exc_info:
            safe_fetch_url("https://example.com/huge-file.iso")
        assert "exceeds maximum allowed limit" in str(exc_info.value)


def test_safe_fetch_url_enforces_size_cap_streaming() -> None:
    """Streaming response without Content-Length that exceeds max_bytes must abort."""
    limit = 1000

    def mock_stream(request: httpx.Request, **kwargs):
        # Stream chunks totaling 2000 bytes without Content-Length
        return httpx.Response(
            status_code=200,
            content=b"A" * 2000,
            request=request,
        )

    transport = httpx.MockTransport(mock_stream)
    with patch("app.core.ssrf_transport.SSRFSafeTransport", return_value=transport):
        with pytest.raises(ResponseSizeExceededError):
            safe_fetch_url("https://example.com/stream", max_bytes=limit)


def test_safe_fetch_url_successful_fetch() -> None:
    """Legitimate HTTP response returns content, headers, and final URL."""
    expected_body = b"<!DOCTYPE html><html><body><h1>Safe Content</h1></body></html>"

    def mock_stream(request: httpx.Request, **kwargs):
        return httpx.Response(
            status_code=200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            content=expected_body,
            request=request,
        )

    transport = httpx.MockTransport(mock_stream)
    with patch("app.core.ssrf_transport.SSRFSafeTransport", return_value=transport):
        body, headers, final_url = safe_fetch_url("https://example.com/article")
        assert body == expected_body
        assert headers.get("content-type") == "text/html; charset=utf-8"
        assert "example.com" in final_url
