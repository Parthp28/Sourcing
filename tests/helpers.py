"""Offline test helpers: a fake requests.Session that serves recorded fixtures by URL."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from job_pulse.http import HttpClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class FakeResponse:
    def __init__(self, status: int, body: Any = None, text: str | None = None, headers: dict | None = None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self.text = text if text is not None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


class FakeSession:
    """Maps URL -> FakeResponse (or a list of responses served in order)."""

    def __init__(self, routes: dict[str, Any] | None = None):
        self.routes = dict(routes or {})
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []

    def add_fixture(self, name: str) -> "FakeSession":
        fx = fixture(name)
        self.routes[fx["url"]] = (FakeResponse(200, None, text=fx["text"]) if "text" in fx
                                  else FakeResponse(200, fx["body"]))
        return self

    def request(self, method, url, timeout=None, **kwargs):
        self.calls.append((method, url))
        route = self.routes.get(url)
        if route is None:
            return FakeResponse(404, {"error": "not found"})
        if isinstance(route, list):
            return route.pop(0) if len(route) > 1 else route[0]
        return route


def client(*fixture_names: str, routes: dict[str, Any] | None = None) -> tuple[HttpClient, FakeSession]:
    session = FakeSession(routes)
    for name in fixture_names:
        session.add_fixture(name)
    return HttpClient(session=session, sleep=lambda s: None), session
