import asyncio
from pathlib import Path

import pytest
from sqlalchemy import event

from app.core.config import Settings
from app.db.session import connection_args, create_engine

URL = "postgresql+psycopg://test:secret@localhost/ledger"
PEM = "-----BEGIN CERTIFICATE-----\\nTEST\\n-----END CERTIFICATE-----"


def settings(mode, ca="", url=URL, env="test"):
    return Settings(_env_file=None, env=env, db_url=url, db_ssl_mode=mode, db_ssl_ca=ca)


@pytest.mark.parametrize("mode,expected", [
    ("disabled", "disable"), ("required", "require"),
    ("verify_ca", "verify-ca"), ("verify_identity", "verify-full"),
])
def test_connection_settings(mode, expected):
    with connection_args(settings(mode, PEM if mode.startswith("verify") else "")) as args:
        assert args["sslmode"] == expected
        assert args["connect_timeout"] == 5
        assert args["options"] == "-c timezone=UTC -c statement_timeout=8000 -c lock_timeout=5000"
        if not mode.startswith("verify"):
            assert "sslrootcert" not in args
            return
        path = Path(args["sslrootcert"])
        assert path.read_text().strip() == PEM.replace("\\n", "\n")
    assert not path.exists()


def test_engine_dispose_removes_inline_ca():
    engine = create_engine(settings("verify_identity", PEM))
    seen = []

    @event.listens_for(engine.sync_engine, "do_connect")
    def inspect_args(dialect, record, args, params):
        seen.append(Path(params["sslrootcert"]))
        raise ValueError("test stop")

    async def check():
        with pytest.raises(ValueError, match="test stop"):
            await engine.connect()
        assert seen[0].is_file()
        await engine.dispose()
        assert not seen[0].exists()

    asyncio.run(check())


def test_existing_ca_file_survives_migration(tmp_path):
    ca = tmp_path / "ca.pem"
    ca.write_text(PEM)
    with connection_args(settings("verify_identity", str(ca)), migration=True) as args:
        assert Path(args["sslrootcert"]).is_file()
        assert "statement_timeout=120000" in args["options"]
    assert ca.exists()


@pytest.mark.parametrize("cfg", [
    settings("disabled", url="mysql+asyncmy://localhost/ledger"),
    settings("required", env="production"),
    settings("verify_identity"),
    settings("verify_identity", "missing-file.pem"),
    settings("required", PEM),
    settings("verify_identity", PEM, URL + "?sslmode=disable"),
])
def test_invalid_configuration_fails_closed(cfg):
    with pytest.raises(RuntimeError) as error:
        create_engine(cfg)
    assert "secret" not in str(error.value)
