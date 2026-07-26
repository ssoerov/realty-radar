from __future__ import annotations

import argparse
import logging
import sys
import time
from typing import Optional, Sequence

from realty_radar.config import Config, load_config
from realty_radar.notifiers import ConsoleNotifier, TelegramNotifier
from realty_radar.notifiers.base import Notifier
from realty_radar.pipeline import Pipeline
from realty_radar.sources import build_source
from realty_radar.storage import Storage


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="realty-radar",
        description="Aggregate and rank property purchase listings.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="Run one polling cycle or the daemon")
    run.add_argument("--config", required=True, help="Path to TOML configuration")
    run.add_argument("--once", action="store_true", help="Run one cycle and exit")
    validate = subparsers.add_parser(
        "validate-config", help="Validate configuration and exit"
    )
    validate.add_argument("--config", required=True, help="Path to TOML configuration")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
    except (OSError, ValueError) as exc:
        print("Configuration error: {}".format(exc), file=sys.stderr)
        raise SystemExit(2) from None
    _configure_logging(config)

    if args.command == "validate-config":
        print(
            "Configuration is valid: {} source(s), {} profile(s)".format(
                len([source for source in config.sources if source.enabled]),
                len([profile for profile in config.profiles if profile.enabled]),
            )
        )
        return

    storage = Storage(config.app.database_path)
    try:
        pipeline = _build_pipeline(config, storage)
        if args.once:
            _run_cycle(pipeline)
            return
        logging.getLogger(__name__).info(
            "Started; polling every %s seconds", config.app.poll_interval_seconds
        )
        while True:
            _run_cycle(pipeline)
            time.sleep(config.app.poll_interval_seconds)
    except KeyboardInterrupt:
        logging.getLogger(__name__).info("Stopped")
    finally:
        storage.close()


def _build_pipeline(config: Config, storage: Storage) -> Pipeline:
    sources = [build_source(source) for source in config.sources if source.enabled]
    notifier: Notifier
    if config.telegram.enabled:
        notifier = TelegramNotifier(
            bot_token=config.telegram.bot_token,
            chat_id=config.telegram.chat_id,
            disable_notification=config.telegram.disable_notification,
        )
    else:
        notifier = ConsoleNotifier()
    return Pipeline(
        storage=storage,
        sources=sources,
        profiles=config.profiles,
        notifier=notifier,
        digest_limit=config.app.digest_limit,
    )


def _run_cycle(pipeline: Pipeline) -> None:
    stats = pipeline.run_once()
    logging.getLogger(__name__).info(
        "Cycle complete: fetched=%s new=%s duplicates=%s price_drops=%s "
        "better_offers=%s matched=%s notified=%s source_errors=%s",
        stats.fetched,
        stats.new_entities,
        stats.duplicates,
        stats.price_drops,
        stats.better_offers,
        stats.matched,
        stats.notified,
        stats.source_errors,
    )


def _configure_logging(config: Config) -> None:
    level = getattr(logging, config.app.log_level, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
