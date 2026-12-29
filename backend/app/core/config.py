from functools import lru_cache
from ipaddress import ip_network
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    docs_enabled: bool | None = None
    cors_origins: list[str] = Field(default_factory=list)
    db_url: SecretStr | None = None
    db_ssl_mode: Literal["disabled", "required", "verify_ca", "verify_identity"] = "disabled"
    db_ssl_ca: str = ""
    wx_appid: str = ""
    wx_secret: SecretStr | None = None
    jwt_secret: SecretStr | None = None
    connect_timeout: int = Field(default=5, ge=2, le=120)
    pool_size: int = Field(default=4, ge=1, le=32)
    max_overflow: int = Field(default=2, ge=0, le=32)
    pool_timeout: float = Field(default=3, gt=0)
    pool_recycle: int = Field(default=900, gt=0)
    statement_timeout_ms: int = Field(default=8000, gt=0)
    forwarded_allow_ips: str = ""
    login_rate_limit: int = Field(default=0, ge=0)
    mcp_enabled: bool = True
    mcp_allow_delete: bool = False
    mcp_rate_limit: int = Field(default=60, ge=0)
    mcp_public_url: str = ""
    mcp_allowed_hosts: list[str] = Field(default_factory=list)

    def validate_database(self) -> None:
        if self.db_url:
            try:
                url = make_url(self.db_url.get_secret_value())
            except (ArgumentError, ValueError):
                raise RuntimeError("Invalid DB_URL") from None
            if url.drivername != "postgresql+psycopg":
                raise RuntimeError("DB_URL must use postgresql+psycopg")
            if set(url.query) - {"application_name"}:
                raise RuntimeError("Use separate DB settings for TLS and connection options")
            if self.env == "production" and (not url.host or url.host.startswith("/") or self.db_ssl_mode != "verify_identity"):
                raise RuntimeError("Production requires a PostgreSQL host and DB_SSL_MODE=verify_identity")
            if self.db_ssl_mode.startswith("verify") and not self.db_ssl_ca.strip():
                raise RuntimeError("DB_SSL_CA is required for verification")
            if self.db_ssl_ca.strip() and not self.db_ssl_mode.startswith("verify"):
                raise RuntimeError("DB_SSL_CA requires certificate verification")

    def validate_startup(self) -> None:
        self.validate_database()
        if self.env == "production":
            if self.debug or "*" in self.cors_origins:
                raise RuntimeError("Production requires debug off and explicit CORS origins")
            if not self.db_url or not self.wx_appid.strip() or not self.wx_secret or not self.wx_secret.get_secret_value():
                raise RuntimeError("Production requires DB_URL and WeChat credentials")
            if not self.jwt_secret or len(self.jwt_secret.get_secret_value().encode()) < 32:
                raise RuntimeError("Production requires a JWT signing key of at least 32 bytes")
            proxies = [value.strip() for value in self.forwarded_allow_ips.split(",") if value.strip()]
            try:
                for proxy in proxies:
                    if ip_network(proxy, strict=False).prefixlen == 0:
                        raise ValueError
            except ValueError:
                raise RuntimeError("Production requires specific proxy IPs or networks") from None
            if self.login_rate_limit and not proxies:
                raise RuntimeError("Configure the trusted reverse proxy before enabling login rate limits")


@lru_cache
def get_settings() -> Settings:
    return Settings()
