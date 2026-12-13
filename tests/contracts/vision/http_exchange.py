"""Transport types shared by Vision HTTP contract fixtures and assertions."""

from dataclasses import dataclass, field
from http import HTTPStatus

import httpx

from src.application.vision.analyzer import ImageAnalyzer


@dataclass
class WireExchange:
    response: dict = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=lambda: {"x-request-id": "vision-request-1"})
    requests: list[httpx.Request] = field(default_factory=list)
    status: HTTPStatus = HTTPStatus.OK
    content: bytes | None = None

    def reply(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.content is not None:
            return httpx.Response(self.status, content=self.content, headers=self.headers)
        return httpx.Response(self.status, json=self.response, headers=self.headers)


@dataclass(frozen=True)
class AnalyzerContract:
    analyzer: ImageAnalyzer
    model: str
    privacy_headers: dict[str, str] = field(default_factory=dict)
