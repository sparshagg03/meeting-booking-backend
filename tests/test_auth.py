import base64
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jose import jwt

from app import auth
from app.config import Settings
from app.errors import register
from app.schemas import User

REGION, POOL, CLIENT = "ap-south-1", "ap-south-1_TestPool", "test-client-id"
ISS = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}"


def _b64(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


def _keypair(kid: str):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    pub = key.public_key().public_numbers()
    jwk = {"kty": "RSA", "alg": "RS256", "use": "sig", "kid": kid, "n": _b64(pub.n), "e": _b64(pub.e)}
    return pem, jwk


PEM1, JWK1 = _keypair("kid-1")
PEM2, JWK2 = _keypair("kid-2")  # "rotated" key, not in the initial JWKS


@pytest.fixture
def env(monkeypatch):
    state = {
        "settings": Settings(
            cognito_region=REGION,
            cognito_user_pool_id=POOL,
            cognito_app_client_id=CLIENT,
            dev_auth=False,
            _env_file=None,
        ),
        "jwks": {"keys": [JWK1]},
        "fetches": 0,
    }

    def fake_fetch(url):
        assert url == f"{ISS}/.well-known/jwks.json"
        state["fetches"] += 1
        return state["jwks"]

    monkeypatch.setattr(auth, "get_settings", lambda: state["settings"])
    monkeypatch.setattr(auth, "_fetch_jwks", fake_fetch)
    monkeypatch.setattr(auth, "MIN_REFETCH_INTERVAL_S", 0.0)
    auth.clear_jwks_cache()

    app = FastAPI()
    register(app)

    @app.get("/me")
    def me(user: User = Depends(auth.current_user)):
        return user.model_dump()

    state["client"] = TestClient(app)
    yield state
    auth.clear_jwks_cache()


def _token(pem=PEM1, kid="kid-1", **overrides):
    now = int(time.time())
    claims = {
        "sub": "user-123",
        "iss": ISS,
        "aud": CLIENT,
        "token_use": "id",
        "email": "Alice@Example.com",
        "email_verified": True,
        "name": "Alice",
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid})


def _get(env, token=None, headers=None):
    h = dict(headers or {})
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    return env["client"].get("/me", headers=h)


def _assert_401(r):
    assert r.status_code == 401
    body = r.json()
    assert set(body) == {"error", "detail"} and body["error"] == "unauthorized"
    return body


def test_valid_id_token(env):
    r = _get(env, _token())
    assert r.status_code == 200
    assert r.json() == {"sub": "user-123", "email": "alice@example.com", "name": "Alice"}


def test_jwks_is_cached(env):
    assert _get(env, _token()).status_code == 200
    assert _get(env, _token()).status_code == 200
    assert env["fetches"] == 1


def test_access_token_rejected_no_email(env):
    tok = _token(token_use="access", aud=None, client_id=CLIENT, email=None, name=None)
    body = _assert_401(_get(env, tok))
    assert "ID token" in body["detail"]


def test_access_token_wrong_client_id(env):
    tok = _token(token_use="access", aud=None, client_id="other", email=None)
    _assert_401(_get(env, tok))


def test_access_token_with_email_still_rejected(env):
    # Even if a pre-token trigger adds email to access tokens, only ID tokens carry identity.
    tok = _token(token_use="access", aud=None, client_id=CLIENT)
    assert "ID token" in _assert_401(_get(env, tok))["detail"]


@pytest.mark.parametrize("verified", [False, "false", None])
def test_unverified_email_rejected(env, verified):
    body = _assert_401(_get(env, _token(email_verified=verified)))
    assert "not verified" in body["detail"]


def test_email_verified_string_true_accepted(env):
    assert _get(env, _token(email_verified="true")).status_code == 200


def test_wrong_issuer(env):
    _assert_401(_get(env, _token(iss="https://cognito-idp.us-east-1.amazonaws.com/other")))


def test_wrong_audience(env):
    _assert_401(_get(env, _token(aud="someone-else")))


