"""Shared test doubles: canned requests.Response objects and a recording session."""

from __future__ import annotations

import json
from pathlib import Path

import requests
from requests.structures import CaseInsensitiveDict

from linkedin_scheduler.config import Config


def make_response(status: int, body: bytes | str | dict | None = b"", headers: dict | None = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    if isinstance(body, dict):
        body = json.dumps(body)
    if isinstance(body, str):
        body = body.encode()
    resp._content = body or b""
    resp.headers = CaseInsensitiveDict(headers or {})
    resp.encoding = "utf-8"
    return resp


class RecordingSession:
    """Stands in for requests.Session: records each call, replays scripted responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def _next(self):
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        return self._next()

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)


def make_config(tmp: Path) -> Config:
    return Config(
        client_id="client-id",
        client_secret="client-secret",
        redirect_uri="http://localhost:8000/callback",
        api_version="202509",
        db_path=tmp / "test.db",
    )
