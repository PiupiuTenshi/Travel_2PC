"""Thin HTTP transport that turns every failure into a typed client error.

Classification (Tanenbaum 2nd ed., Sec. 8.3.2 - RPC failure semantics):
  * timeout / connection lost      -> TransientError(ambiguous=True)
  * connection refused             -> TransientError(ambiguous=False): never sent
  * HTTP 5xx, 429                  -> TransientError
  * HTTP 404                       -> NotFoundError
  * other HTTP 4xx                 -> RejectedError (business refusal, do not retry)
"""

from __future__ import annotations

from typing import Any

import httpx

from .contracts import NotFoundError, RejectedError, TransientError


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or response.reason_phrase
    if isinstance(body, dict):
        for key in ("detail", "message", "error"):
            if key in body:
                return str(body[key])
    return str(body)[:200]


class HttpTransport:
    def __init__(self, base_url: str, timeout_s: float, *, label: str):
        self.label = label
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s),
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        )

    async def request(self, method: str, path: str, json: Any | None = None) -> Any:
        try:
            response = await self._client.request(method, path, json=json)
        except httpx.ConnectError as exc:
            raise TransientError(f"{self.label} {method} {path}: connection refused ({exc})",
                                 ambiguous=False) from exc
        except httpx.TimeoutException as exc:
            raise TransientError(f"{self.label} {method} {path}: timeout") from exc
        except httpx.TransportError as exc:
            raise TransientError(f"{self.label} {method} {path}: network error ({exc})") from exc

        status = response.status_code
        if status >= 500 or status == 429:
            raise TransientError(f"{self.label} {method} {path}: HTTP {status} {_detail(response)}",
                                 status=status)
        if status == 404:
            raise NotFoundError(f"{self.label} {method} {path}: not found",
                                status=404, detail=_detail(response))
        if status >= 400:
            detail = _detail(response)
            raise RejectedError(f"{self.label} {method} {path}: HTTP {status} {detail}",
                                status=status, detail=detail)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise TransientError(f"{self.label} {method} {path}: invalid JSON reply") from exc

    async def aclose(self) -> None:
        await self._client.aclose()
