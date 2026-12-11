from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./aria.db"
    cors_origins: str = "http://localhost:5173"
    api_host: str = "127.0.0.1"
    time_zone: str = "UTC"
    local_model_enabled: bool = False
    local_model_name: str = "qwen3:4b-instruct-2507-q4_K_M"
    local_model_timeout_seconds: float = Field(default=25, gt=0, le=60)

    model_config = SettingsConfigDict(env_file=".env", env_prefix="ARIA_")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

