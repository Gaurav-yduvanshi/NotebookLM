"""
apps/api/app/core/ssrf_transport.py
===================================
Hardened Socket-Level SSRF Protection Transport for HTTP/HTTPS Requests.

Security Architecture:
1. DNS Resolution & Non-Global IP Blocking:
   - Resolves hostnames to IP addresses prior to TCP socket connection.
   - Evaluates every candidate IPv4 and IPv6 address against strict anti-SSRF filters:
     * RFC 1918 Private IPv4 (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16)
     * RFC 1122 Loopback (127.0.0.0/8) & Unspecified (0.0.0.0/8)
     * RFC 3927 Link-Local / Cloud Metadata (169.254.0.0/16, e.g. AWS/GCP 169.254.169.254)
     * RFC 6598 Carrier-Grade NAT (100.64.0.0/10)
     * RFC 5737 Documentation / Testnets (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24)
     * RFC 2544 Benchmarking (198.18.0.0/15)
     * RFC 5771 Multicast (224.0.0.0/4) & RFC 1112 Reserved (240.0.0.0/4)
     * RFC 4291 IPv6 Loopback (::1), IPv6 Link-Local (fe80::/10), IPv6 Multicast (ff00::/8)
     * RFC 4193 IPv6 Unique Local Addresses (fc00::/7)
     * IPv4-mapped IPv6 addresses (::ffff:0:0/96) recursively checked against IPv4 rules
     * Cloud metadata endpoints (169.254.169.254, fd00:ec2::254, metadata.google.internal)
     * Disallowed local/special TLDs (.local, .internal, .localhost, .lan, .onion)
2. Socket-Level DNS Pinning:
   - Sockets connect directly to the verified resolved IP address, eliminating TOCTOU
     DNS rebinding vulnerabilities where a benign IP is resolved first but a private
     IP is connected to subsequently.
   - For HTTPS connections, SNI (`server_hostname`) and certificate verification strictly
     preserve the original domain name, and the HTTP `Host` header is preserved.
3. Safe Redirect Chain Inspection:
   - Every redirect hop is independently re-validated (scheme, hostname, DNS resolution, IP).
   - Configurable maximum redirect limit (default: 3 hops) to prevent redirect loops.
4. Response Size Limits & Streaming Cap:
   - Evaluates `Content-Length` header upfront (rejects if > 15 MB).
   - Streams response bytes with an active counter, aborting immediately if payload
     exceeds 15 MB even with chunked transfer encoding or missing `Content-Length`.
5. Strict Timeouts:
   - Enforces separate connect (5s) and read (15s) deadlines to mitigate slowloris attacks.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Any, Iterable, Sequence
from urllib.parse import urlparse

import httpcore
from httpcore._backends.sync import SyncStream
import httpx
import structlog

log = structlog.get_logger(__name__)

# Default limits
DEFAULT_MAX_BYTES: int = 15 * 1024 * 1024  # 15 MB response size cap
DEFAULT_CONNECT_TIMEOUT: float = 5.0        # 5 seconds connect timeout
DEFAULT_READ_TIMEOUT: float = 15.0          # 15 seconds read timeout
DEFAULT_MAX_REDIRECTS: int = 3              # Maximum 3 redirect hops

# Explicitly disallowed hostnames and suffixes
FORBIDDEN_HOST_SUFFIXES: tuple[str, ...] = (
    ".local",
    ".localhost",
    ".internal",
    ".lan",
    ".home.arpa",
    ".onion",
    ".corp",
)

EXPLICIT_FORBIDDEN_HOSTS: frozenset[str] = frozenset({
    "localhost",
    "metadata.google.internal",
    "instance-data",
    "metadata",
})

# Specific cloud metadata IPs
FORBIDDEN_METADATA_IPS: frozenset[str] = frozenset({
    "169.254.169.254",
    "169.254.170.2",
    "fd00:ec2::254",
})


class SSRFProtectionError(Exception):
    """Raised when an outbound HTTP request targets a private, loopback, or forbidden resource."""
    pass


class ResponseSizeExceededError(SSRFProtectionError):
    """Raised when an HTTP response exceeds the configured maximum byte limit."""
    pass


def validate_ip_address(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    """
    Validate that an IP address is a publicly routable, global address.
    Raises SSRFProtectionError if the IP falls into any forbidden or private range.
    """
    ip_str = str(ip_obj)

    # 1. Cloud metadata exact matches
    if ip_str in FORBIDDEN_METADATA_IPS:
        raise SSRFProtectionError(
            f"Blocked access to cloud metadata IP: {ip_str}"
        )

    # 2. IPv4-mapped IPv6 addresses (::ffff:a.b.c.d)
    if isinstance(ip_obj, ipaddress.IPv6Address):
        mapped = getattr(ip_obj, "ipv4_mapped", None)
        if mapped is not None:
            validate_ip_address(mapped)
            return

    # 3. Standard ipaddress safety checks
    if ip_obj.is_loopback:
        raise SSRFProtectionError(
            f"Blocked access to loopback IP: {ip_str}"
        )
    if ip_obj.is_private:
        raise SSRFProtectionError(
            f"Blocked access to private RFC 1918 / RFC 4193 IP: {ip_str}"
        )
    if ip_obj.is_link_local:
        raise SSRFProtectionError(
            f"Blocked access to link-local IP: {ip_str}"
        )
    if ip_obj.is_multicast:
        raise SSRFProtectionError(
            f"Blocked access to multicast IP: {ip_str}"
        )
    if ip_obj.is_reserved:
        raise SSRFProtectionError(
            f"Blocked access to reserved IP: {ip_str}"
        )
    if ip_obj.is_unspecified:
        raise SSRFProtectionError(
            f"Blocked access to unspecified IP: {ip_str}"
        )
    if not ip_obj.is_global:
        raise SSRFProtectionError(
            f"Blocked access to non-global IP: {ip_str}"
        )


def validate_target_url(url: str, allowed_schemes: Sequence[str] = ("http", "https")) -> tuple[str, str, int]:
    """
    Validate URL scheme, host, and port before initiating DNS resolution.

    Returns:
        tuple[str, str, int]: (scheme, hostname, port)
    """
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()

    if scheme not in allowed_schemes:
        raise SSRFProtectionError(
            f"Unsupported URL scheme '{scheme}'. Only {list(allowed_schemes)} are permitted."
        )

    hostname = (parsed.hostname or "").lower().strip()
    if not hostname:
        raise SSRFProtectionError(f"URL is missing a valid hostname: {url}")

    # Check forbidden hostnames
    if hostname in EXPLICIT_FORBIDDEN_HOSTS:
        raise SSRFProtectionError(f"Target host '{hostname}' is explicitly forbidden.")

    for suffix in FORBIDDEN_HOST_SUFFIXES:
        if hostname.endswith(suffix):
            raise SSRFProtectionError(
                f"Target host '{hostname}' uses forbidden domain suffix '{suffix}'."
            )

    # If hostname is an IP literal, validate IP address rules immediately
    try:
        ip_obj = ipaddress.ip_address(hostname)
        validate_ip_address(ip_obj)
    except ValueError:
        pass

    # Determine port
    if parsed.port is not None:
        port = parsed.port
    else:
        port = 443 if scheme == "https" else 80

    if port < 1 or port > 65535:
        raise SSRFProtectionError(f"Invalid target port number: {port}")

    return scheme, hostname, port


def resolve_and_validate_hostname(hostname: str, port: int) -> list[str]:
    """
    Synchronously resolve hostname via getaddrinfo and validate every returned IP.

    Returns:
        list[str]: Verified safe IP addresses.
    """
    # If hostname is already an IP literal, validate directly
    try:
        ip_obj = ipaddress.ip_address(hostname)
        validate_ip_address(ip_obj)
        return [str(ip_obj)]
    except ValueError:
        pass

    try:
        addr_info = socket.getaddrinfo(
            hostname,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise SSRFProtectionError(f"DNS resolution failed for host '{hostname}': {exc}") from exc

    if not addr_info:
        raise SSRFProtectionError(f"No DNS records found for host '{hostname}'.")

    safe_ips: list[str] = []
    for _family, _socktype, _proto, _canonname, sockaddr in addr_info:
        ip_str = sockaddr[0]
        if not isinstance(ip_str, str):
            continue
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            validate_ip_address(ip_obj)
            if ip_str not in safe_ips:
                safe_ips.append(ip_str)
        except SSRFProtectionError as exc:
            log.warning("ssrf_candidate_ip_blocked", host=hostname, ip=ip_str, reason=str(exc))
            raise

    if not safe_ips:
        raise SSRFProtectionError(
            f"Host '{hostname}' resolved to no valid global IP addresses."
        )

    return safe_ips


async def async_resolve_and_validate_hostname(hostname: str, port: int) -> list[str]:
    """
    Asynchronously resolve hostname without blocking the event loop.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, resolve_and_validate_hostname, hostname, port)


