"""Minimal resilient HTTP client built on stdlib urllib."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class HttpResponse:
    url: str
    status: int
    headers: dict[str, str]
    body: bytes

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding, errors="replace")


class HttpError(RuntimeError):
    """Raised when an HTTP request fails after retries."""


class HttpClient:
    def __init__(self, timeout: int = 20, retries: int = 3, backoff: float = 1.0) -> None:
        self.timeout = timeout
        self.retries = max(1, retries)
        self.backoff = backoff

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> HttpResponse:
        req_headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if headers:
            req_headers.update(headers)

        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            req = urllib.request.Request(url, headers=req_headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    status = getattr(resp, "status", 200)
                    final_url = resp.geturl()
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    if max_bytes is not None:
                        cl = resp_headers.get("content-length")
                        if cl and cl.isdigit() and int(cl) > max_bytes:
                            raise HttpError(
                                f"Response exceeds size limit ({int(cl)} > {max_bytes} bytes): {url}"
                            )
                        chunks: list[bytes] = []
                        total = 0
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > max_bytes:
                                raise HttpError(
                                    f"Response stream exceeds size limit ({max_bytes} bytes): {url}"
                                )
                            chunks.append(chunk)
                        body = b"".join(chunks)
                    else:
                        body = resp.read()
                    return HttpResponse(
                        url=final_url,
                        status=status,
                        headers=resp_headers,
                        body=body,
                    )
            except urllib.error.HTTPError as exc:
                last_exc = exc
                # Do not retry deterministic 4xx errors other than 429
                if 400 <= exc.code < 500 and exc.code != 429:
                    raise HttpError(f"HTTP {exc.code} for {url}: {exc.reason}") from exc
            except HttpError:
                raise
            except Exception as exc:
                last_exc = exc

            if attempt < self.retries:
                time.sleep(self.backoff * (2 ** (attempt - 1)))

        raise HttpError(f"Failed GET {url} after {self.retries} attempts: {last_exc}") from last_exc

    def get_text(self, url: str, *, headers: dict[str, str] | None = None) -> HttpResponse:
        return self.get(url, headers=headers)

    def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> Any:
        merged = {"Accept": "application/json"}
        if headers:
            merged.update(headers)
        resp = self.get(url, headers=merged)
        return json.loads(resp.text())
