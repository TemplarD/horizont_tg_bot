"""CLI entry point: `horizont run` and `horizont doctor`."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from horizont import __version__
from horizont.config import Settings
from horizont.doctor import run_doctor


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="horizont",
        description="Semantic search and prompt ranking for Telegram chats",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("run", help="start the Telegram bot (long polling)")

    doctor_parser = subparsers.add_parser("doctor", help="check config and providers")
    doctor_parser.add_argument("--skip-llm", action="store_true", help="do not call the LLM")

    import_parser = subparsers.add_parser(
        "import",
        help="import a Telegram Desktop JSON export",
    )
    import_parser.add_argument("--file", required=True, type=Path, help="path to result.json")
    import_parser.add_argument("--chat", default=None, help="chat id or title substring")
    import_parser.add_argument("--batch", type=int, default=64, help="messages per embedding batch")
    import_parser.add_argument(
        "--no-resume",
        action="store_true",
        help="start a new import job instead of resuming",
    )

    subparsers.add_parser("userbot-login", help="create a Telethon session (interactive)")

    userbot_parser = subparsers.add_parser(
        "userbot-backfill",
        help="read-only history backfill through a Telethon userbot",
    )
    userbot_parser.add_argument("--chat", required=True, help="chat id or @username")
    userbot_parser.add_argument("--limit", type=int, default=None, help="max messages to read")
    userbot_parser.add_argument("--since", default=None, help="ISO date, e.g. 2025-01-01")

    args = parser.parse_args(argv)

    if args.command == "doctor":
        code = asyncio.run(run_doctor(Settings(), skip_llm=args.skip_llm))
        raise SystemExit(code)

    if args.command == "import":
        from horizont.import_cli import run_import

        code = asyncio.run(
            run_import(
                Settings(),
                path=args.file,
                chat_filter=args.chat,
                batch_size=args.batch,
                resume=not args.no_resume,
            )
        )
        raise SystemExit(code)

    if args.command == "userbot-login":
        from horizont.userbot_cli import run_userbot_login

        code = asyncio.run(run_userbot_login(Settings()))
        raise SystemExit(code)

    if args.command == "userbot-backfill":
        from horizont.userbot_cli import run_userbot_backfill

        code = asyncio.run(
            run_userbot_backfill(
                Settings(),
                chat=args.chat,
                limit=args.limit,
                since=args.since,
            )
        )
        raise SystemExit(code)

    if args.command in (None, "run"):
        from horizont.adapters.telegram.bot import run_bot

        try:
            asyncio.run(run_bot(Settings()))
        except KeyboardInterrupt:
            print("stopped", file=sys.stderr)


if __name__ == "__main__":
    main()
