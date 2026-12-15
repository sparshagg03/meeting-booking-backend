"""CORS + Chrome Private Network Access preflights (no network, no AWS)."""

from fastapi.testclient import TestClient

from app.main import app, settings

PREFLIGHT = {
    "Access-Control-Request-Method": "POST",
    "Access-Control-Request-Headers": "authorization,content-type",
    "Access-Control-Request-Private-Network": "true",
}


def test_allowed_origin_gets_cors_and_private_network_ok():
    origin = settings.origins[0]
    r = TestClient(app).options("/executives/search", headers={"Origin": origin, **PREFLIGHT})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == origin
    assert r.headers["access-control-allow-private-network"] == "true"


def test_unknown_origin_is_rejected():
    # The preflight fails (400, no allow-origin), so the browser blocks the request whatever else is sent.
    r = TestClient(app).options("/executives/search", headers={"Origin": "http://evil.example", **PREFLIGHT})
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers
