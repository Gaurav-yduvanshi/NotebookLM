"""
worker/ingestion/ssrf_transport.py
==================================
Worker-side re-export for socket-level SSRF transport and safe URL fetchers.
"""
from app.core.ssrf_transport import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_REDIRECTS,
    DEFAULT_READ_TIMEOUT,
    ResponseSizeExceededError,
    SSRFProtectionError,
    SSRFSafeAsyncNetworkBackend,
    SSRFSafeAsyncTransport,
    SSRFSafeSyncNetworkBackend,
    SSRFSafeTransport,
    async_resolve_and_validate_hostname,
    resolve_and_validate_hostname,
    safe_fetch_url,
    safe_fetch_url_async,
    validate_ip_address,
    validate_target_url,
)

__all__ = [
    "SSRFProtectionError",
    "ResponseSizeExceededError",
    "validate_ip_address",
    "validate_target_url",
    "resolve_and_validate_hostname",
    "async_resolve_and_validate_hostname",
    "SSRFSafeSyncNetworkBackend",
    "SSRFSafeAsyncNetworkBackend",
    "SSRFSafeTransport",
    "SSRFSafeAsyncTransport",
    "safe_fetch_url",
    "safe_fetch_url_async",
    "DEFAULT_MAX_BYTES",
    "DEFAULT_CONNECT_TIMEOUT",
    "DEFAULT_READ_TIMEOUT",
    "DEFAULT_MAX_REDIRECTS",
]
