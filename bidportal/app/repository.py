"""Data access functions. All SQL lives here; callers get Pydantic models."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from app.db import transaction, utcnow_iso
from app.schemas import (
    AwardBenchmark,
    BenchmarkSummary,
    BidStatus,
    Contact,
    Estimate,
    EstimateInputs,
    EstimateLine,
    EstimateLineIn,
    OpportunityDetail,
    OpportunityIn,
    OpportunityOut,
    PricingResult,
    Quote,
    QuoteCreate,
    ScanResult,
    ServiceEstimate,
    ServiceInputs,
    ServiceLine,
    ServiceLineIn,
    SourcingAnalysis,
    Verdict,
)

# ---------------------------------------------------------------------------
# Dedup helpers
# ---------------------------------------------------------------------------


def notice_seen(conn: sqlite3.Connection, notice_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM seen_notices WHERE notice_id = ?", (notice_id,)).fetchone()
    return row is not None


def mark_seen(conn: sqlite3.Connection, notice_id: str, solicitation_number: Optional[str], passed: bool) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO seen_notices (notice_id, solicitation_number, passed_filter, first_seen)"
        " VALUES (?, ?, ?, ?)",
        (notice_id, solicitation_number or None, int(passed), utcnow_iso()),
    )


def find_by_solicitation(conn: sqlite3.Connection, solicitation_number: Optional[str]) -> Optional[sqlite3.Row]:
    if not solicitation_number:
        return None
    return conn.execute(
        "SELECT * FROM opportunities WHERE solicitation_number = ? ORDER BY id LIMIT 1",
        (solicitation_number,),
    ).fetchone()


def solicitation_filtered_out(conn: sqlite3.Connection, solicitation_number: Optional[str]) -> bool:
    """True if this solicitation was seen before and rejected by the filter."""
    if not solicitation_number:
        return False
    row = conn.execute(
        "SELECT 1 FROM seen_notices WHERE solicitation_number = ? AND passed_filter = 0 LIMIT 1",
        (solicitation_number,),
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------
# Opportunities
# ---------------------------------------------------------------------------


def insert_opportunity(conn: sqlite3.Connection, opp: OpportunityIn, score: float, terms: list[str]) -> int:
    now = utcnow_iso()
    cur = conn.execute(
        """
        INSERT INTO opportunities (
            notice_id, solicitation_number, title, agency, sub_agency, office, office_code,
            naics, psc, set_aside_code, set_aside_desc, notice_type, ptype, posted_date,
            response_deadline, pop_city, pop_state, pop_zip, description_url, description_text,
            resource_links_json, contacts_json, ui_link, relevance_score, matched_terms,
            latest_notice_id, is_mock, raw_json, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            opp.notice_id, opp.solicitation_number, opp.title, opp.agency, opp.sub_agency,
            opp.office, opp.office_code, opp.naics, opp.psc, opp.set_aside_code, opp.set_aside_desc,
            opp.notice_type, opp.ptype, opp.posted_date, opp.response_deadline, opp.pop_city,
            opp.pop_state, opp.pop_zip, opp.description_url, opp.description_text,
            json.dumps(opp.resource_links), json.dumps([c.model_dump() for c in opp.contacts]),
            opp.ui_link, float(score), ", ".join(terms), opp.notice_id, int(opp.is_mock),
            json.dumps(opp.raw, default=str), now, now,
        ),
    )
    opp_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO status_history (opportunity_id, from_status, to_status, note, changed_at)"
        " VALUES (?, NULL, 'New', 'Ingested from SAM.gov', ?)",
        (opp_id, now),
    )
    return opp_id


def apply_amendment(conn: sqlite3.Connection, opp_id: int, opp: OpportunityIn) -> None:
    """Record a newer notice (amendment) for a solicitation we already track.

    The search record already tells us the new deadline/title, so we update
    those fields without spending quota on re-fetching the description.
    """
    conn.execute(
        """
        UPDATE opportunities SET
            title = ?, response_deadline = COALESCE(?, response_deadline),
            notice_type = ?, latest_notice_id = ?, ui_link = CASE WHEN ? <> '' THEN ? ELSE ui_link END,
            amendment_count = amendment_count + 1, updated_at = ?
        WHERE id = ?
        """,
        (
            opp.title, opp.response_deadline, opp.notice_type, opp.notice_id,
            opp.ui_link, opp.ui_link, utcnow_iso(), opp_id,
        ),
    )


