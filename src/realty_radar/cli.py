from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sqlite3
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import NoReturn, Optional, Sequence

from realty_radar.config import Config, load_config
from realty_radar.geocoding import DadataGeocoder, GeocodingService
from realty_radar.notifiers import ConsoleNotifier, TelegramNotifier
from realty_radar.notifiers.base import Notifier
from realty_radar.personalization import PersonalizedRanker
from realty_radar.pipeline import Pipeline
from realty_radar.source_access import source_access_payload
from realty_radar.sources import build_source
from realty_radar.storage import Storage
from realty_radar.web import WebApplication
from realty_radar.worker import JobWorker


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
        "doctor", help="Validate configuration, adapters and database"
    )
    doctor.add_argument("--config", required=True, help="Path to TOML configuration")
    doctor.add_argument(
        "--json", action="store_true", help="Print machine-readable JSON"
    )
    healthcheck = subparsers.add_parser(
        "healthcheck", help="Check database and freshness of the latest polling cycle"
    )
    healthcheck.add_argument(
        "--config", required=True, help="Path to TOML configuration"
    )
    web = subparsers.add_parser("web", help="Run the local profile/feedback dashboard")
    web.add_argument("--config", required=True, help="Path to TOML configuration")
    web.add_argument("--host", default="", help="Override web.host")
    web.add_argument("--port", type=int, default=0, help="Override web.port")
    worker = subparsers.add_parser("worker", help="Process durable background jobs")
    worker.add_argument("--config", required=True, help="Path to TOML configuration")
    worker.add_argument("--once", action="store_true", help="Process at most one job")
    worker.add_argument("--worker-id", default="", help="Stable worker identifier")
    train = subparsers.add_parser(
        "train", help="Train personalized ranking models from feedback"
    )
    train.add_argument("--config", required=True, help="Path to TOML configuration")
    train.add_argument("--profile", default="", help="Train only this profile id")
    access = subparsers.add_parser(
        "source-access", help="Show official integration access registry"
    )
    access.add_argument(
        "--json", action="store_true", help="Print machine-readable JSON"
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command == "source-access":
        _show_source_access(json_output=args.json)
        return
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
        storage = _open_storage(config)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print("Storage error: {}".format(exc), file=sys.stderr)
        raise SystemExit(1) from None
    try:
        if args.command == "status":
            _show_status(config, storage, json_output=args.json)
            return
        if args.command == "healthcheck":
            _run_healthcheck(config, storage)
            return
        if args.command == "web":
            _run_web(config, storage, args.host, args.port)
            return
        if args.command == "worker":
            _run_worker(config, storage, args.worker_id, args.once)
            return
        if args.command == "train":
            _train_models(config, storage, args.profile)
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
    geocoding = _build_geocoding(config, storage)
    personalized_ranker = _build_personalized_ranker(config, storage)
    return Pipeline(
        storage=storage,
        sources=sources,
        profiles=config.profiles,
        notifier=notifier,
        digest_limit=config.app.digest_limit,
        profile_provider=lambda: storage.effective_profiles(config.profiles),
        geocoding=geocoding,
        async_geocoding=config.geocoding.async_mode,
        personalized_ranker=personalized_ranker,
    )


def _run_cycle(pipeline: Pipeline) -> None:
    stats = pipeline.run_once()
    logging.getLogger(__name__).info(
        "Cycle complete: fetched=%s new=%s duplicates=%s price_drops=%s "
        "better_offers=%s matched=%s notified=%s source_errors=%s "
        "notification_errors=%s enrichment_errors=%s jobs_enqueued=%s",
        stats.fetched,
        stats.new_entities,
        stats.duplicates,
        stats.price_drops,
        stats.better_offers,
        stats.matched,
        stats.notified,
        stats.source_errors,
        stats.notification_errors,
        stats.enrichment_errors,
        stats.jobs_enqueued,
    )


def _show_status(config: Config, storage: Storage, json_output: bool) -> None:
    profile_ids = [profile.id for profile in config.profiles if profile.enabled]
    latest = storage.latest_run()
    metrics = storage.operational_metrics(profile_ids)
    payload = {
        "database": storage.connection.dialect,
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
    database_kind = "unknown"
    try:
        for source in config.sources:
            if source.enabled:
                build_source(source)
        storage = _open_storage(config)
        database_kind = storage.connection.dialect
        _build_geocoding(config, storage)
        checks["database"] = storage.quick_check()
        if checks["database"] != "ok":
            raise RuntimeError(
                "Database check returned '{}'".format(checks["database"])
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
            "Doctor OK: configuration, {} source(s), {}".format(
                payload["enabled_sources"], database_kind
            )
        )


def _run_healthcheck(config: Config, storage: Storage) -> None:
    if storage.quick_check() != "ok":
        _fail_healthcheck("database check failed")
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


def _open_storage(config: Config) -> Storage:
    return Storage(
        path=config.app.database_path,
        database_url=config.app.database_url,
    )


def _build_geocoding(
    config: Config,
    storage: Storage,
) -> Optional[GeocodingService]:
    if not config.geocoding.enabled:
        return None
    return GeocodingService(
        storage=storage,
        provider=DadataGeocoder(
            config.geocoding.api_key,
            config.geocoding.secret_key,
        ),
        walking_speed_kmh=config.geocoding.walking_speed_kmh,
    )


def _build_personalized_ranker(
    config: Config,
    storage: Storage,
) -> Optional[PersonalizedRanker]:
    if not config.personalization.enabled:
        return None
    return PersonalizedRanker(
        storage=storage,
        min_samples=config.personalization.min_samples,
        max_blend=config.personalization.max_blend,
        learning_rate=config.personalization.learning_rate,
        epochs=config.personalization.epochs,
    )


def _run_web(
    config: Config,
    storage: Storage,
    host: str = "",
    port: int = 0,
) -> None:
    resolved_host = host or config.web.host
    resolved_port = port or config.web.port
    if not 1 <= resolved_port <= 65535:
        raise SystemExit("Web port must be between 1 and 65535")
    if (
        resolved_host not in ("127.0.0.1", "localhost", "::1")
        and len(config.web.admin_token) < 16
    ):
        raise SystemExit(
            "Web admin token must contain at least 16 characters for external bind"
        )
    server = WebApplication(config, storage).make_server(resolved_host, resolved_port)
    logging.getLogger(__name__).info(
        "Web dashboard listening on http://%s:%s",
        resolved_host,
        resolved_port,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logging.getLogger(__name__).info("Web dashboard stopped")
    finally:
        server.server_close()


def _run_worker(
    config: Config,
    storage: Storage,
    worker_id: str,
    once: bool,
) -> None:
    resolved_worker_id = worker_id or "{}-{}".format(socket.gethostname(), os.getpid())
    worker = JobWorker(
        storage=storage,
        worker_id=resolved_worker_id,
        profiles_provider=lambda: storage.effective_profiles(config.profiles),
        geocoding=_build_geocoding(config, storage),
        personalized_ranker=_build_personalized_ranker(config, storage),
        lease_seconds=config.queue.lease_seconds,
        max_attempts=config.queue.max_attempts,
    )
    if once:
        processed = worker.process_once()
        print("processed" if processed else "queue empty")
        return
    logging.getLogger(__name__).info("Worker '%s' started", resolved_worker_id)
    while True:
        if not worker.process_once():
            time.sleep(config.queue.poll_interval_seconds)


def _train_models(config: Config, storage: Storage, profile_id: str) -> None:
    ranker = _build_personalized_ranker(config, storage)
    if ranker is None:
        raise SystemExit("Personalization is disabled")
    profiles = storage.effective_profiles(config.profiles)
    selected = [
        profile for profile in profiles if not profile_id or profile.id == profile_id
    ]
    if not selected:
        raise SystemExit("Profile '{}' not found".format(profile_id))
    for profile in selected:
        model = ranker.train(profile)
        print(
            "{}: {}".format(
                profile.id,
                "{} samples".format(model.sample_count)
                if model is not None
                else "cold start",
            )
        )


def _show_source_access(json_output: bool) -> None:
    payload = source_access_payload()
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return
    for item in payload:
        print(
            "{service}: {status} · {supported_channel}\n  {next_action}\n  {official_url}".format(
                **item
            )
        )


def _configure_logging(config: Config) -> None:
    level = getattr(logging, config.app.log_level, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
