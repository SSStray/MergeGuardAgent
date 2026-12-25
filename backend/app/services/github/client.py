import re
from ipaddress import ip_address
from typing import Any

import httpx

from app.core.config import settings
from app.core.origins import http_origin, same_origin


def validate_api_url(url: str | httpx.URL) -> None:
    scheme, host, _ = http_origin(url)
    allowed = {item.strip().lower() for item in settings.github_allowed_api_hosts.split(",")}
    if host in allowed:
        return
    if scheme != "https":
        raise ValueError("GitHub API hosts require HTTPS unless explicitly allowed.")

    host = host.rstrip(".")
    try:
        address = ip_address(host)
    except ValueError:
        # Block localhost names and ambiguous numeric forms such as 127.1.
        numeric = all(re.fullmatch(r"0x[0-9a-f]+|[0-9]+", part) for part in host.split("."))
        blocked = not host or host == "localhost" or host.endswith(".localhost") or numeric
    else:
        blocked = not address.is_global or address.is_multicast
    if blocked:
        raise ValueError("Local or non-public GitHub API hosts must be explicitly allowed.")


class GitHubClient:
    """Strictly read-only GitHub API client for the Python Agent execution plane.

    All external write mutations (posting PR/Issue comments, adding labels, creating/closing issues)
    are physically isolated in the Spring Boot `platform-service` control plane behind RBAC
    and content-hash-bound human approval.
    """

    def __init__(self, token: str | None = None, base_url: str | None = None) -> None:
        self.base_url = (base_url or settings.github_api_base_url).rstrip("/")
        self.token = token
        if not token and same_origin(self.base_url, settings.github_api_base_url):
            self.token = settings.github_readonly_token

    async def _check_request(self, request: httpx.Request) -> None:
        # GitHub Actions log downloads can redirect to signed storage URLs.
        validate_api_url(request.url)
        if not same_origin(request.url, self.base_url):
            request.headers.pop("Authorization", None)

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _request(self, path: str, params: dict[str, Any] | None, timeout: int) -> httpx.Response:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, event_hooks={"request": [self._check_request]}
        ) as client:
            response = await client.get(f"{self.base_url}{path}", headers=self._headers(), params=params)
            response.raise_for_status()
            return response

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return (await self._request(path, params, timeout=30)).json()

    async def get_bytes(self, path: str, params: dict[str, Any] | None = None) -> bytes:
        return (await self._request(path, params, timeout=60)).content

    async def get_repo(self, owner: str, repo: str) -> dict[str, Any]:
        return await self.get(f"/repos/{owner}/{repo}")
