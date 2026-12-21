"""Administrative CLI for bootstrapping admins, rotating keys, and verifying audit logs."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from app.audit.service import AuditService
from app.auth.service import AuthService
from app.config import Settings
from app.db.session import create_engine_from_settings, create_session_factory
from app.security.keys import LocalKeyProvider, rotate_keys_in_db


async def _create_admin(email: str, password: str | None, org_name: str) -> None:
    settings = Settings()
    engine = create_engine_from_settings(settings)
    sf = create_session_factory(engine)
    pw = password or getpass.getpass("Admin password (min 12 chars): ")
    try:
        async with sf() as session:
            svc = AuthService(session=session, settings=settings)
            user, org = await svc.bootstrap_admin(email=email, password=pw, org_name=org_name)
            print(f"Created admin user {user.email} (id={user.id}) in org {org.name} (id={org.id})")
    finally:
        await engine.dispose()


async def _rotate_keys() -> None:
    settings = Settings()
    engine = create_engine_from_settings(settings)
    sf = create_session_factory(engine)
    kp = LocalKeyProvider.from_settings(settings)
    try:
        async with sf() as session:
            report = await rotate_keys_in_db(session, kp)
            print(
                f"Rotated to key_id={report.target_key_id}: "
                f"credentials={report.credentials_rotated}, "
                f"project_secrets={report.project_secrets_rotated}, "
                f"skipped={report.skipped_already_current}"
            )
    finally:
        await engine.dispose()


async def _verify_audit() -> int:
    settings = Settings()
    engine = create_engine_from_settings(settings)
    sf = create_session_factory(engine)
    try:
        async with sf() as session:
            svc = AuditService(session)
            ok, count, err = await svc.verify_chain()
            if ok:
                print(f"Audit chain valid ({count} entries)")
                return 0
            print(f"Audit chain INVALID: {err}", file=sys.stderr)
            return 1
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="myengineer-admin")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_admin = sub.add_parser("create-admin", help="Bootstrap initial admin user and organization")
    p_admin.add_argument("--email", required=True)
    p_admin.add_argument("--password", default=None)
    p_admin.add_argument("--org", default="Default Organization")

    sub.add_parser("rotate-keys", help="Online idempotent key rotation for encrypted DB secrets")
    sub.add_parser("verify-audit", help="Verify tamper-evident AuditLog hash chain")

    args = parser.parse_args(argv)
    if args.cmd == "create-admin":
        asyncio.run(_create_admin(args.email, args.password, args.org))
        return 0
    if args.cmd == "rotate-keys":
        asyncio.run(_rotate_keys())
        return 0
    if args.cmd == "verify-audit":
        return asyncio.run(_verify_audit())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
