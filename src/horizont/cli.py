"""CLI entry point: `horizont run` and `horizont doctor`."""

from __future__ import annotations

import argparse
import asyncio
import sys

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

    args = parser.parse_args(argv)

    if args.command == "doctor":
        code = asyncio.run(run_doctor(Settings(), skip_llm=args.skip_llm))
        raise SystemExit(code)

    if args.command in (None, "run"):
        from horizont.adapters.telegram.bot import run_bot

        try:
            asyncio.run(run_bot(Settings()))
        except KeyboardInterrupt:
            print("stopped", file=sys.stderr)


if __name__ == "__main__":
    main()
