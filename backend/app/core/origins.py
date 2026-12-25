"""Use the HTTP client's URL normalization for credential boundaries."""

import re

import httpx


def http_origin(url: str | httpx.URL) -> tuple[str, str, int | None]:
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        raise ValueError("Invalid HTTP URL") from None
    host = parsed.raw_host.decode("ascii")
    if (
        parsed.scheme not in {"https", "http"}
        or parsed.userinfo
        or not re.fullmatch(r"[a-zA-Z0-9._:-]+", host)
        or (parsed.port is not None and not 1 <= parsed.port <= 65535)
    ):
        raise ValueError("Invalid HTTP origin")
    # HTTPX normalizes an explicit default port to None.
    return parsed.scheme, host.lower(), parsed.port


def same_origin(left: str | httpx.URL, right: str | httpx.URL) -> bool:
    try:
        return http_origin(left) == http_origin(right)
    except ValueError:
        return False
