from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./aria.db"
    cors_origins: str = "http://localhost:5173"
    api_host: str = "127.0.0.1"
    time_zone: str = "UTC"
    local_model: str = ""
    local_model_port: int = Field(default=8086, ge=1, le=65535)

    model_config = SettingsConfigDict(env_file=".env", env_prefix="ARIA_")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

