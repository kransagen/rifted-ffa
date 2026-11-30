from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from rifted.bot import RiftedBot
from rifted.config import Config, ConfigError
from rifted.db_setup import ensure_database


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("discord.gateway").setLevel(logging.WARNING)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the RIFTED FFA Discord bot.")
    parser.add_argument(
        "--setup-db",
        action="store_true",
        help="Only configure the Supabase database schema, then exit.",
    )
    args = parser.parse_args()

    try:
        config = Config.load()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        print("Copy bot/.env.example to bot/.env and fill it in.", file=sys.stderr)
        raise SystemExit(1) from None

    setup_logging(config.log_level)
    log = logging.getLogger("rifted")

    if args.setup_db:
        ok = asyncio.run(ensure_database(config))
        raise SystemExit(0 if ok else 1)

    log.info("Starting %s bot v%s", config.bot_name, RiftedBot.version)
    log.info("Minecraft server: %s", config.mc_address)

    bot = RiftedBot(config)
    try:
        bot.run(config.token, log_handler=None)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