# ── Custom Sockets / Network Backends with DNS Pinning ────────────────────────

class SSRFSafeSyncNetworkBackend(httpcore.SyncBackend):
    """
    Sync HTTPCore network backend with socket-level DNS pinning and SSRF blocking.
    Connects directly to the pre-validated resolved IP address while preserving SNI.
    """

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        safe_ips = resolve_and_validate_hostname(host, port)
        pinned_ip = safe_ips[0]

        log.debug(
            "ssrf_sync_connect_pinned",
            original_host=host,
            pinned_ip=pinned_ip,
            port=port,
        )

        return super().connect_tcp(
            host=pinned_ip,
            port=port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class SSRFSafeAsyncNetworkBackend(httpcore.AnyIOBackend):
    """
    Async HTTPCore network backend with socket-level DNS pinning and SSRF blocking.
    """

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        safe_ips = await async_resolve_and_validate_hostname(host, port)
        pinned_ip = safe_ips[0]

        log.debug(
            "ssrf_async_connect_pinned",
            original_host=host,
            pinned_ip=pinned_ip,
            port=port,
        )

        return await super().connect_tcp(
            host=pinned_ip,
            port=port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


# ── Custom HTTPX Transports ───────────────────────────────────────────────────

class SSRFSafeTransport(httpx.HTTPTransport):
    """
    Synchronous HTTPX transport backed by SSRFSafeSyncNetworkBackend.
    """

    def __init__(
        self,
        verify: Any = True,
        retries: int = 0,
        **kwargs: Any,
    ) -> None:
        super().__init__(verify=verify, retries=retries, **kwargs)
        # Replace default pool with SSRF-safe pool pinning DNS at socket level
        self._pool = httpcore.ConnectionPool(
            network_backend=SSRFSafeSyncNetworkBackend(),
            ssl_context=self._pool._ssl_context,
            retries=retries,
        )


class SSRFSafeAsyncTransport(httpx.AsyncHTTPTransport):
    """
    Asynchronous HTTPX transport backed by SSRFSafeAsyncNetworkBackend.
    """

    def __init__(
        self,
        verify: Any = True,
        retries: int = 0,
        **kwargs: Any,
    ) -> None:
        super().__init__(verify=verify, retries=retries, **kwargs)
        # Replace default pool with SSRF-safe pool pinning DNS at socket level
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=SSRFSafeAsyncNetworkBackend(),
            ssl_context=self._pool._ssl_context,
            retries=retries,
        )


# ── High-Level Safe URL Fetchers ──────────────────────────────────────────────

def safe_fetch_url(
    url: str,
    max_bytes: int = DEFAULT_MAX_BYTES,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
    read_timeout: float = DEFAULT_READ_TIMEOUT,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, dict[str, str], str]:
    """
    Safely fetch a remote HTTP/HTTPS resource with socket-level SSRF protection,
    DNS pinning, response size capping, and verified redirect chains.

    Args:
        url: Target HTTP or HTTPS URL.
        max_bytes: Maximum allowed response payload size in bytes (default 15 MB).
        connect_timeout: TCP connection timeout in seconds.
        read_timeout: Response read timeout in seconds.
        max_redirects: Maximum number of redirects to follow safely.
        headers: Optional HTTP request headers.

    Returns:
        tuple[bytes, dict[str, str], str]: (response_content, response_headers, final_url)

    Raises:
        SSRFProtectionError: On private/forbidden destination, invalid scheme, or redirect violation.
        ResponseSizeExceededError: When response size exceeds `max_bytes`.
        httpx.HTTPError: On standard connection or protocol errors.
    """
    current_url = url
    redirect_count = 0
    transport = SSRFSafeTransport()
    timeout = httpx.Timeout(
        connect=connect_timeout,
        read=read_timeout,
        write=read_timeout,
        pool=connect_timeout,
    )
    req_headers = {
        "User-Agent": "NotebookLM-Clone-Ingest/1.0 (+https://github.com/notebooklm-clone)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    if headers:
        req_headers.update(headers)

    while True:
        # Pre-validate URL before every hop
        validate_target_url(current_url)

        with httpx.Client(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
        ) as client:
            with client.stream("GET", current_url, headers=req_headers) as response:
                # Handle redirects manually to enforce SSRF validation at every hop
                if response.status_code in (301, 302, 303, 307, 308):
                    redirect_count += 1
                    if redirect_count > max_redirects:
                        raise SSRFProtectionError(
                            f"Exceeded maximum allowed redirects ({max_redirects}) for URL: {url}"
                        )
                    location = response.headers.get("Location")
                    if not location:
                        raise SSRFProtectionError("Redirect response missing 'Location' header.")

                    # Resolve relative redirect URLs against current URL
                    from urllib.parse import urljoin
                    next_url = urljoin(current_url, location)
                    log.info(
                        "ssrf_safe_redirect_followed",
                        from_url=current_url,
                        to_url=next_url,
                        hop=redirect_count,
                    )
                    current_url = next_url
                    continue

                response.raise_for_status()

                # Upfront Content-Length check
                content_length_hdr = response.headers.get("Content-Length")
                if content_length_hdr and content_length_hdr.isdigit():
                    cl = int(content_length_hdr)
                    if cl > max_bytes:
                        raise ResponseSizeExceededError(
                            f"Response Content-Length ({cl} bytes) exceeds maximum allowed limit of {max_bytes} bytes."
                        )

                # Stream response chunks to strictly enforce size cap
                chunks: list[bytes] = []
                total_bytes = 0
                for chunk in response.iter_bytes(chunk_size=65536):
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise ResponseSizeExceededError(
                            f"Response payload exceeded maximum allowed limit of {max_bytes} bytes during streaming."
                        )
                    chunks.append(chunk)

                body = b"".join(chunks)
                resp_headers = dict(response.headers)
                return body, resp_headers, str(response.url)


async def safe_fetch_url_async(
    url: str,
    max_bytes: int = DEFAULT_MAX_BYTES,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
    read_timeout: float = DEFAULT_READ_TIMEOUT,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, dict[str, str], str]:
    """
    Asynchronously fetch a remote HTTP/HTTPS resource with socket-level SSRF protection.
    """
    current_url = url
    redirect_count = 0
    transport = SSRFSafeAsyncTransport()
    timeout = httpx.Timeout(
        connect=connect_timeout,
        read=read_timeout,
        write=read_timeout,
        pool=connect_timeout,
    )
    req_headers = {
        "User-Agent": "NotebookLM-Clone-Ingest/1.0 (+https://github.com/notebooklm-clone)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    if headers:
        req_headers.update(headers)

    while True:
        validate_target_url(current_url)

        async with httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
        ) as client:
            async with client.stream("GET", current_url, headers=req_headers) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    redirect_count += 1
                    if redirect_count > max_redirects:
                        raise SSRFProtectionError(
                            f"Exceeded maximum allowed redirects ({max_redirects}) for URL: {url}"
                        )
                    location = response.headers.get("Location")
                    if not location:
                        raise SSRFProtectionError("Redirect response missing 'Location' header.")

                    from urllib.parse import urljoin
                    next_url = urljoin(current_url, location)
                    log.info(
                        "ssrf_safe_async_redirect_followed",
                        from_url=current_url,
                        to_url=next_url,
                        hop=redirect_count,
                    )
                    current_url = next_url
                    continue

                response.raise_for_status()

                content_length_hdr = response.headers.get("Content-Length")
                if content_length_hdr and content_length_hdr.isdigit():
                    cl = int(content_length_hdr)
                    if cl > max_bytes:
                        raise ResponseSizeExceededError(
                            f"Response Content-Length ({cl} bytes) exceeds limit of {max_bytes} bytes."
                        )

                chunks: list[bytes] = []
                total_bytes = 0
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise ResponseSizeExceededError(
                            f"Response payload exceeded limit of {max_bytes} bytes during streaming."
                        )
                    chunks.append(chunk)

                body = b"".join(chunks)
                resp_headers = dict(response.headers)
                return body, resp_headers, str(response.url)
