import ssl
from unittest.mock import patch

from app.core.config import Settings
from app.db.session import build_ssl_context, create_engine


def test_ssl_disabled_returns_none():
    settings = Settings.model_validate({"env": "test", "db_ssl_mode": "disabled"})
    assert build_ssl_context(settings) is None


def test_ssl_required_encrypts_without_cert_verification():
    settings = Settings.model_validate({"env": "test", "db_ssl_mode": "required"})
    ctx = build_ssl_context(settings)
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.check_hostname is False
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_2


def test_ssl_verify_modes_configure_ca_and_hostname():
    instance = ssl.create_default_context()
    with patch("app.db.session.ssl.create_default_context", return_value=instance) as mock_ctx:
        settings = Settings.model_validate({
            "env": "test",
            "db_ssl_mode": "verify_ca",
            "db_ssl_ca": "-----BEGIN CERTIFICATE-----\\nTEST\\n-----END CERTIFICATE-----",
        })
        ctx = build_ssl_context(settings)
        assert ctx is instance
        assert ctx.check_hostname is False
        mock_ctx.assert_called_once_with(
            cadata="-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----",
        )


def test_create_engine_passes_ssl_context_when_enabled():
    settings = Settings.model_validate({
        "env": "test",
        "db_url": "mysql+asyncmy://user:pass@127.0.0.1:13306/booking?charset=utf8mb4",
        "db_ssl_mode": "required",
    })
    with patch("app.db.session.create_async_engine") as mock_engine:
        create_engine(settings)
        kwargs = mock_engine.call_args.kwargs
        assert isinstance(kwargs["connect_args"]["ssl"], ssl.SSLContext)
