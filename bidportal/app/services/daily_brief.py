"""Daily micro-contract briefing.

Writes ``briefings/YYYY-MM-DD_briefing.md`` and a matching ``.html`` file, and
records them in the ``briefings`` table so the dashboard can show the latest
one. Everything comes from the local database: generating a brief never
spends SAM.gov quota.
"""
from __future__ import annotations

import html as html_lib
import math
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import markdown as md_lib

from app import repository as repo
from app.config import Settings, get_settings
from app.db import get_conn
from app.schemas import AwardBenchmark, BenchmarkSummary, SourcingAnalysis


@dataclass
class BriefResult:
    brief_date: str
    md_path: Path
    html_path: Path
    count: int
    markdown: str
    html_fragment: str


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def money(value: Optional[float]) -> str:
    return "—" if value is None else f"${value:,.2f}" if value < 1000 else f"${value:,.0f}"


def _md_escape(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def days_left(deadline: Optional[str], today: date) -> str:
    if not deadline:
        return "no deadline listed"
    try:
        due = datetime.fromisoformat(deadline.replace("Z", "+00:00")).date()
    except ValueError:
        return deadline
    delta = (due - today).days
    if delta < 0:
        return f"{due.isoformat()} (closed)"
    if delta == 0:
        return f"{due.isoformat()} (**due today**)"
    return f"{due.isoformat()} ({delta} day{'s' if delta != 1 else ''} left)"


def band_of(estimate: Optional[float], settings: Settings) -> str:
    if estimate is None:
        return "unpriced"
    if estimate <= settings.micro_purchase_threshold:
        return "micro"
    if estimate <= settings.simplified_acquisition_threshold:
        return "sap"
    return "large"


# ---------------------------------------------------------------------------
# RFQ email
# ---------------------------------------------------------------------------


def rfq_email(row: sqlite3.Row, analysis: Optional[SourcingAnalysis], distributor: str, settings: Settings) -> str:
    """Plain-text quote request to a distributor's government/reseller desk."""
    deadline = (row["response_deadline"] or "")[:10]
    sol = row["solicitation_number"] or row["notice_id"]
    # Ask for pricing two business days before the VA deadline.
    need_by = ""
    if deadline:
        try:
            due = date.fromisoformat(deadline)
            need = due - timedelta(days=2)
            while need.weekday() >= 5:
                need -= timedelta(days=1)
            need_by = need.strftime("%A, %B %d").replace(" 0", " ")
        except ValueError:
            need_by = ""

    lines = [
        f"Subject: RFQ – SDVOSB Reseller Pricing – {sol}" + (f" – Due {deadline}" if deadline else ""),
        "",
        f"To: {distributor} – Government / Reseller Sales Desk",
        "",
        "Hello,",
        "",
        f"{settings.company_name} is a Service-Disabled Veteran-Owned Small Business preparing a quote for the "
        f"Department of Veterans Affairs (solicitation {sol}). Please quote the following items:",
        "",
    ]
    items = analysis.line_items if analysis else []
    if items:
        for item in items[:25]:
            parts = [f"- {item.clin + ': ' if item.clin else ''}{item.description}"]
            extra = []
            if item.quantity:
                extra.append(f"Qty {item.quantity:g} {item.unit}".strip())
            if item.part_number:
                extra.append(f"P/N {item.part_number}")
            if item.nsn:
                extra.append(f"NSN {item.nsn}")
            if item.brand:
                extra.append(f"Brand {item.brand}")
            lines.append(parts[0] + (f" ({'; '.join(extra)})" if extra else ""))
        if analysis and analysis.brand_name_or_equal:
            lines.append("- The solicitation allows brand name OR EQUAL; please include equal products where you have them.")
    else:
        lines.append(f"- {row['title']} (see the attached solicitation for the full item list)")

    place = ", ".join(p for p in (row["pop_city"], row["pop_state"], row["pop_zip"]) if p)
    lines += [
        "",
        "For each line, please confirm:",
        "1. Your best government reseller (SDVOSB) unit price and price-break quantities.",
        "2. Stock on hand and lead time to delivery.",
        f"3. Freight to the VA facility{(' in ' + place) if place else ''} (FOB Destination), and whether you can "
        "BLIND drop-ship (our company name and the VA PO number on the packing slip, no pricing or your invoice in the box).",
        "4. Manufacturer name, manufacturer business size, and country of origin (TAA / Buy American).",
        "5. Quote validity period (we need at least 30 days).",
        "",
        f"We need your quote by {need_by}." if need_by else "Please reply as soon as you can.",
        "",
        "Thank you,",
    ]
    signature = [
        settings.company_contact_name,
        settings.company_name,
        "SDVOSB" + (f" | UEI {settings.company_uei}" if settings.company_uei else "")
        + (f" | CAGE {settings.company_cage}" if settings.company_cage else ""),
        settings.company_phone,
        settings.company_email,
        settings.company_address,
    ]
    lines += [s for s in signature if s]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Brief sections
# ---------------------------------------------------------------------------


def _benchmark_section(benchmarks: list[AwardBenchmark], summary: BenchmarkSummary) -> list[str]:
    out = ["**Historical price check (USAspending.gov):**", ""]
    if not benchmarks:
        out += ["No matching VA awards found for this NAICS/PSC in the lookback window.", ""]
        return out
    out += [
        "| Awarded | Vendor | Amount | Est. unit price | Match |",
        "|---|---|---|---|---|",
    ]
    for b in benchmarks:
        vendor = _md_escape(b.recipient_name)
        if b.url:
            vendor = f"[{vendor}]({b.url})"
        out.append(
            f"| {b.start_date or '—'} | {vendor} | {money(b.award_amount)} | {money(b.est_unit_price)} | "
            f"{_md_escape(b.match_basis)} |"
        )
    out.append("")
    bits = [f"Median award {money(summary.median_amount)} (range {money(summary.min_amount)}–{money(summary.max_amount)})"]
    if summary.median_unit_price is not None:
        bits.append(f"median estimated unit price {money(summary.median_unit_price)}")
    if summary.incumbents:
        bits.append("recent winners: " + ", ".join(summary.incumbents[:3]))
    out += ["; ".join(bits) + ".", ""]
    return out


def _sourcing_section(analysis: Optional[SourcingAnalysis]) -> list[str]:
    out = ["**Recommended sourcing:**", ""]
    if analysis is None:
        return out + ["Not analysed yet (run a scan).", ""]
    for rank, dist in enumerate(analysis.distributors[:3], start=1):
        out.append(f"{rank}. **{dist.name}** ({dist.url}) – {', '.join(dist.reasons)}. {dist.drop_ship}")
    out += ["", f"*Drop-ship:* {analysis.drop_ship_note}", ""]
    if analysis.line_items:
        out.append(f"*Line items found:* {len(analysis.line_items)}"
                   + (f", total quantity {analysis.total_quantity:g}" if analysis.total_quantity else ""))
        out.append("")
    if analysis.nmr_flags:
        out.append("**Compliance notes:**")
        out.append("")
        icon = {"alert": "🛑", "warning": "⚠️", "info": "ℹ️"}
        for flag in analysis.nmr_flags:
            out.append(f"- {icon.get(flag.level, '•')} **{flag.title}.** {flag.detail}")
        out.append("")
    return out


def _item_section(
    conn: sqlite3.Connection, row: sqlite3.Row, settings: Settings, today: date, index: int
) -> list[str]:
    analysis = SourcingAnalysis.model_validate_json(row["analysis_json"]) if row["analysis_json"] else None
    benchmarks = repo.get_benchmarks(conn, row["id"])
    summary = repo.summarize_benchmarks(benchmarks)
    mock = " *(sample data)*" if row["is_mock"] else ""
    link = row["ui_link"] or ""
    title = f"[{_md_escape(row['title'])}]({link})" if link else _md_escape(row["title"])
    estimate = row["estimated_value"]
    out = [
        f"### {index}. {title}{mock}",
        "",
        f"- **Solicitation:** {row['solicitation_number'] or row['notice_id']}"
        f" · {row['notice_type'] or 'Notice'}"
        + (f" · amended {row['amendment_count']}×" if row["amendment_count"] else ""),
        f"- **Set-aside:** {row['set_aside_desc'] or row['set_aside_code'] or 'None / full and open'}",
        f"- **Office:** {row['office'] or row['sub_agency']}",
        f"- **Deliver to:** {', '.join(p for p in (row['pop_city'], row['pop_state'], row['pop_zip']) if p) or '—'}",
        f"- **Posted:** {row['posted_date'] or '—'} · **Respond by:** {days_left(row['response_deadline'], today)}",
        f"- **NAICS / PSC:** {row['naics'] or '—'} / {row['psc'] or '—'} · **Relevance:** {row['relevance_score']:.0f}"
        + (f" ({row['matched_terms']})" if row["matched_terms"] else ""),
        f"- **Estimated value:** {money(estimate)}"
        + (" (median of past VA awards; confirm against the item list)" if estimate is not None else ""),
        "",
    ]
    out += _benchmark_section(benchmarks, summary)
    out += _sourcing_section(analysis)
    distributor = analysis.distributors[0].name if analysis and analysis.distributors else "Distributor"
    out += [
        f"**Draft RFQ email to {distributor}:**",
        "",
        "```text",
        rfq_email(row, analysis, distributor, settings),
        "```",
        "",
        "---",
        "",
    ]
    return out


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def build_markdown(conn: sqlite3.Connection, settings: Settings, brief_date: date) -> tuple[str, int]:
    # Window: notices posted in the last BRIEF_WINDOW_HOURS (rounded up to whole days).
    since = brief_date - timedelta(days=max(1, math.ceil(settings.brief_window_hours / 24)))
    rows = repo.recent_opportunities(conn, since.isoformat(), settings.brief_max_items)

    groups: dict[str, list[sqlite3.Row]] = {"micro": [], "sap": [], "unpriced": [], "large": [], "sources": []}
    for row in rows:
        if row["ptype"] == "r":
            groups["sources"].append(row)
        else:
            groups[band_of(row["estimated_value"], settings)].append(row)

    counts = repo.pipeline_counts(conn)
    last = repo.latest_scan_run(conn)
    quota_used = repo.get_usage(conn, "sam")

    out = [
        f"# Daily Bid Briefing – {brief_date.strftime('%A, %B %d, %Y').replace(' 0', ' ')}",
        "",
        f"*{settings.company_name} · VA & federal product opportunities posted since {since.isoformat()} "
        f"· micro-purchase threshold {money(settings.micro_purchase_threshold)}, "
        f"simplified acquisition threshold {money(settings.simplified_acquisition_threshold)}*",
        "",
        "## Summary",
        "",
        f"- **{len(rows)}** open opportunities in the window: {len(groups['micro'])} micro-purchase, "
        f"{len(groups['sap'])} simplified acquisition, {len(groups['unpriced'])} not yet priced, "
        f"{len(groups['sources'])} sources sought"
        + (f", {len(groups['large'])} above the simplified threshold" if groups["large"] else "") + ".",
        "- **Pipeline:** " + " · ".join(f"{k} {v}" for k, v in counts.items()),
        f"- **SAM.gov calls used today:** {quota_used} of {settings.sam_daily_call_limit}",
    ]
    if last:
        out.append(
            f"- **Last scan:** {last['finished_at'] or last['started_at']} ({last['mode']}) – "
            f"{last['new']} new, {last['amendments']} amendments, {last['duplicates']} already seen"
        )
        if last["errors"]:
            out.append(f"- **Scan warnings:** {len(last['errors'])} (see the dashboard)")
    if any(r["is_mock"] for r in rows):
        out.append("- ⚠️ This brief includes **sample (mock) notices**. Run `python main.py purge-mock` "
                   "once your SAM.gov key is active.")
    out.append("")

    if not rows:
        out += ["No new matching opportunities in the window. Run `python main.py scan` "
                "(or `scan --mock` to test).", ""]

    sections = [
        ("micro", "Top micro-purchases (estimated under {mpt})"),
        ("sap", "Simplified acquisitions ({mpt} – {sat})"),
        ("unpriced", "Not yet priced (no history found)"),
        ("large", "Above the simplified acquisition threshold"),
        ("sources", "Sources sought / market research (answer these to shape future set-asides)"),
    ]
    index = 1
    for key, heading in sections:
        if not groups[key]:
            continue
        out += [
            "## " + heading.format(mpt=money(settings.micro_purchase_threshold),
                                   sat=money(settings.simplified_acquisition_threshold)),
            "",
        ]
        for row in groups[key]:
            out += _item_section(conn, row, settings, brief_date, index)
            index += 1

    out += [
        "*Generated by Bid Portal from SAM.gov and USAspending.gov data. Compliance notes are reminders, "
        "not legal advice; the solicitation and the contracting officer control.*",
        "",
    ]
    return "\n".join(out), len(rows)


HTML_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:960px;margin:2rem auto;padding:0 16px;
line-height:1.5;color:#1b2430;background:#fff}}
h1{{font-size:1.6rem}} h2{{border-bottom:2px solid #d8dee8;padding-bottom:.25rem;margin-top:2rem}}
h3{{margin-top:1.5rem}} table{{border-collapse:collapse;width:100%;font-size:.9rem;display:block;overflow-x:auto}}
th,td{{border:1px solid #d8dee8;padding:.35rem .5rem;text-align:left;vertical-align:top}}
th{{background:#f2f5f9}} pre{{background:#f6f8fa;padding:1rem;overflow-x:auto;white-space:pre-wrap}}
a{{color:#1f5fbf}} hr{{border:0;border-top:1px solid #d8dee8;margin:2rem 0}}
@media (prefers-color-scheme: dark){{body{{background:#11161d;color:#dde3ea}} th{{background:#1b232d}}
th,td{{border-color:#2c3744}} pre{{background:#1b232d}} a{{color:#7fb0ff}}}}
</style></head><body>
{body}
</body></html>
"""


def render_html(markdown_text: str) -> str:
    return md_lib.markdown(markdown_text, extensions=["tables", "fenced_code", "sane_lists"])


def generate_brief(
    brief_date: Optional[date] = None,
    settings: Optional[Settings] = None,
    db_path: Optional[Path] = None,
) -> BriefResult:
    settings = settings or get_settings()
    brief_date = brief_date or date.today()
    settings.briefings_dir.mkdir(parents=True, exist_ok=True)
    with get_conn(db_path) as conn:
        markdown_text, count = build_markdown(conn, settings, brief_date)
        fragment = render_html(markdown_text)
        stem = f"{brief_date.isoformat()}_briefing"
        md_path = settings.briefings_dir / f"{stem}.md"
        html_path = settings.briefings_dir / f"{stem}.html"
        md_path.write_text(markdown_text, encoding="utf-8")
        html_path.write_text(
            HTML_TEMPLATE.format(title=html_lib.escape(f"Daily Bid Briefing {brief_date.isoformat()}"), body=fragment),
            encoding="utf-8",
        )
        repo.upsert_briefing(conn, brief_date.isoformat(), str(md_path), str(html_path), count)
    return BriefResult(brief_date.isoformat(), md_path, html_path, count, markdown_text, fragment)


def load_brief_fragment(brief_date: str, settings: Optional[Settings] = None, db_path: Optional[Path] = None) -> Optional[str]:
    """Return the rendered HTML fragment for a stored brief (re-rendered from its Markdown)."""
    with get_conn(db_path) as conn:
        record = repo.get_briefing(conn, brief_date)
    if not record:
        return None
    path = Path(record["markdown_path"])
    if not path.exists():
        return None
    return render_html(path.read_text(encoding="utf-8"))


__all__ = ["generate_brief", "load_brief_fragment", "rfq_email", "BriefResult"]
