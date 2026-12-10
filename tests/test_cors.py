"""Tests for the optional, env-configured CORS support."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.main as api_main
from api.main import configure_cors, parse_cors_origins

EXTENSION_ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


def make_app(origins):
    app = FastAPI()

    @app.post("/analyze-video")
    def analyze():
        return {"ok": True}

    configure_cors(app, origins)
    return app


def preflight(client, origin):
    return client.options(
        "/analyze-video",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )


@pytest.mark.parametrize("value, expected", [
    (None, []),
    ("", []),
    ("  ,  ", []),
    ("http://localhost:8000", ["http://localhost:8000"]),
    (f" {EXTENSION_ORIGIN} , http://localhost:3000/ ",
     [EXTENSION_ORIGIN, "http://localhost:3000"]),
])
def test_parse_cors_origins(value, expected):
    assert parse_cors_origins(value) == expected


@pytest.mark.parametrize("value", [
    "*",
    "http://localhost:8000,*",
    "https://*.example.com",
    "localhost:8000",
    "ftp://example.com",
    "http://example.com/path",
])
def test_parse_cors_origins_rejects_wildcards_and_bad_origins(value):
    with pytest.raises(ValueError):
        parse_cors_origins(value)


def test_no_cors_headers_when_not_configured():
    client = TestClient(make_app([]))

    response = preflight(client, EXTENSION_ORIGIN)

    assert "access-control-allow-origin" not in response.headers


def test_configured_origin_is_allowed():
    client = TestClient(make_app([EXTENSION_ORIGIN]))

    response = preflight(client, EXTENSION_ORIGIN)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == EXTENSION_ORIGIN
    assert "access-control-allow-credentials" not in response.headers

    post = client.post("/analyze-video", headers={"Origin": EXTENSION_ORIGIN})
    assert post.headers["access-control-allow-origin"] == EXTENSION_ORIGIN


def test_unlisted_origin_is_not_allowed():
    client = TestClient(make_app([EXTENSION_ORIGIN]))

    response = preflight(client, "https://evil.example")

    assert response.headers.get("access-control-allow-origin") != "https://evil.example"
    post = client.post("/analyze-video", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in post.headers


def test_app_has_no_cors_by_default(monkeypatch):
    # The real app only adds CORS middleware when CORS_ORIGINS is set.
    if parse_cors_origins(__import__("os").getenv("CORS_ORIGINS")):
        pytest.skip("CORS_ORIGINS is set in this environment")
    names = [m.cls.__name__ for m in api_main.app.user_middleware]
    assert "CORSMiddleware" not in names
