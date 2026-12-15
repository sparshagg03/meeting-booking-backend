"""Cognito JWT verification (no API Gateway authorizer in front of this server).

`current_user` is the FastAPI dependency. It never logs tokens or claims, and error
details never echo token contents.
"""

import re
import threading
import time

import httpx
from fastapi import Request
from jose import jwt
from jose.exceptions import ExpiredSignatureError, JWTError

from app.config import get_settings
from app.errors import ApiError
from app.schemas import User

JWKS_TTL_S = 3600.0
MIN_REFETCH_INTERVAL_S = 30.0  # throttle kid-miss refetches so forged kids cannot hammer Cognito
LEEWAY_S = 60
_DEV_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict[str, dict]]] = {}  # jwks_url -> (fetched_at, {kid: jwk})


def _issuer(region: str, pool_id: str) -> str:
    return f"https://cognito-idp.{region}.amazonaws.com/{pool_id}"


def _fetch_jwks(url: str) -> dict:
    """HTTP fetch of the JWKS document. Tests monkeypatch this."""
    resp = httpx.get(url, timeout=5.0)
    resp.raise_for_status()
    return resp.json()


def _load(url: str) -> dict[str, dict]:
    try:
        doc = _fetch_jwks(url)
    except (httpx.HTTPError, ValueError) as exc:
        raise ApiError(503, "auth_unavailable", "Could not fetch signing keys") from exc
    keys = {k["kid"]: k for k in doc.get("keys", []) if isinstance(k, dict) and "kid" in k}
    _cache[url] = (time.monotonic(), keys)
    return keys


def _get_key(url: str, kid: str) -> dict | None:
    """Return the JWK for `kid`, using the cache; on a miss, refetch once (key rotation)."""
    with _lock:
        now = time.monotonic()
        entry = _cache.get(url)
        if entry is None or now - entry[0] > JWKS_TTL_S:
            keys = _load(url)
        else:
            keys = entry[1]
            if kid not in keys and now - entry[0] >= MIN_REFETCH_INTERVAL_S:
                keys = _load(url)
        return keys.get(kid)


def clear_jwks_cache() -> None:
    with _lock:
        _cache.clear()


def _unauthorized(detail: str = "Missing or invalid bearer token") -> ApiError:
    return ApiError(401, "unauthorized", detail)


def _verify(token: str) -> dict:
    s = get_settings()
    if not s.cognito_user_pool_id or not s.cognito_app_client_id:
        raise ApiError(500, "auth_not_configured", "Cognito user pool / app client id are not configured")
    issuer = _issuer(s.cognito_region, s.cognito_user_pool_id)

    try:
        header = jwt.get_unverified_header(token)
    except JWTError:
        raise _unauthorized() from None
    kid = header.get("kid")
    if header.get("alg") != "RS256" or not isinstance(kid, str):
        raise _unauthorized()

    key = _get_key(f"{issuer}/.well-known/jwks.json", kid)
    if key is None:
        raise _unauthorized()

    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=issuer,
            options={"verify_aud": False, "require_exp": True, "require_iss": True, "leeway": LEEWAY_S},
        )
    except ExpiredSignatureError:
        raise _unauthorized("Token expired") from None
    except JWTError:
        raise _unauthorized() from None

    # Identity comes only from ID tokens: access tokens are rejected even if customised to carry email.
    use = claims.get("token_use")
    if use == "access":
        raise _unauthorized("Send the Cognito ID token, not the access token")
    ok = use == "id" and claims.get("aud") == s.cognito_app_client_id
    if not ok or not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise _unauthorized()
    return claims


def current_user(request: Request) -> User:
    s = get_settings()
    auth = request.headers.get("authorization")

    if auth is None and s.dev_auth:
        dev_email = (request.headers.get("x-dev-email") or "").strip()
        if not _DEV_EMAIL_RE.match(dev_email):
            raise _unauthorized("Missing bearer token (dev mode: send X-Dev-Email: you@example.com)")
        return User(sub="dev:" + dev_email.lower(), email=dev_email.lower(), name=None)

    if not auth:
        raise _unauthorized()
    scheme, _, token = auth.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or " " in token:
        raise _unauthorized()

    claims = _verify(token)
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        raise _unauthorized("Token has no email claim; send the Cognito ID token, not the access token")
    if claims.get("email_verified") not in (True, "true"):
        raise _unauthorized("Email address is not verified")
    name = claims.get("name")
    return User(sub=claims["sub"], email=email.strip().lower(), name=name if isinstance(name, str) else None)
