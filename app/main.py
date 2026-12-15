"""FastAPI entry point: `uvicorn app.main:app --reload`."""

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import errors
from app.auth import current_user
from app.config import get_settings
from app.routers import availability, bookings, executives
from app.schemas import User

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("booking")

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    from app.db import check_account

    try:
        log.info("AWS identity: %s", check_account())
    except RuntimeError:
        raise  # wrong AWS account: refuse to start
    except Exception as e:  # an expired session should not stop the server; /health reports it
        log.warning("AWS check failed (%s). Run `aws login` if the session expired.", type(e).__name__)
    if settings.dev_auth:
        log.warning("DEV_AUTH is ON: X-Dev-Email header accepted without a token. Local testing only.")
    yield


app = FastAPI(title="Executive Meeting Booking API", version="0.1.0", lifespan=lifespan)
errors.register(app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins,  # exact matches only, never "*"
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Dev-Email"],
    # The S3-hosted frontend is a public site calling this backend on a private LAN address;
    # Chrome then sends Access-Control-Request-Private-Network. Allowed for the origins above only.
    allow_private_network=True,
)


app.include_router(executives.router)
app.include_router(availability.router)
app.include_router(bookings.router)


@app.get("/health", tags=["meta"])
def health() -> dict:
    from app.db import check_account

    out: dict = {"status": "ok"}
    try:
        check_account()
        out["aws"] = "ok"
    except Exception as e:
        out["aws"] = f"error: {type(e).__name__} (run `aws login`?)"
        out["status"] = "degraded"
    try:
        tags = httpx.get(f"{settings.ollama_url}/api/tags", timeout=3).json()
        names = {m["name"].split(":latest")[0] for m in tags.get("models", [])}
        out["ollama"] = {
            "chat": settings.ollama_chat_model in names or f"{settings.ollama_chat_model}" in names,
            "fallbackChat": settings.ollama_fallback_chat_model in names,
            "embed": settings.ollama_embed_model in names,
        }
    except Exception:
        out["ollama"] = "unreachable"
        out["status"] = "degraded"
    return out


@app.get("/me", tags=["meta"])
def me(user: User = Depends(current_user)) -> User:
    return user
