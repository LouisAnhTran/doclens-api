from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: SecretStr
    rabbitmq_url: SecretStr

    s3_endpoint: str
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str = "doclens"

    # Where the browser reaches the app. The API is served under /api on the same address.
    public_url: str = "http://localhost:5190"
    cookie_secure: bool = True
    login_secret: SecretStr  # signs the short-lived cookie used during login

    google_client_id: str
    google_client_secret: SecretStr
    google_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_token_url: str = "https://oauth2.googleapis.com/token"  # noqa: S105
    google_jwks_url: str = "https://www.googleapis.com/oauth2/v3/certs"
    google_issuer: str = "https://accounts.google.com"

    # Used only by DocLens Ops. The internal endpoint is switched off when this is empty.
    internal_api_token: SecretStr = SecretStr("")

    session_days: int = 7
    max_file_bytes: int = 10 * 1024 * 1024
    max_pages: int = 5
    daily_document_limit: int = 50

    @property
    def google_redirect_uri(self) -> str:
        return f"{self.public_url}/api/auth/google/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()
