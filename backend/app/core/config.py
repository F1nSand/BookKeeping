from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    db_url: SecretStr | None = None
    wx_appid: str = ""
    wx_secret: SecretStr | None = None
    jwt_secret: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
