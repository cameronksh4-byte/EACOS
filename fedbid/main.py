"""fedbid command line.

    python main.py scan [--mock | --offline] [--days N] [--no-enrich]
    python main.py brief [--date YYYY-MM-DD]
    python main.py serve [--host 127.0.0.1] [--port 8000] [--no-scheduler]
    python main.py daily [--mock]          # scan + brief once (for cron / Task Scheduler)
    python main.py schedule                # stay running and scan every morning
    python main.py init-db | quota | purge-mock
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # httpx logs full request URLs at INFO, which would include the SAM api_key.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def cmd_scan(args: argparse.Namespace) -> int:
    from app.config import get_settings
    from app.services.scanner import run_scan

    settings = get_settings()
    mode = "offline" if args.offline else "mock" if args.mock else "live"
    if mode == "live" and not settings.has_sam_key:
        print("SAM_API_KEY is not set in .env. Run with --mock to test with sample notices.", file=sys.stderr)
        return 2
    result = run_scan(mode=mode, days=args.days, enrich=not args.no_enrich, settings=settings)
    print(f"Scan ({mode}) finished.")
    print(f"  SAM.gov calls: {result.sam_calls}   USAspending calls: {result.usaspending_calls}")
    print(f"  notices fetched: {result.fetched}   new: {result.new}   amendments: {result.amendments}"
          f"   already seen: {result.duplicates}")
    print(f"  passed filter: {result.filtered_in}   descriptions fetched: {result.descriptions_fetched}"
          f"   enriched: {result.enriched}")
    for err in result.errors:
        print(f"  ! {err}")
    if args.brief:
        return cmd_brief(argparse.Namespace(date=None))
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    from app.services.daily_brief import generate_brief

    brief_date = date.fromisoformat(args.date) if args.date else None
    result = generate_brief(brief_date)
    print(f"Briefing for {result.brief_date}: {result.count} opportunities")
    print(f"  {result.md_path}")
    print(f"  {result.html_path}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from app.config import get_settings
    from app.web.main import create_app

    settings = get_settings()
    app = create_app(settings, start_scheduler=not args.no_scheduler)
    print(f"Dashboard: http://{args.host}:{args.port}   (API docs at /docs)")
    if not settings.has_sam_key:
        print("SAM_API_KEY not set: use 'Mock' scans from the dashboard until your key activates.")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cmd_daily(args: argparse.Namespace) -> int:
    from app.services.scheduler import daily_job

    outcome = daily_job(mode="mock" if args.mock else None)
    if outcome.get("skipped"):
        print("Another daily run is already in progress.")
        return 1
    print(f"Daily run ({outcome['mode']}): {outcome['new']} new opportunities. Briefing: {outcome['brief']}")
    for err in outcome["errors"]:
        print(f"  ! {err}")
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    from app.services.scheduler import run_blocking

    run_blocking()
    return 0


def cmd_init_db(args: argparse.Namespace) -> int:
    from app.config import get_settings
    from app.db import init_db

    version = init_db()
    print(f"Database ready at {get_settings().database_path} (schema v{version})")
    return 0


def cmd_quota(args: argparse.Namespace) -> int:
    from app import repository as repo
    from app.config import get_settings
    from app.db import get_conn

    settings = get_settings()
    with get_conn() as conn:
        used = repo.get_usage(conn, "sam")
        usa = repo.get_usage(conn, "usaspending")
    print(f"SAM.gov key: {'set' if settings.has_sam_key else 'NOT SET'}")
    print(f"SAM.gov calls today (UTC): {used} of {settings.sam_daily_call_limit}"
          f" ({max(0, settings.sam_daily_call_limit - used)} left)")
    print(f"USAspending calls today: {usa}")
    return 0


def cmd_purge_mock(args: argparse.Namespace) -> int:
    from app import repository as repo
    from app.db import get_conn

    with get_conn() as conn:
        removed = repo.delete_mock_data(conn)
    print(f"Removed {removed} sample (mock) opportunities.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="main.py", description="Federal research & bid management for VA product buys.")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="search SAM.gov, filter, enrich with USAspending")
    group = scan.add_mutually_exclusive_group()
    group.add_argument("--mock", action="store_true", help="sample SAM notices + live USAspending (no SAM key needed)")
    group.add_argument("--offline", action="store_true", help="sample SAM notices + sample award history (no network)")
    scan.add_argument("--days", type=int, help="look back this many days (default SAM_LOOKBACK_DAYS)")
    scan.add_argument("--no-enrich", action="store_true", help="skip analysis and USAspending lookups")
    scan.add_argument("--brief", action="store_true", help="write today's briefing after the scan")
    scan.set_defaults(func=cmd_scan)

    brief = sub.add_parser("brief", help="write briefings/YYYY-MM-DD_briefing.md and .html")
    brief.add_argument("--date", help="briefing date (YYYY-MM-DD), default today")
    brief.set_defaults(func=cmd_brief)

    serve = sub.add_parser("serve", help="run the web dashboard (and the morning scheduler)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--no-scheduler", action="store_true", help="do not schedule the morning scan")
    serve.set_defaults(func=cmd_serve)

    daily = sub.add_parser("daily", help="scan + brief once (use from cron / Task Scheduler)")
    daily.add_argument("--mock", action="store_true", help="force mock mode")
    daily.set_defaults(func=cmd_daily)

    sub.add_parser("schedule", help="stay running and do the daily scan at SCHEDULE_TIME").set_defaults(func=cmd_schedule)
    sub.add_parser("init-db", help="create or upgrade the database").set_defaults(func=cmd_init_db)
    sub.add_parser("quota", help="show today's API usage").set_defaults(func=cmd_quota)
    sub.add_parser("purge-mock", help="delete sample opportunities created by --mock").set_defaults(func=cmd_purge_mock)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    if getattr(args, "days", None) is not None and not 1 <= args.days <= 364:
        print("--days must be between 1 and 364", file=sys.stderr)
        return 2
    if getattr(args, "date", None):
        try:
            date.fromisoformat(args.date)
        except ValueError:
            print("--date must look like YYYY-MM-DD", file=sys.stderr)
            return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
