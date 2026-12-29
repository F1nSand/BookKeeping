import argparse
import asyncio
import json
import sys
from typing import cast

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.principal import Principal
from app.db.session import create_engine
from app.schemas.api_token import ApiTokenCreate, ApiTokenScope
from app.services import api_token_service


def _parse_scopes(raw: str) -> list[ApiTokenScope]:
    values = [part.strip() for part in raw.split(",") if part.strip()]
    invalid = [part for part in values if part not in {"read", "write"}]
    if invalid or not values:
        raise ValueError(f"Unsupported scopes: {raw}")
    return cast(list[ApiTokenScope], values)


async def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = create_engine(settings)
    if engine is None:
        print("DB_URL is not configured.", file=sys.stderr)
        return 1
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    actor = Principal(user_id=args.user_id)
    try:
        async with sessions() as db:
            if args.command == "create":
                body = ApiTokenCreate(
                    name=args.name,
                    scopes=_parse_scopes(args.scopes),
                    default_ledger_id=args.default_ledger_id,
                    expires_in_days=None if args.expires_in_days == 0 else args.expires_in_days,
                )
                created = await api_token_service.create_token(
                    db, actor, body, mcp_endpoint=settings.mcp_public_url.strip(),
                )
                print(json.dumps(created.model_dump(mode="json"), ensure_ascii=False, indent=2))
            elif args.command == "list":
                listing = await api_token_service.list_tokens(
                    db, actor, mcp_endpoint=settings.mcp_public_url.strip(),
                )
                print(json.dumps(listing.model_dump(mode="json"), ensure_ascii=False, indent=2))
            elif args.command == "revoke":
                await api_token_service.revoke_token(db, actor, args.token_id)
                print(json.dumps({"revoked": True, "id": args.token_id}, ensure_ascii=False))
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage MCP Personal Access Tokens")
    sub = parser.add_subparsers(dest="command", required=True)

    create_cmd = sub.add_parser("create", help="Create a new PAT (prints plaintext once)")
    create_cmd.add_argument("--user-id", type=int, required=True)
    create_cmd.add_argument("--name", required=True)
    create_cmd.add_argument("--scopes", default="read,write", help="Comma-separated: read or read,write")
    create_cmd.add_argument("--default-ledger-id", type=int, default=None)
    create_cmd.add_argument("--expires-in-days", type=int, default=90, help="0 for never expiring")

    list_cmd = sub.add_parser("list", help="List PATs for a user")
    list_cmd.add_argument("--user-id", type=int, required=True)

    revoke_cmd = sub.add_parser("revoke", help="Revoke a PAT")
    revoke_cmd.add_argument("--user-id", type=int, required=True)
    revoke_cmd.add_argument("--token-id", type=int, required=True)

    args = parser.parse_args(argv)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    return asyncio.run(_run(args), loop_factory=loop_factory)


if __name__ == "__main__":
    raise SystemExit(main())
