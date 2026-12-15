"""Runtime settings, read from environment variables or a local .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # AWS: default credential chain (aws login). AWS_PROFILE only if that ever changes.
    aws_region: str = "ap-south-1"
    aws_profile: str | None = None
    expected_aws_account: str = "228107396572"
    executives_table: str = "MeetingBooking-Executives"
    bookings_table: str = "MeetingBooking-Bookings"

    # Ollama
    ollama_url: str = "http://127.0.0.1:11434"  # "localhost" adds ~2 s per call on Windows (IPv6 first)
    ollama_chat_model: str = "qwen2.5:7b"
    ollama_fallback_chat_model: str = "phi3:mini"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_timeout_s: float = 60.0
    embed_floor: float = 0.30  # stage A: drop candidates below this cosine score
    embed_only_threshold: float = 0.45  # used when the chat model is unavailable
    llm_relevance_threshold: float = 0.5  # stage B: keep LLM matches at/above this
    max_candidates: int = 8

    # Google Calendar (service account key; never commit it)
    google_sa_key_path: str = "secrets/service-account.json"

    # Cognito (verified here: there is no API Gateway authorizer in front of this server)
    cognito_region: str = "ap-south-1"
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    # Local testing only: accept an X-Dev-Email header instead of a token.
    dev_auth: bool = False

    # Scheduling
    default_slot_minutes: int = 30
    min_notice_minutes: int = 60
    booking_window_days: int = 14

    # CORS: exact origins, comma-separated
    allowed_origins: str = "http://localhost:3000,http://localhost:5173"

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