def test_bad_token_use(env):
    _assert_401(_get(env, _token(token_use="refresh")))


def test_expired(env):
    now = int(time.time())
    body = _assert_401(_get(env, _token(iat=now - 7200, exp=now - 600)))
    assert body["detail"] == "Token expired"


def test_within_leeway_accepted(env):
    assert _get(env, _token(exp=int(time.time()) - 10)).status_code == 200


def test_bad_signature(env):
    # Signed with key 2 but claims kid-1.
    _assert_401(_get(env, _token(pem=PEM2, kid="kid-1")))


def test_tampered_payload(env):
    h, p, s = _token().split(".")
    other_p = _token(email="mallory@example.com").split(".")[1]
    _assert_401(_get(env, f"{h}.{other_p}.{s}"))


def test_unknown_kid_refetches_exactly_once(env):
    assert _get(env, _token()).status_code == 200
    assert env["fetches"] == 1
    _assert_401(_get(env, _token(pem=PEM2, kid="kid-2")))
    assert env["fetches"] == 2


def test_key_rotation_picked_up(env):
    assert _get(env, _token()).status_code == 200
    env["jwks"] = {"keys": [JWK1, JWK2]}
    assert _get(env, _token(pem=PEM2, kid="kid-2")).status_code == 200
    assert env["fetches"] == 2


def test_refetch_throttled(env, monkeypatch):
    monkeypatch.setattr(auth, "MIN_REFETCH_INTERVAL_S", 3600.0)
    assert _get(env, _token()).status_code == 200
    _assert_401(_get(env, _token(pem=PEM2, kid="kid-2")))
    assert env["fetches"] == 1


@pytest.mark.parametrize("header", [None, "Bearer", "Bearer ", "Basic abc", "Bearer not.a.jwt", "Token x"])
def test_missing_or_malformed_header(env, header):
    headers = {} if header is None else {"Authorization": header}
    body = _assert_401(env["client"].get("/me", headers=headers))
    assert "not.a.jwt" not in body["detail"]


def test_not_configured(env):
    env["settings"] = env["settings"].model_copy(update={"cognito_user_pool_id": ""})
    r = _get(env, _token())
    assert r.status_code == 500
    assert r.json()["error"] == "auth_not_configured"


def test_dev_header_ignored_when_dev_auth_off(env):
    _assert_401(_get(env, headers={"X-Dev-Email": "bob@example.com"}))


def test_dev_header_accepted_when_dev_auth_on(env):
    env["settings"] = env["settings"].model_copy(update={"dev_auth": True})
    r = _get(env, headers={"X-Dev-Email": "Bob@Example.com"})
    assert r.status_code == 200
    assert r.json() == {"sub": "dev:bob@example.com", "email": "bob@example.com", "name": None}


@pytest.mark.parametrize("email", [None, "", "not-an-email", "a b@c.d"])
def test_dev_header_invalid(env, email):
    env["settings"] = env["settings"].model_copy(update={"dev_auth": True})
    _assert_401(_get(env, headers={} if email is None else {"X-Dev-Email": email}))


def test_dev_mode_works_without_cognito_config(env):
    env["settings"] = env["settings"].model_copy(
        update={"dev_auth": True, "cognito_user_pool_id": "", "cognito_app_client_id": ""}
    )
    assert _get(env, headers={"X-Dev-Email": "bob@example.com"}).status_code == 200


def test_dev_mode_does_not_bypass_bad_bearer(env):
    env["settings"] = env["settings"].model_copy(update={"dev_auth": True})
    _assert_401(_get(env, _token(aud="wrong"), headers={"X-Dev-Email": "bob@example.com"}))
    _assert_401(_get(env, "garbage", headers={"X-Dev-Email": "bob@example.com"}))


def test_dev_mode_still_verifies_real_token(env):
    env["settings"] = env["settings"].model_copy(update={"dev_auth": True})
    r = _get(env, _token(), headers={"X-Dev-Email": "bob@example.com"})
    assert r.status_code == 200 and r.json()["email"] == "alice@example.com"