def opportunities_needing_description(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT * FROM opportunities
        WHERE description_fetched = 0 AND description_url <> ''
        ORDER BY relevance_score DESC, posted_date DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def save_description(
    conn: sqlite3.Connection,
    opp_id: int,
    description_text: str,
    attachments: list[dict[str, Any]],
    attachment_text: str,
) -> None:
    conn.execute(
        """
        UPDATE opportunities SET description_text = ?, description_fetched = 1,
            attachments_json = ?, attachment_text = ?, updated_at = ?
        WHERE id = ?
        """,
        (description_text, json.dumps(attachments), attachment_text, utcnow_iso(), opp_id),
    )


def mark_description_fetched(conn: sqlite3.Connection, opp_id: int) -> None:
    conn.execute(
        "UPDATE opportunities SET description_fetched = 1, updated_at = ? WHERE id = ?",
        (utcnow_iso(), opp_id),
    )


def save_analysis(
    conn: sqlite3.Connection,
    opp_id: int,
    analysis: SourcingAnalysis,
    score: float,
    terms: list[str],
    estimated_value: Optional[float],
) -> None:
    conn.execute(
        """
        UPDATE opportunities SET analysis_json = ?, category = ?, relevance_score = ?,
            matched_terms = ?, estimated_value = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            analysis.model_dump_json(), analysis.category.value, float(score), ", ".join(terms),
            estimated_value, utcnow_iso(), opp_id,
        ),
    )


def replace_benchmarks(conn: sqlite3.Connection, opp_id: int, benchmarks: list[AwardBenchmark]) -> None:
    now = utcnow_iso()
    with transaction(conn):
        conn.execute("DELETE FROM award_benchmarks WHERE opportunity_id = ?", (opp_id,))
        for b in benchmarks:
            conn.execute(
                """
                INSERT OR IGNORE INTO award_benchmarks (
                    opportunity_id, award_key, award_id, recipient_name, award_amount, start_date,
                    awarding_sub_agency, office_code, naics, psc, description, pop_state, pop_zip,
                    match_basis, est_quantity, est_unit_price, url, fetched_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    opp_id, b.award_key, b.award_id, b.recipient_name, b.award_amount, b.start_date,
                    b.awarding_sub_agency, b.office_code, b.naics, b.psc, b.description, b.pop_state,
                    b.pop_zip, b.match_basis, b.est_quantity, b.est_unit_price, b.url, now,
                ),
            )
        conn.execute("UPDATE opportunities SET enriched_at = ? WHERE id = ?", (now, opp_id))


def get_benchmarks(conn: sqlite3.Connection, opp_id: int) -> list[AwardBenchmark]:
    rows = conn.execute(
        "SELECT * FROM award_benchmarks WHERE opportunity_id = ? ORDER BY id", (opp_id,)
    ).fetchall()
    fields = AwardBenchmark.model_fields.keys()
    return [AwardBenchmark(**{k: row[k] for k in fields}) for row in rows]


def summarize_benchmarks(benchmarks: list[AwardBenchmark]) -> BenchmarkSummary:
    amounts = sorted(b.award_amount for b in benchmarks if b.award_amount and b.award_amount > 0)
    units = sorted(b.est_unit_price for b in benchmarks if b.est_unit_price)
    incumbents: list[str] = []
    for b in benchmarks:
        if b.recipient_name and b.recipient_name not in incumbents:
            incumbents.append(b.recipient_name)
    return BenchmarkSummary(
        count=len(benchmarks),
        min_amount=amounts[0] if amounts else None,
        median_amount=_median(amounts),
        max_amount=amounts[-1] if amounts else None,
        incumbents=incumbents,
        median_unit_price=_median(units),
    )


def _median(values: list[float]) -> Optional[float]:
    if not values:
        return None
    n = len(values)
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2


def _row_to_out(row: sqlite3.Row) -> OpportunityOut:
    fields = OpportunityOut.model_fields.keys()
    return OpportunityOut(**{k: row[k] for k in fields})


def get_row(conn: sqlite3.Connection, opp_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()


def get_opportunity(conn: sqlite3.Connection, opp_id: int) -> Optional[OpportunityDetail]:
    row = get_row(conn, opp_id)
    if row is None:
        return None
    base = _row_to_out(row).model_dump()
    analysis = SourcingAnalysis.model_validate_json(row["analysis_json"]) if row["analysis_json"] else None
    benchmarks = get_benchmarks(conn, opp_id)
    return OpportunityDetail(
        **base,
        contacts=[Contact(**c) for c in json.loads(row["contacts_json"] or "[]")],
        resource_links=json.loads(row["resource_links_json"] or "[]"),
        analysis=analysis,
        benchmarks=benchmarks,
        benchmark_summary=summarize_benchmarks(benchmarks),
        quotes=list_quotes(conn, opp_id),
    )


def list_opportunities(
    conn: sqlite3.Connection,
    status: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    include_closed: bool = False,
    limit: int = 300,
) -> list[OpportunityOut]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if search:
        clauses.append("(title LIKE ? OR solicitation_number LIKE ? OR office LIKE ? OR naics LIKE ? OR psc LIKE ?)")
        like = f"%{search}%"
        params.extend([like] * 5)
    if not include_closed:
        clauses.append(
            "(response_deadline IS NULL OR response_deadline >= ? OR status IN ('Submitted','Won','Lost'))"
        )
        params.append(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM opportunities {where} ORDER BY relevance_score DESC, posted_date DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [_row_to_out(r) for r in rows]


class BidRejected(Exception):
    """Raised when a bid whose estimate is REJECT or INCOMPLETE is moved to Quoted or Submitted.

    REVIEW (under the floor, but profitable) is allowed through: it is your call.
    When an opportunity has both a product and a service estimate, the one saved last counts.
    """


GATED_STATUSES = {BidStatus.QUOTED, BidStatus.SUBMITTED}


def set_status(conn: sqlite3.Connection, opp_id: int, status: BidStatus, note: str = "",
               settings: Any = None) -> bool:
    row = conn.execute("SELECT status FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
    if row is None:
        return False
    if row["status"] == status.value:
        return True
    if status in GATED_STATUSES:
        active = active_estimate(conn, opp_id, settings)
        if active is not None and active[1].result.verdict not in (Verdict.PASS, Verdict.REVIEW):
            kind, estimate = active
            detail = " ".join(estimate.result.reasons[:2])
            raise BidRejected(
                f"Can't move to {status.value}: the {kind} estimate is {estimate.result.verdict.value}. {detail}".strip()
            )
    now = utcnow_iso()
    with transaction(conn):
        conn.execute("UPDATE opportunities SET status = ?, updated_at = ? WHERE id = ?", (status.value, now, opp_id))
        conn.execute(
            "INSERT INTO status_history (opportunity_id, from_status, to_status, note, changed_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (opp_id, row["status"], status.value, note, now),
        )
    return True


def set_notes(conn: sqlite3.Connection, opp_id: int, notes: str) -> bool:
    cur = conn.execute("UPDATE opportunities SET notes = ?, updated_at = ? WHERE id = ?", (notes, utcnow_iso(), opp_id))
    return cur.rowcount > 0


def status_history(conn: sqlite3.Connection, opp_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT from_status, to_status, note, changed_at FROM status_history WHERE opportunity_id = ? ORDER BY id",
        (opp_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def pipeline_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts = {s.value: 0 for s in BidStatus}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM opportunities GROUP BY status"):
        counts[row["status"]] = row["n"]
    return counts


def recent_opportunities(conn: sqlite3.Connection, since_iso_date: str, limit: int) -> list[sqlite3.Row]:
    """Open opportunities posted on/after a date, best first."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return conn.execute(
        """
        SELECT * FROM opportunities
        WHERE posted_date >= ?
          AND (response_deadline IS NULL OR response_deadline >= ?)
          AND status NOT IN ('Won', 'Lost')
        ORDER BY relevance_score DESC, response_deadline ASC
        LIMIT ?
        """,
        (since_iso_date, today, limit),
    ).fetchall()


def delete_mock_data(conn: sqlite3.Connection) -> int:
    with transaction(conn):
        ids = [r["notice_id"] for r in conn.execute("SELECT notice_id FROM opportunities WHERE is_mock = 1")]
        conn.execute("DELETE FROM seen_notices WHERE notice_id LIKE 'MOCK-%'")
        cur = conn.execute("DELETE FROM opportunities WHERE is_mock = 1")
    return cur.rowcount if cur.rowcount is not None else len(ids)


# ---------------------------------------------------------------------------
# Quotes
# ---------------------------------------------------------------------------


def add_quote(conn: sqlite3.Connection, opp_id: int, quote: QuoteCreate, result: PricingResult) -> Quote:
    now = utcnow_iso()
    cur = conn.execute(
        """
        INSERT INTO supplier_quotes (
            opportunity_id, distributor, part_number, item_description, quantity, unit_cost,
            shipping_total, other_costs, markup_pct, card_fee_pct, unit_price, price_total,
            net_profit, margin_pct, notes, created_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            opp_id, quote.distributor, quote.part_number, quote.item_description, quote.quantity,
            quote.unit_cost, quote.shipping_total, quote.other_costs, quote.markup_pct,
            quote.card_fee_pct, result.unit_price, result.price_total, result.net_profit,
            result.margin_pct, quote.notes, now,
        ),
    )
    return Quote(
        id=int(cur.lastrowid), opportunity_id=opp_id, unit_price=result.unit_price,
        price_total=result.price_total, net_profit=result.net_profit, margin_pct=result.margin_pct,
        created_at=now, **quote.model_dump(),
    )


def list_quotes(conn: sqlite3.Connection, opp_id: int) -> list[Quote]:
    rows = conn.execute(
        "SELECT * FROM supplier_quotes WHERE opportunity_id = ? ORDER BY id", (opp_id,)
    ).fetchall()
    fields = Quote.model_fields.keys()
    return [Quote(**{k: r[k] for k in fields}) for r in rows]


def delete_quote(conn: sqlite3.Connection, opp_id: int, quote_id: int) -> bool:
    cur = conn.execute("DELETE FROM supplier_quotes WHERE id = ? AND opportunity_id = ?", (quote_id, opp_id))
    return cur.rowcount > 0


def quotes_total(conn: sqlite3.Connection, opp_id: int) -> Optional[float]:
    row = conn.execute(
        "SELECT SUM(price_total) AS t FROM supplier_quotes WHERE opportunity_id = ?", (opp_id,)
    ).fetchone()
    return row["t"] if row and row["t"] is not None else None


# ---------------------------------------------------------------------------
# API usage (daily quota)
# ---------------------------------------------------------------------------


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def get_usage(conn: sqlite3.Connection, service: str, day: Optional[str] = None) -> int:
    row = conn.execute(
        "SELECT calls FROM api_usage WHERE usage_date = ? AND service = ?", (day or _today_utc(), service)
    ).fetchone()
    return int(row["calls"]) if row else 0


def incr_usage(conn: sqlite3.Connection, service: str, n: int = 1) -> int:
    day = _today_utc()
    conn.execute(
        "INSERT INTO api_usage (usage_date, service, calls) VALUES (?, ?, ?)"
        " ON CONFLICT(usage_date, service) DO UPDATE SET calls = calls + excluded.calls",
        (day, service, n),
    )
    return get_usage(conn, service, day)


def exhaust_usage(conn: sqlite3.Connection, service: str, limit: int) -> None:
    """Mark today's quota as used up (e.g. after an HTTP 429 from SAM.gov)."""
    day = _today_utc()
    conn.execute(
        "INSERT INTO api_usage (usage_date, service, calls) VALUES (?, ?, ?)"
        " ON CONFLICT(usage_date, service) DO UPDATE SET calls = MAX(calls, excluded.calls)",
        (day, service, limit),
    )


# ---------------------------------------------------------------------------
# Scan runs & briefings
# ---------------------------------------------------------------------------


def save_scan_run(conn: sqlite3.Connection, result: ScanResult) -> int:
    cur = conn.execute(
        """
        INSERT INTO scan_runs (mode, started_at, finished_at, sam_calls, usaspending_calls, fetched,
            new, amendments, duplicates, filtered_in, descriptions_fetched, enriched, errors_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            result.mode, result.started_at.isoformat(),
            result.finished_at.isoformat() if result.finished_at else None,
            result.sam_calls, result.usaspending_calls, result.fetched, result.new, result.amendments,
            result.duplicates, result.filtered_in, result.descriptions_fetched, result.enriched,
            json.dumps(result.errors),
        ),
    )
    return int(cur.lastrowid)


def latest_scan_run(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    data = dict(row)
    data["errors"] = json.loads(data.pop("errors_json") or "[]")
    return data


def upsert_briefing(conn: sqlite3.Connection, brief_date: str, md_path: str, html_path: str, count: int) -> None:
    conn.execute(
        """
        INSERT INTO briefings (brief_date, markdown_path, html_path, item_count, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(brief_date) DO UPDATE SET markdown_path = excluded.markdown_path,
            html_path = excluded.html_path, item_count = excluded.item_count,
            created_at = excluded.created_at
        """,
        (brief_date, md_path, html_path, count, utcnow_iso()),
    )


def list_briefings(conn: sqlite3.Connection, limit: int = 60) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM briefings ORDER BY brief_date DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_briefing(conn: sqlite3.Connection, brief_date: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM briefings WHERE brief_date = ?", (brief_date,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Fixed-rule estimates
# ---------------------------------------------------------------------------

_LINE_FIELDS = list(EstimateLineIn.model_fields.keys())


def _estimate_row(conn: sqlite3.Connection, opp_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM estimates WHERE opportunity_id = ?", (opp_id,)).fetchone()


def _estimate_lines(conn: sqlite3.Connection, estimate_id: int) -> list[EstimateLine]:
    rows = conn.execute(
        "SELECT * FROM estimate_lines WHERE estimate_id = ? ORDER BY line_no, id", (estimate_id,)
    ).fetchall()
    return [EstimateLine(id=r["id"], line_no=r["line_no"], **{k: r[k] for k in _LINE_FIELDS}) for r in rows]


def get_estimate(conn: sqlite3.Connection, opp_id: int, settings: Any = None) -> Optional[Estimate]:
    """Load an estimate and price it with the current rules (None if there is none)."""
    from app.config import get_settings
    from app.services.estimator import price_estimate

    row = _estimate_row(conn, opp_id)
    if row is None:
        return None
    lines = _estimate_lines(conn, row["id"])
    inputs = EstimateInputs(freight_quoted=row["freight_quoted"], other_costs=row["other_costs"], notes=row["notes"])
    result = price_estimate(lines, inputs, settings or get_settings())
    return Estimate(id=row["id"], opportunity_id=opp_id, inputs=inputs, lines=lines, result=result,
                    created_at=row["created_at"], updated_at=row["updated_at"])


def create_estimate(conn: sqlite3.Connection, opp_id: int, lines: list[EstimateLineIn],
                    inputs: Optional[EstimateInputs] = None, settings: Any = None) -> Estimate:
    """Create the opportunity's estimate (or return the existing one unchanged)."""
    existing = get_estimate(conn, opp_id, settings)
    if existing is not None:
        return existing
    inputs = inputs or EstimateInputs()
    now = utcnow_iso()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO estimates (opportunity_id, freight_quoted, other_costs, notes, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (opp_id, inputs.freight_quoted, inputs.other_costs, inputs.notes, now, now),
        )
        _insert_lines(conn, cur.lastrowid, lines, start=1)
    return save_estimate(conn, opp_id, settings=settings)


def _insert_lines(conn: sqlite3.Connection, estimate_id: int, lines: list[EstimateLineIn], start: int) -> None:
    cols = ", ".join(_LINE_FIELDS)
    marks = ", ".join("?" for _ in _LINE_FIELDS)
    for n, line in enumerate(lines, start=start):
        data = line.model_dump(mode="json")
        conn.execute(
            f"INSERT INTO estimate_lines (estimate_id, line_no, {cols}) VALUES (?, ?, {marks})",
            (estimate_id, n, *[data[k] for k in _LINE_FIELDS]),
        )


def save_estimate(conn: sqlite3.Connection, opp_id: int, inputs: Optional[EstimateInputs] = None,
                  line_updates: Optional[dict[int, EstimateLineIn]] = None, settings: Any = None) -> Estimate:
    """Apply edits, re-price with the fixed rules and store the priced snapshot."""
    from app.config import get_settings
    from app.services.estimator import price_estimate

    row = _estimate_row(conn, opp_id)
    if row is None:
        raise KeyError(f"No estimate for opportunity {opp_id}")
    settings = settings or get_settings()
    with transaction(conn):
        if inputs is not None:
            conn.execute(
                "UPDATE estimates SET freight_quoted = ?, other_costs = ?, notes = ? WHERE id = ?",
                (inputs.freight_quoted, inputs.other_costs, inputs.notes, row["id"]),
            )
        for line_id, line in (line_updates or {}).items():
            data = line.model_dump(mode="json")
            conn.execute(
                f"UPDATE estimate_lines SET {', '.join(k + ' = ?' for k in _LINE_FIELDS)}"
                " WHERE id = ? AND estimate_id = ?",
                (*[data[k] for k in _LINE_FIELDS], line_id, row["id"]),
            )
        row = _estimate_row(conn, opp_id)
        lines = _estimate_lines(conn, row["id"])
        cur_inputs = EstimateInputs(freight_quoted=row["freight_quoted"], other_costs=row["other_costs"],
                                    notes=row["notes"])
        result = price_estimate(lines, cur_inputs, settings)
        for line, priced in zip(lines, result.lines):
            conn.execute("UPDATE estimate_lines SET unit_price = ?, line_total = ? WHERE id = ?",
                         (priced.unit_price, priced.line_total, line.id))
        now = utcnow_iso()
        conn.execute(
            "UPDATE estimates SET verdict = ?, price_total = ?, cost_total = ?, net_profit = ?, margin_pct = ?,"
            " result_json = ?, updated_at = ? WHERE id = ?",
            (result.verdict.value, result.price_total, result.cost_total, result.net_profit, result.margin_pct,
             result.model_dump_json(), now, row["id"]),
        )
    return Estimate(id=row["id"], opportunity_id=opp_id, inputs=cur_inputs, lines=lines, result=result,
                    created_at=row["created_at"], updated_at=now)


def add_estimate_line(conn: sqlite3.Connection, opp_id: int, line: EstimateLineIn, settings: Any = None) -> Estimate:
    row = _estimate_row(conn, opp_id)
    if row is None:
        raise KeyError(f"No estimate for opportunity {opp_id}")
    last = conn.execute("SELECT COALESCE(MAX(line_no), 0) FROM estimate_lines WHERE estimate_id = ?",
                        (row["id"],)).fetchone()[0]
    with transaction(conn):
        _insert_lines(conn, row["id"], [line], start=last + 1)
    return save_estimate(conn, opp_id, settings=settings)


def delete_estimate_line(conn: sqlite3.Connection, opp_id: int, line_id: int, settings: Any = None) -> Estimate:
    row = _estimate_row(conn, opp_id)
    if row is None:
        raise KeyError(f"No estimate for opportunity {opp_id}")
    with transaction(conn):
        conn.execute("DELETE FROM estimate_lines WHERE id = ? AND estimate_id = ?", (line_id, row["id"]))
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM estimate_lines WHERE estimate_id = ? ORDER BY line_no, id", (row["id"],))]
        for n, lid in enumerate(ids, start=1):
            conn.execute("UPDATE estimate_lines SET line_no = ? WHERE id = ?", (n, lid))
    return save_estimate(conn, opp_id, settings=settings)


def delete_estimate(conn: sqlite3.Connection, opp_id: int) -> bool:
    cur = conn.execute("DELETE FROM estimates WHERE opportunity_id = ?", (opp_id,))
    return cur.rowcount > 0


def estimate_summaries(conn: sqlite3.Connection, opp_ids: list[int]) -> dict[int, dict[str, dict[str, Any]]]:
    """Stored verdict and total of each kind of estimate per opportunity: {id: {"product": {...}, "service": {...}}}."""
    if not opp_ids:
        return {}
    marks = ", ".join("?" for _ in opp_ids)
    out: dict[int, dict[str, dict[str, Any]]] = {}
    for kind, table in (("product", "estimates"), ("service", "service_estimates")):
        rows = conn.execute(
            f"SELECT opportunity_id, verdict, price_total, margin_pct, updated_at FROM {table}"
            f" WHERE opportunity_id IN ({marks})", opp_ids,
        ).fetchall()
        for r in rows:
            out.setdefault(r["opportunity_id"], {})[kind] = {**dict(r), "kind": kind}
    return out


def estimate_verdicts(conn: sqlite3.Connection, opp_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Verdict and total of the estimate saved last per opportunity (product or service), for lists and briefs."""
    return {opp_id: max(kinds.values(), key=lambda k: k["updated_at"])
            for opp_id, kinds in estimate_summaries(conn, opp_ids).items()}


def active_estimate(conn: sqlite3.Connection, opp_id: int, settings: Any = None):
    """("product" | "service", estimate re-priced now) for the estimate saved last, or None."""
    latest = estimate_verdicts(conn, [opp_id]).get(opp_id)
    if latest is None:
        return None
    if latest["kind"] == "service":
        return "service", get_service_estimate(conn, opp_id, settings)
    return "product", get_estimate(conn, opp_id, settings)


# ---------------------------------------------------------------------------
# Service / construction estimates
# ---------------------------------------------------------------------------

_SVC_FIELDS = list(ServiceLineIn.model_fields.keys())
_SVC_INPUTS = list(ServiceInputs.model_fields.keys())


def _service_row(conn: sqlite3.Connection, opp_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM service_estimates WHERE opportunity_id = ?", (opp_id,)).fetchone()


def _service_lines(conn: sqlite3.Connection, estimate_id: int) -> list[ServiceLine]:
    rows = conn.execute(
        "SELECT * FROM service_estimate_lines WHERE estimate_id = ? ORDER BY line_no, id", (estimate_id,)
    ).fetchall()
    return [ServiceLine(id=r["id"], line_no=r["line_no"], **{k: r[k] for k in _SVC_FIELDS}) for r in rows]


def _service_inputs(row: sqlite3.Row) -> ServiceInputs:
    return ServiceInputs(**{k: row[k] for k in _SVC_INPUTS})


def get_service_estimate(conn: sqlite3.Connection, opp_id: int, settings: Any = None) -> Optional[ServiceEstimate]:
    """Load a service estimate and price it with the current rules (None if there is none)."""
    from app.config import get_settings
    from app.services.service_estimator import price_service_estimate

    row = _service_row(conn, opp_id)
    if row is None:
        return None
    lines = _service_lines(conn, row["id"])
    inputs = _service_inputs(row)
    result = price_service_estimate(lines, inputs, settings or get_settings())
    return ServiceEstimate(id=row["id"], opportunity_id=opp_id, inputs=inputs, lines=lines, result=result,
                           created_at=row["created_at"], updated_at=row["updated_at"])


def _insert_service_lines(conn: sqlite3.Connection, estimate_id: int, lines: list[ServiceLineIn], start: int) -> None:
    cols = ", ".join(_SVC_FIELDS)
    marks = ", ".join("?" for _ in _SVC_FIELDS)
    for n, line in enumerate(lines, start=start):
        data = line.model_dump(mode="json")
        conn.execute(
            f"INSERT INTO service_estimate_lines (estimate_id, line_no, {cols}) VALUES (?, ?, {marks})",
            (estimate_id, n, *[data[k] for k in _SVC_FIELDS]),
        )


def create_service_estimate(conn: sqlite3.Connection, opp_id: int, lines: list[ServiceLineIn],
                            inputs: Optional[ServiceInputs] = None, settings: Any = None) -> ServiceEstimate:
    """Create the opportunity's service estimate (or return the existing one unchanged)."""
    existing = get_service_estimate(conn, opp_id, settings)
    if existing is not None:
        return existing
    data = (inputs or ServiceInputs()).model_dump(mode="json")
    now = utcnow_iso()
    with transaction(conn):
        cur = conn.execute(
            f"INSERT INTO service_estimates (opportunity_id, {', '.join(_SVC_INPUTS)}, created_at, updated_at)"
            f" VALUES (?, {', '.join('?' for _ in _SVC_INPUTS)}, ?, ?)",
            (opp_id, *[data[k] for k in _SVC_INPUTS], now, now),
        )
        _insert_service_lines(conn, cur.lastrowid, lines, start=1)
    return save_service_estimate(conn, opp_id, settings=settings)


def save_service_estimate(conn: sqlite3.Connection, opp_id: int, inputs: Optional[ServiceInputs] = None,
                          line_updates: Optional[dict[int, ServiceLineIn]] = None,
                          settings: Any = None) -> ServiceEstimate:
    """Apply edits, re-price with the fixed rules and store the priced snapshot."""
    from app.config import get_settings
    from app.services.service_estimator import price_service_estimate

    row = _service_row(conn, opp_id)
    if row is None:
        raise KeyError(f"No service estimate for opportunity {opp_id}")
    settings = settings or get_settings()
    with transaction(conn):
        if inputs is not None:
            data = inputs.model_dump(mode="json")
            conn.execute(
                f"UPDATE service_estimates SET {', '.join(k + ' = ?' for k in _SVC_INPUTS)} WHERE id = ?",
                (*[data[k] for k in _SVC_INPUTS], row["id"]),
            )
        for line_id, line in (line_updates or {}).items():
            data = line.model_dump(mode="json")
            conn.execute(
                f"UPDATE service_estimate_lines SET {', '.join(k + ' = ?' for k in _SVC_FIELDS)}"
                " WHERE id = ? AND estimate_id = ?",
                (*[data[k] for k in _SVC_FIELDS], line_id, row["id"]),
            )
        row = _service_row(conn, opp_id)
        lines = _service_lines(conn, row["id"])
        cur_inputs = _service_inputs(row)
        result = price_service_estimate(lines, cur_inputs, settings)
        for line, priced in zip(lines, result.lines):
            conn.execute("UPDATE service_estimate_lines SET base_price = ?, line_total = ? WHERE id = ?",
                         (priced.base_price, priced.line_total, line.id))
        now = utcnow_iso()
        conn.execute(
            "UPDATE service_estimates SET verdict = ?, base_price = ?, price_total = ?, cost_total = ?,"
            " net_profit = ?, margin_pct = ?, result_json = ?, updated_at = ? WHERE id = ?",
            (result.verdict.value, result.base_price, result.price_total, result.cost_total, result.net_profit,
             result.margin_pct, result.model_dump_json(), now, row["id"]),
        )
    return ServiceEstimate(id=row["id"], opportunity_id=opp_id, inputs=cur_inputs, lines=lines, result=result,
                           created_at=row["created_at"], updated_at=now)


def add_service_line(conn: sqlite3.Connection, opp_id: int, line: ServiceLineIn,
                     settings: Any = None) -> ServiceEstimate:
    row = _service_row(conn, opp_id)
    if row is None:
        raise KeyError(f"No service estimate for opportunity {opp_id}")
    last = conn.execute("SELECT COALESCE(MAX(line_no), 0) FROM service_estimate_lines WHERE estimate_id = ?",
                        (row["id"],)).fetchone()[0]
    with transaction(conn):
        _insert_service_lines(conn, row["id"], [line], start=last + 1)
    return save_service_estimate(conn, opp_id, settings=settings)


def delete_service_line(conn: sqlite3.Connection, opp_id: int, line_id: int,
                        settings: Any = None) -> ServiceEstimate:
    row = _service_row(conn, opp_id)
    if row is None:
        raise KeyError(f"No service estimate for opportunity {opp_id}")
    with transaction(conn):
        conn.execute("DELETE FROM service_estimate_lines WHERE id = ? AND estimate_id = ?", (line_id, row["id"]))
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM service_estimate_lines WHERE estimate_id = ? ORDER BY line_no, id", (row["id"],))]
        for n, lid in enumerate(ids, start=1):
            conn.execute("UPDATE service_estimate_lines SET line_no = ? WHERE id = ?", (n, lid))
    return save_service_estimate(conn, opp_id, settings=settings)


def delete_service_estimate(conn: sqlite3.Connection, opp_id: int) -> bool:
    cur = conn.execute("DELETE FROM service_estimates WHERE opportunity_id = ?", (opp_id,))
    return cur.rowcount > 0
