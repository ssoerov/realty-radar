from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import NoReturn, Optional, Sequence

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
    status = subparsers.add_parser(
        "status", help="Show database metrics and the latest polling result"
    )
    status.add_argument("--config", required=True, help="Path to TOML configuration")
    status.add_argument(
        "--json", action="store_true", help="Print machine-readable JSON"
    )
    doctor = subparsers.add_parser(
        "doctor", help="Validate configuration, adapters and SQLite"
    )
    doctor.add_argument("--config", required=True, help="Path to TOML configuration")
    doctor.add_argument(
        "--json", action="store_true", help="Print machine-readable JSON"
    )
    healthcheck = subparsers.add_parser(
        "healthcheck", help="Check SQLite and freshness of the latest polling cycle"
    )
    healthcheck.add_argument(
        "--config", required=True, help="Path to TOML configuration"
    )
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

    if args.command == "doctor":
        _run_doctor(config, json_output=args.json)
        return

    try:
        storage = Storage(config.app.database_path)
    except (OSError, sqlite3.Error) as exc:
        print("Storage error: {}".format(exc), file=sys.stderr)
        raise SystemExit(1) from None
    try:
        if args.command == "status":
            _show_status(config, storage, json_output=args.json)
            return
        if args.command == "healthcheck":
            _run_healthcheck(config, storage)
            return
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
        "better_offers=%s matched=%s notified=%s source_errors=%s "
        "notification_errors=%s",
        stats.fetched,
        stats.new_entities,
        stats.duplicates,
        stats.price_drops,
        stats.better_offers,
        stats.matched,
        stats.notified,
        stats.source_errors,
        stats.notification_errors,
    )


def _show_status(config: Config, storage: Storage, json_output: bool) -> None:
    profile_ids = [profile.id for profile in config.profiles if profile.enabled]
    latest = storage.latest_run()
    metrics = storage.operational_metrics(profile_ids)
    payload = {
        "database": str(config.app.database_path),
        "database_check": storage.quick_check(),
        "enabled_sources": len([source for source in config.sources if source.enabled]),
        "enabled_profiles": len(profile_ids),
        "metrics": metrics,
        "latest_run": asdict(latest) if latest is not None else None,
    }
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return
    print("Database: {} ({})".format(payload["database"], payload["database_check"]))
    print("Sources: {enabled_sources}; profiles: {enabled_profiles}".format(**payload))
    print(
        "Entities: {entities}; offers: {offers}; events: {events}; "
        "pending notifications: {pending_notifications}".format(**metrics)
    )
    if latest is None:
        print("Latest run: never")
    else:
        print(
            "Latest run: {status} at {finished_at}".format(
                status=latest.status,
                finished_at=latest.finished_at,
            )
        )
        source_errors = int(latest.stats.get("source_errors", 0))
        notification_errors = int(latest.stats.get("notification_errors", 0))
        if source_errors or notification_errors:
            print(
                "Latest errors: sources={}; notifications={}".format(
                    source_errors, notification_errors
                )
            )
        if latest.error:
            print("Latest failure: {}".format(latest.error))


def _run_doctor(config: Config, json_output: bool) -> None:
    checks = {
        "configuration": "ok",
        "sources": "ok",
        "database": "not checked",
    }
    storage: Optional[Storage] = None
    try:
        for source in config.sources:
            if source.enabled:
                build_source(source)
        storage = Storage(config.app.database_path)
        checks["database"] = storage.quick_check()
        if checks["database"] != "ok":
            raise RuntimeError(
                "SQLite quick_check returned '{}'".format(checks["database"])
            )
    except (OSError, sqlite3.Error, TypeError, ValueError, RuntimeError) as exc:
        if json_output:
            print(
                json.dumps(
                    {"ok": False, "checks": checks, "error": str(exc)},
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        else:
            print("Doctor failed: {}".format(exc), file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        if storage is not None:
            storage.close()
    payload = {
        "ok": True,
        "checks": checks,
        "enabled_sources": len([source for source in config.sources if source.enabled]),
        "enabled_profiles": len(
            [profile for profile in config.profiles if profile.enabled]
        ),
    }
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    else:
        print(
            "Doctor OK: configuration, {} source(s), SQLite".format(
                payload["enabled_sources"]
            )
        )


def _run_healthcheck(config: Config, storage: Storage) -> None:
    if storage.quick_check() != "ok":
        _fail_healthcheck("SQLite quick_check failed")
    latest = storage.latest_run()
    if latest is None:
        _fail_healthcheck("no completed polling cycle")
    if latest.status == "failed":
        _fail_healthcheck("latest polling cycle failed: {}".format(latest.error))
    try:
        finished_at = datetime.fromisoformat(latest.finished_at)
    except ValueError:
        _fail_healthcheck("latest polling timestamp is invalid")
        return
    if finished_at.tzinfo is None:
        _fail_healthcheck("latest polling timestamp has no timezone")
    age_seconds = (datetime.now(timezone.utc) - finished_at).total_seconds()
    if age_seconds < -60:
        _fail_healthcheck("latest polling timestamp is in the future")
    if age_seconds > config.app.health_max_age_seconds:
        _fail_healthcheck(
            "latest polling cycle is stale ({:.0f}s > {}s)".format(
                age_seconds, config.app.health_max_age_seconds
            )
        )
    print(
        "healthy: latest run {} ({:.0f}s ago)".format(
            latest.status, max(0, age_seconds)
        )
    )


def _fail_healthcheck(message: str) -> NoReturn:
    print("unhealthy: {}".format(message), file=sys.stderr)
    raise SystemExit(1)


def _configure_logging(config: Config) -> None:
    level = getattr(logging, config.app.log_level, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
