"""Bid Portal command line.

    python main.py scan [--mock | --offline] [--days N] [--no-enrich]
    python main.py brief [--date YYYY-MM-DD]
    python main.py serve [--host 127.0.0.1] [--port 8000] [--no-scheduler]
    python main.py daily [--mock]          # scan + brief once (for cron / Task Scheduler)
    python main.py schedule                # stay running and scan every morning
    python main.py estimate ID [--cost 1=12.50] [--freight 1=20] [--freight-total 45]
                              [--market 1=14.99] [--qty 1=10] [--type 1=hvac_filters] [--csv FILE]
                              exit code: 0 PASS, 4 REVIEW, 3 REJECT/INCOMPLETE
    python main.py service-estimate ID [--work-type services] [--wage-rule SCA] [--set-aside yes]
                              [--options 4] [--escalation 3] [--beat 98000]
                              [--add "labor:Janitor"] [--hours 1=2080] [--wage 1=15.40] [--fringe 1=5.36]
                              [--amount 2=1200] [--category 2=subcontractor] [--ss 2=yes] [--csv FILE]
                              exit code: 0 PASS, 4 REVIEW, 3 REJECT/INCOMPLETE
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


def _pairs(values: list[str] | None, name: str) -> dict[int, str]:
    out: dict[int, str] = {}
    for raw in values or []:
        line, sep, value = raw.partition("=")
        if not sep or not line.strip().isdigit():
            raise ValueError(f"--{name} must look like LINE=VALUE, for example --{name} 1=12.50 (got {raw!r})")
        out[int(line)] = value.strip()
    return out


def _money(value: float | None) -> str:
    return "" if value is None else f"${value:,.2f}"


def cmd_estimate(args: argparse.Namespace) -> int:
    from app import repository as repo
    from app.config import get_settings
    from app.db import get_conn
    from app.schemas import EstimateLineIn, ProductType
    from app.services import estimator

    settings = get_settings()
    try:
        costs = _pairs(args.cost, "cost")
        freights = _pairs(args.freight, "freight")
        qtys = _pairs(args.qty, "qty")
        types = _pairs(args.type, "type")
        markets = _pairs(args.market, "market")
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    with get_conn() as conn:
        detail = repo.get_opportunity(conn, args.id)
        if detail is None:
            print(f"No opportunity with id {args.id}. Find ids on the dashboard or with the API.", file=sys.stderr)
            return 1
        est = repo.get_estimate(conn, args.id, settings)
        if est is None:
            est = repo.create_estimate(conn, args.id, estimator.seed_lines(detail), settings=settings)
            print(f"Created an estimate with {len(est.lines)} line(s) from the notice.")
        by_no = {line.line_no: line for line in est.lines}
        unknown = sorted((set(costs) | set(freights) | set(qtys) | set(types) | set(markets)) - set(by_no))
        if unknown:
            print(f"Unknown line number(s): {unknown}. This estimate has lines 1-{len(est.lines)}.", file=sys.stderr)
            return 2
        updates = {}
        try:
            for no, line in by_no.items():
                data = line.model_dump(exclude={"id", "line_no"})
                if no in costs:
                    data["supplier_unit_cost"] = float(costs[no].replace("$", "").replace(",", "")) if costs[no] else None
                if no in freights:
                    data["freight"] = float(freights[no].replace("$", "").replace(",", "")) if freights[no] else None
                if no in qtys:
                    data["quantity"] = float(qtys[no].replace(",", "")) if qtys[no] else None
                if no in types:
                    data["product_type"] = ProductType(types[no])
                if no in markets:
                    data["market_unit_price"] = float(markets[no].replace("$", "").replace(",", "")) if markets[no] else None
                if any(no in d for d in (costs, freights, qtys, types, markets)):
                    updates[line.id] = EstimateLineIn(**data)
            inputs = None
            if args.freight_total is not None:
                freight = args.freight_total if args.freight_total >= 0 else None
                inputs = est.inputs.model_copy(update={"freight_quoted": freight})
        except ValueError as exc:
            print(f"Bad value: {exc}", file=sys.stderr)
            print(f"Product types: {', '.join(t.value for t in ProductType)}", file=sys.stderr)
            return 2
        if updates or inputs is not None:
            est = repo.save_estimate(conn, args.id, inputs, updates, settings=settings)

    r = est.result
    print(f"{detail.title}")
    print(f"  {detail.solicitation_number or detail.notice_id} · due {detail.response_deadline or '-'}")
    print()
    print(f"{'#':>2}  {'CLIN':<6} {'Description':<30} {'Qty':>7} {'Type':<19} {'Cost/unit':>10} {'Market low':>10}"
          f" {'Unit price':>11} {'Extended':>11} {'Margin':>7}")
    for line, p in zip(est.lines, r.lines):
        desc = (p.description[:29] + "…") if len(p.description) > 30 else p.description
        qty = f"{p.quantity:g}" if p.quantity else "?"
        cost = _money(line.supplier_unit_cost) or "?"
        unit = _money(p.unit_price) + ("*" if p.price_basis == "market" else "")
        margin = f"{p.margin_pct:.1f}%" if p.margin_pct is not None else ""
        print(f"{p.line_no:>2}  {p.clin:<6} {desc:<30} {qty:>7} {p.product_type.value:<19} {cost:>10}"
              f" {_money(p.market_unit_price) or '-':>10} {unit:>11} {_money(p.line_total):>11} {margin:>7}")
    if any(p.price_basis == "market" for p in r.lines):
        print(f"  * priced {settings.market_undercut_pct:g}% under the market low")
    print()
    print(f"Bid total {_money(r.price_total)}   cost {_money(r.cost_total)}   card fee {_money(r.card_fee)}"
          f"   profit {_money(r.net_profit)}   margin {r.margin_pct:.1f}% (floor {r.floor_pct:g}%)")
    print(f"VERDICT: {r.verdict.value}")
    for reason in r.reasons:
        print(f"  - {reason}")
    for warning in r.warnings:
        print(f"  ! {warning}")
    if args.csv:
        if r.verdict.value not in ("PASS", "REVIEW"):
            print("Quote sheet not written: the estimate has not passed.", file=sys.stderr)
            return 1
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            fh.write(estimator.quote_sheet_csv(r))
        note = " (flagged for review: under the floor, bid only if it is worth it)" if r.verdict.value == "REVIEW" else ""
        print(f"Quote sheet written to {args.csv}{note}")
    return {"PASS": 0, "REVIEW": 4}.get(r.verdict.value, 3)


def _num(value: str) -> float | None:
    value = value.replace("$", "").replace(",", "").strip()
    return float(value) if value else None


def _yes(value: str) -> bool:
    v = value.strip().lower()
    if v in ("yes", "y", "true", "1", "on"):
        return True
    if v in ("no", "n", "false", "0", "off", ""):
        return False
    raise ValueError(f"expected yes or no, got {value!r}")


def cmd_service_estimate(args: argparse.Namespace) -> int:
    from app import repository as repo
    from app.config import get_settings
    from app.db import get_conn
    from app.schemas import ServiceCategory, ServiceLineIn, WageRule, WorkType
    from app.services import service_estimator

    settings = get_settings()
    try:
        fields = {
            "hours": _pairs(args.hours, "hours"),
            "wage_rate": _pairs(args.wage, "wage"),
            "fringe_rate": _pairs(args.fringe, "fringe"),
            "amount": _pairs(args.amount, "amount"),
        }
        categories = _pairs(args.category, "category")
        ss = _pairs(args.ss, "ss")
        clins = _pairs(args.clin, "clin")
        descs = _pairs(args.desc, "desc")
        adds = []
        for raw in args.add or []:
            cat, _, desc = raw.partition(":")
            adds.append(ServiceLineIn(category=ServiceCategory(cat.strip()), description=desc.strip()))
        work_type = WorkType(args.work_type) if args.work_type else None
        wage_rule = WageRule(args.wage_rule) if args.wage_rule else None
        set_aside = _yes(args.set_aside) if args.set_aside is not None else None
    except ValueError as exc:
        print(exc, file=sys.stderr)
        print(f"Categories: {', '.join(c.value for c in ServiceCategory)}. Work types: "
              f"{', '.join(w.value for w in WorkType)}. Wage rules: {', '.join(w.value for w in WageRule)}.",
              file=sys.stderr)
        return 2

    with get_conn() as conn:
        detail = repo.get_opportunity(conn, args.id)
        if detail is None:
            print(f"No opportunity with id {args.id}. Find ids on the dashboard or with the API.", file=sys.stderr)
            return 1
        est = repo.get_service_estimate(conn, args.id, settings)
        if est is None:
            est = repo.create_service_estimate(conn, args.id, service_estimator.seed_lines(detail),
                                               service_estimator.default_inputs(detail), settings=settings)
            print(f"Created a service estimate with {len(est.lines)} line(s). Fill in hours, wages and amounts.")
        for line in adds:
            est = repo.add_service_line(conn, args.id, line, settings=settings)
        by_no = {line.line_no: line for line in est.lines}
        touched = set(categories) | set(ss) | set(clins) | set(descs)
        for d in fields.values():
            touched |= set(d)
        unknown = sorted(touched - set(by_no))
        if unknown:
            print(f"Unknown line number(s): {unknown}. This estimate has lines 1-{len(est.lines)}.", file=sys.stderr)
            return 2
        updates = {}
        try:
            for no in sorted(touched):
                line = by_no[no]
                data = line.model_dump(exclude={"id", "line_no"})
                for key, values in fields.items():
                    if no in values:
                        data[key] = _num(values[no])
                if no in categories:
                    data["category"] = ServiceCategory(categories[no])
                if no in ss:
                    data["similarly_situated"] = _yes(ss[no])
                if no in clins:
                    data["clin"] = clins[no]
                if no in descs:
                    data["description"] = descs[no]
                updates[line.id] = ServiceLineIn(**data)
            changes = {}
            if work_type is not None:
                changes["work_type"] = work_type
            if wage_rule is not None:
                changes["wage_rule"] = wage_rule
            if set_aside is not None:
                changes["set_aside"] = set_aside
            if args.options is not None:
                changes["option_years"] = args.options
            if args.escalation is not None:
                changes["escalation_pct"] = args.escalation if args.escalation >= 0 else None
            if args.beat is not None:
                changes["price_to_beat"] = args.beat if args.beat > 0 else None
            inputs = est.inputs.model_validate({**est.inputs.model_dump(), **changes}) if changes else None
        except ValueError as exc:
            print(f"Bad value: {exc}", file=sys.stderr)
            return 2
        if updates or inputs is not None:
            est = repo.save_service_estimate(conn, args.id, inputs, updates, settings=settings)

    r = est.result
    i = est.inputs
    print(f"{detail.title}")
    print(f"  {detail.solicitation_number or detail.notice_id} · due {detail.response_deadline or '-'}")
    print(f"  {i.work_type.value.replace('_', ' ')} · wage rule {i.wage_rule.value} · "
          f"{'set-aside' if i.set_aside else 'not a set-aside'} · {i.option_years} option year(s) at "
          f"{r.escalation_pct:g}%")
    print()
    print(f"{'#':>2}  {'CLIN':<6} {'Type':<14} {'Description':<28} {'Hours':>7} {'Wage':>8} {'Fringe':>8}"
          f" {'Amount':>11} {'Cost/hr':>8} {'Rate/hr':>8} {'Base year':>11}")
    for line, p in zip(est.lines, r.lines):
        desc = (p.description[:27] + "…") if len(p.description) > 28 else p.description
        labor = line.category == ServiceCategory.LABOR
        cat = line.category.value + ("*" if line.similarly_situated and line.category == ServiceCategory.SUBCONTRACTOR else "")
        print(f"{p.line_no:>2}  {p.clin:<6} {cat:<14} {desc:<28}"
              f" {(f'{line.hours:g}' if line.hours is not None else '?') if labor else '':>7}"
              f" {(_money(line.wage_rate) or '?') if labor else '':>8}"
              f" {(_money(line.fringe_rate) or '?') if labor else '':>8}"
              f" {'' if labor else (_money(line.amount) or '?'):>11}"
              f" {_money(p.cost_per_hour):>8} {_money(p.billing_rate):>8} {_money(p.base_price):>11}")
    if any(l.similarly_situated and l.category == ServiceCategory.SUBCONTRACTOR for l in est.lines):
        print("  * SDVOSB (similarly situated) sub")
    print()
    print(f"Base-year cost: labor {_money(r.labor_cost)} + overhead {_money(r.overhead)} + subs "
          f"{_money(r.subcontract_cost)} + materials {_money(r.materials_cost)} + equipment {_money(r.equipment_cost)}"
          f" + other {_money(r.other_cost)} + G&A {_money(r.ga)}"
          + (f" + bond {_money(r.bond_premium)}" if r.bond_required else "") + f" = {_money(r.base_cost)}")
    for label, price, cost in zip(r.year_labels, r.year_prices, r.year_costs):
        print(f"  {label:<14} price {_money(price):>13}   cost {_money(cost):>13}")
    print(f"Contract total {_money(r.price_total)}   cost {_money(r.cost_total)}   profit {_money(r.net_profit)}"
          f"   margin {r.margin_pct:.1f}% (floor {r.floor_pct:g}%)")
    los = f"{r.los_pct:.1f}%" if r.los_pct is not None else "over 100%"
    print(f"Paid to non-SDVOSB subs: {los} (limit {r.los_limit_pct:g}%)")
    if r.min_passing_base_price:
        print(f"Base-year price needed to pass: {_money(r.min_passing_base_price)}")
    print(f"VERDICT: {r.verdict.value}")
    for reason in r.reasons:
        print(f"  - {reason}")
    for warning in r.warnings:
        print(f"  ! {warning}")
    if args.csv:
        if r.verdict.value not in ("PASS", "REVIEW"):
            print("Quote sheet not written: the estimate has not passed.", file=sys.stderr)
            return 1
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            fh.write(service_estimator.quote_sheet_csv(r))
        note = " (flagged for review: under the floor, bid only if it is worth it)" if r.verdict.value == "REVIEW" else ""
        print(f"Quote sheet written to {args.csv}{note}")
    return {"PASS": 0, "REVIEW": 4}.get(r.verdict.value, 3)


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

    est = sub.add_parser("estimate", help="price an opportunity with the fixed rules (PASS / REVIEW / REJECT)")
    est.add_argument("id", type=int, help="opportunity id (the number in /opportunities/ID)")
    est.add_argument("--cost", action="append", metavar="LINE=COST", help="supplier unit cost for a line")
    est.add_argument("--freight", action="append", metavar="LINE=AMOUNT", help="quoted freight for a line")
    est.add_argument("--freight-total", type=float, metavar="AMOUNT",
                     help="one freight quote for the whole order (-1 clears it)")
    est.add_argument("--market", action="append", metavar="LINE=PRICE",
                     help="lowest delivered unit price a buyer can see (GSA Advantage, distributor site, Amazon Business)")
    est.add_argument("--qty", action="append", metavar="LINE=QTY", help="set a line's quantity")
    est.add_argument("--type", action="append", metavar="LINE=TYPE", help="set a line's product type")
    est.add_argument("--csv", metavar="FILE", help="write the quote sheet (only on PASS or REVIEW)")
    est.set_defaults(func=cmd_estimate)

    svc = sub.add_parser("service-estimate",
                         help="price a service or construction job: labor, subs, materials, equipment")
    svc.add_argument("id", type=int, help="opportunity id (the number in /opportunities/ID)")
    svc.add_argument("--work-type", choices=["services", "specialty_trade", "general_construction"])
    svc.add_argument("--wage-rule", choices=["SCA", "DBA", "none"])
    svc.add_argument("--set-aside", metavar="yes|no", help="limits on subcontracting apply")
    svc.add_argument("--options", type=int, metavar="N", help="number of option years (0-9)")
    svc.add_argument("--escalation", type=float, metavar="PCT", help="raise per option year (-1 uses the default)")
    svc.add_argument("--beat", type=float, metavar="AMOUNT",
                     help="incumbent's base-year price from USAspending (0 clears it)")
    svc.add_argument("--add", action="append", metavar="CATEGORY:DESCRIPTION",
                     help="add a line: labor, subcontractor, materials, equipment or other")
    svc.add_argument("--hours", action="append", metavar="LINE=HOURS", help="labor hours in the base year")
    svc.add_argument("--wage", action="append", metavar="LINE=RATE", help="hourly wage from the wage determination")
    svc.add_argument("--fringe", action="append", metavar="LINE=RATE", help="hourly fringe / health & welfare")
    svc.add_argument("--amount", action="append", metavar="LINE=AMOUNT", help="base-year cost of a non-labor line")
    svc.add_argument("--category", action="append", metavar="LINE=CATEGORY", help="change a line's type")
    svc.add_argument("--ss", action="append", metavar="LINE=yes|no", help="sub is an SDVOSB (similarly situated)")
    svc.add_argument("--clin", action="append", metavar="LINE=CLIN", help="set a line's CLIN")
    svc.add_argument("--desc", action="append", metavar="LINE=TEXT", help="set a line's description")
    svc.add_argument("--csv", metavar="FILE", help="write the quote sheet (only on PASS or REVIEW)")
    svc.set_defaults(func=cmd_service_estimate)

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
