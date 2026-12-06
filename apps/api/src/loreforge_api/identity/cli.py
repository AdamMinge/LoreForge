"""Operator CLI. ``python -m loreforge_api.identity.cli bootstrap-owner --help``.

There are no default credentials: the owner password is read from stdin
(``--password-stdin``) or an interactive prompt, never from arguments.
"""

import argparse
import getpass
import sys
from collections.abc import Sequence

from sqlalchemy.orm import Session

from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.identity.passwords import PasswordService
from loreforge_api.identity.service import (
    EmailAlreadyRegisteredError,
    InvalidAccountDataError,
    OwnerAlreadyExistsError,
    bootstrap_owner,
)

EXIT_OK, EXIT_REFUSED, EXIT_INVALID = 0, 1, 2


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Owner password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise InvalidAccountDataError("password")
    return first


def _bootstrap(args: argparse.Namespace) -> int:
    settings = Settings()
    try:
        password = _read_password(args.password_stdin)
    except InvalidAccountDataError:
        print("error: passwords do not match", file=sys.stderr)
        return EXIT_INVALID
    engine = make_engine(settings)
    try:
        with Session(engine) as db:
            workspace = bootstrap_owner(
                db,
                PasswordService(settings.password_hash_profile),
                email=args.email,
                password=password,
                display_name=args.display_name,
                workspace_name=args.workspace_name,
            )
            db.commit()
            print(f"Owner created. Workspace id: {workspace.id}")
            return EXIT_OK
    except OwnerAlreadyExistsError:
        print("error: an owner workspace already exists; nothing changed", file=sys.stderr)
        return EXIT_REFUSED
    except EmailAlreadyRegisteredError:
        print("error: an account with this e-mail already exists", file=sys.stderr)
        return EXIT_REFUSED
    except InvalidAccountDataError as exc:
        print(f"error: invalid {exc.field} (passwords need 12-1024 characters)", file=sys.stderr)
        return EXIT_INVALID
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="loreforge-admin")
    commands = parser.add_subparsers(dest="command", required=True)
    boot = commands.add_parser("bootstrap-owner", help="create the first GM owner and workspace")
    boot.add_argument("--email", required=True)
    boot.add_argument("--display-name", required=True)
    boot.add_argument("--workspace-name", required=True)
    boot.add_argument("--password-stdin", action="store_true", help="read password from stdin")
    args = parser.parse_args(argv)
    if args.command == "bootstrap-owner":
        return _bootstrap(args)
    return EXIT_INVALID  # pragma: no cover - argparse enforces choices


if __name__ == "__main__":
    sys.exit(main())
