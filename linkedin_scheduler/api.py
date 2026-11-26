"""Thin client for the three LinkedIn endpoints this tool needs.

Errors are classified here; the retry/fail policy is applied by the worker:
  * APIError(status=429 or 5xx) -> .retryable is True
  * APIError(any other status)  -> permanent (401 is handled specially upstream)
  * NetworkError                -> request may or may not have reached LinkedIn
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from .config import IMAGES_INIT_URL, POSTS_URL, RESTLI_PROTOCOL_VERSION, USERINFO_URL
from .little_text import escape_little_text

DEFAULT_TIMEOUT = (10, 60)  # (connect, read) seconds; image uploads can be slow


class LinkedInError(Exception):
    """Base class for API-call failures."""


class NetworkError(LinkedInError):
    """No HTTP response (DNS, connection reset, timeout...)."""


class APIError(LinkedInError):
    def __init__(self, status: int, message: str, retry_after: int | None = None):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.status == 429 or 500 <= self.status <= 599

    @classmethod
    def from_response(cls, resp: requests.Response, context: str) -> "APIError":
        body = (resp.text or "").strip().replace("\n", " ")
        if len(body) > 500:
            body = body[:500] + "..."
        retry_after = None
        header = resp.headers.get("Retry-After")
        if header and header.strip().isdigit():
            retry_after = int(header.strip())
        return cls(resp.status_code, f"{context}: {body or resp.reason or 'no body'}", retry_after)


def build_post_body(
    author_urn: str,
    text: str,
    visibility: str,
    image_urn: str | None = None,
    alt_text: str | None = None,
    images: list[tuple[str, str | None]] | None = None,
) -> dict[str, Any]:
    """`images` is [(image_urn, alt_text), ...]. One image is sent as content.media,
    two or more as content.multiImage (LinkedIn allows 2-20)."""
    if images is None:
        images = [(image_urn, alt_text)] if image_urn else []
    body: dict[str, Any] = {
        "author": author_urn,
        "commentary": escape_little_text(text),
        "visibility": visibility,
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    def entry(urn: str, alt: str | None) -> dict[str, str]:
        item = {"id": urn}
        if alt:
            item["altText"] = alt
        return item

    if len(images) == 1:
        body["content"] = {"media": entry(*images[0])}
    elif len(images) > 1:
        body["content"] = {"multiImage": {"images": [entry(urn, alt) for urn, alt in images]}}
    return body


class LinkedInClient:
    def __init__(
        self,
        access_token: str,
        api_version: str,
        session: requests.Session | None = None,
        timeout: tuple[float, float] = DEFAULT_TIMEOUT,
    ):
        self._token = access_token
        self._api_version = api_version
        self._session = session or requests.Session()
        self._timeout = timeout

    def _auth_header(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def _rest_headers(self) -> dict[str, str]:
        return {
            **self._auth_header(),
            "LinkedIn-Version": self._api_version,
            "X-Restli-Protocol-Version": RESTLI_PROTOCOL_VERSION,
            "Content-Type": "application/json",
        }

    def _send(self, context: str, method: str, url: str, **kwargs: Any) -> requests.Response:
        try:
            resp = self._session.request(method, url, timeout=self._timeout, **kwargs)
        except requests.RequestException as exc:
            raise NetworkError(f"{context}: {type(exc).__name__}: {exc}") from exc
        if not 200 <= resp.status_code < 300:
            raise APIError.from_response(resp, context)
        return resp

    def userinfo(self) -> dict[str, Any]:
        """GET /v2/userinfo (OpenID Connect). `sub` is the member id for the author URN."""
        resp = self._send("userinfo", "GET", USERINFO_URL, headers=self._auth_header())
        return resp.json()

    def upload_image(self, owner_urn: str, path: Path | str) -> str:
        """initializeUpload, then PUT the raw bytes. Returns the urn:li:image:... URN."""
        init = self._send(
            "images.initializeUpload",
            "POST",
            IMAGES_INIT_URL,
            headers=self._rest_headers(),
            json={"initializeUploadRequest": {"owner": owner_urn}},
        )
        try:
            value = init.json()["value"]
            upload_url, image_urn = value["uploadUrl"], value["image"]
        except (ValueError, KeyError, TypeError) as exc:
            raise APIError(init.status_code, f"unexpected initializeUpload response: {init.text[:300]}") from exc

        data = Path(path).read_bytes()
        self._send(
            "image upload PUT",
            "PUT",
            upload_url,
            headers={**self._auth_header(), "Content-Type": "application/octet-stream"},
            data=data,
        )
        return image_urn

    def create_post(
        self,
        author_urn: str,
        text: str,
        visibility: str,
        image_urn: str | None = None,
        alt_text: str | None = None,
        images: list[tuple[str, str | None]] | None = None,
    ) -> str:
        """POST /rest/posts. Returns the post URN from the x-restli-id header.

        Success is 201 with an empty body; there is no JSON to parse.
        """
        resp = self._send(
            "posts.create",
            "POST",
            POSTS_URL,
            headers=self._rest_headers(),
            json=build_post_body(author_urn, text, visibility, image_urn, alt_text, images=images),
        )
        post_urn = resp.headers.get("x-restli-id")
        if post_urn is None or not post_urn.strip():
            # 2xx without an id: the post may exist, so this must not be retried.
            raise APIError(
                resp.status_code,
                "posts.create returned success but no x-restli-id header; "
                "check your feed before re-adding",
            )
        return post_urn

    def delete_post(self, post_urn: str) -> None:
        """DELETE /rest/posts/{urn}. Success is 204 No Content."""
        self._send(
            "posts.delete",
            "DELETE",
            f"{POSTS_URL}/{quote(post_urn, safe='')}",
            headers=self._rest_headers(),
        )
