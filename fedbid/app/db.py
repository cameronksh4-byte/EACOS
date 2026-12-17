"""SQLite persistence with versioned, forward-only migrations.

Each migration is applied once, inside a transaction, and recorded in
``PRAGMA user_version``. Tables are created ``STRICT`` when the SQLite library
supports it (3.37+), so a wrong type is rejected instead of silently stored.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import get_settings
from app.schemas import STATUS_VALUES

_STRICT = " STRICT" if sqlite3.sqlite_version_info >= (3, 37, 0) else ""
_STATUS_CHECK = ", ".join(f"'{s}'" for s in STATUS_VALUES)

MIGRATIONS: list[str] = [
    # 1 — initial schema
    f"""
    CREATE TABLE opportunities (
        id INTEGER PRIMARY KEY,
        notice_id TEXT NOT NULL UNIQUE,
        solicitation_number TEXT,
        title TEXT NOT NULL,
        agency TEXT NOT NULL DEFAULT '',
        sub_agency TEXT NOT NULL DEFAULT '',
        office TEXT NOT NULL DEFAULT '',
        office_code TEXT NOT NULL DEFAULT '',
        naics TEXT NOT NULL DEFAULT '',
        psc TEXT NOT NULL DEFAULT '',
        set_aside_code TEXT NOT NULL DEFAULT '',
        set_aside_desc TEXT NOT NULL DEFAULT '',
        notice_type TEXT NOT NULL DEFAULT '',
        ptype TEXT NOT NULL DEFAULT '',
        posted_date TEXT,
        response_deadline TEXT,
        pop_city TEXT NOT NULL DEFAULT '',
        pop_state TEXT NOT NULL DEFAULT '',
        pop_zip TEXT NOT NULL DEFAULT '',
        description_url TEXT NOT NULL DEFAULT '',
        description_text TEXT NOT NULL DEFAULT '',
        description_fetched INTEGER NOT NULL DEFAULT 0,
        attachment_text TEXT NOT NULL DEFAULT '',
        attachments_json TEXT NOT NULL DEFAULT '[]',
        resource_links_json TEXT NOT NULL DEFAULT '[]',
        contacts_json TEXT NOT NULL DEFAULT '[]',
        ui_link TEXT NOT NULL DEFAULT '',
        relevance_score REAL NOT NULL DEFAULT 0,
        matched_terms TEXT NOT NULL DEFAULT '',
        category TEXT,
        analysis_json TEXT NOT NULL DEFAULT '',
        estimated_value REAL,
        status TEXT NOT NULL DEFAULT 'New' CHECK (status IN ({_STATUS_CHECK})),
        amendment_count INTEGER NOT NULL DEFAULT 0,
        latest_notice_id TEXT NOT NULL DEFAULT '',
        is_mock INTEGER NOT NULL DEFAULT 0 CHECK (is_mock IN (0, 1)),
        enriched_at TEXT,
        notes TEXT NOT NULL DEFAULT '',
        raw_json TEXT NOT NULL DEFAULT '{{}}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    ){_STRICT};
    CREATE INDEX ix_opportunities_solnum ON opportunities(solicitation_number);
    CREATE INDEX ix_opportunities_status ON opportunities(status);
    CREATE INDEX ix_opportunities_posted ON opportunities(posted_date);

    -- Every notice id ever seen (kept or filtered out), so a notice is
    -- never processed or fetched twice.
    CREATE TABLE seen_notices (
        notice_id TEXT PRIMARY KEY,
        solicitation_number TEXT,
        passed_filter INTEGER NOT NULL CHECK (passed_filter IN (0, 1)),
        first_seen TEXT NOT NULL
    ){_STRICT};
    CREATE INDEX ix_seen_solnum ON seen_notices(solicitation_number);

    CREATE TABLE award_benchmarks (
        id INTEGER PRIMARY KEY,
        opportunity_id INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
        award_key TEXT NOT NULL,
        award_id TEXT NOT NULL DEFAULT '',
        recipient_name TEXT NOT NULL DEFAULT '',
        award_amount REAL,
        start_date TEXT,
        awarding_sub_agency TEXT NOT NULL DEFAULT '',
        office_code TEXT NOT NULL DEFAULT '',
        naics TEXT NOT NULL DEFAULT '',
        psc TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        pop_state TEXT NOT NULL DEFAULT '',
        pop_zip TEXT NOT NULL DEFAULT '',
        match_basis TEXT NOT NULL DEFAULT '',
        est_quantity REAL,
        est_unit_price REAL,
        url TEXT NOT NULL DEFAULT '',
        fetched_at TEXT NOT NULL,
        UNIQUE (opportunity_id, award_key)
    ){_STRICT};

    CREATE TABLE supplier_quotes (
        id INTEGER PRIMARY KEY,
        opportunity_id INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
        distributor TEXT NOT NULL,
        part_number TEXT NOT NULL DEFAULT '',
        item_description TEXT NOT NULL DEFAULT '',
        quantity REAL NOT NULL CHECK (quantity > 0),
        unit_cost REAL NOT NULL CHECK (unit_cost >= 0),
        shipping_total REAL NOT NULL DEFAULT 0,
        other_costs REAL NOT NULL DEFAULT 0,
        markup_pct REAL NOT NULL,
        card_fee_pct REAL NOT NULL DEFAULT 0,
        unit_price REAL NOT NULL,
        price_total REAL NOT NULL,
        net_profit REAL NOT NULL,
        margin_pct REAL NOT NULL,
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    ){_STRICT};

    CREATE TABLE status_history (
        id INTEGER PRIMARY KEY,
        opportunity_id INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
        from_status TEXT,
        to_status TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        changed_at TEXT NOT NULL
    ){_STRICT};

    CREATE TABLE scan_runs (
        id INTEGER PRIMARY KEY,
        mode TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        sam_calls INTEGER NOT NULL DEFAULT 0,
        usaspending_calls INTEGER NOT NULL DEFAULT 0,
        fetched INTEGER NOT NULL DEFAULT 0,
        new INTEGER NOT NULL DEFAULT 0,
        amendments INTEGER NOT NULL DEFAULT 0,
        duplicates INTEGER NOT NULL DEFAULT 0,
        filtered_in INTEGER NOT NULL DEFAULT 0,
        descriptions_fetched INTEGER NOT NULL DEFAULT 0,
        enriched INTEGER NOT NULL DEFAULT 0,
        errors_json TEXT NOT NULL DEFAULT '[]'
    ){_STRICT};

    -- Calls per service per UTC day, to stay inside the SAM.gov key quota.
    CREATE TABLE api_usage (
        usage_date TEXT NOT NULL,
        service TEXT NOT NULL,
        calls INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (usage_date, service)
    ){_STRICT};

    CREATE TABLE briefings (
        brief_date TEXT PRIMARY KEY,
        markdown_path TEXT NOT NULL,
        html_path TEXT NOT NULL,
        item_count INTEGER NOT NULL,
        created_at TEXT NOT NULL
    ){_STRICT};
    """,
    # 2 — fixed-rule estimates (one per opportunity) and their lines
    f"""
    CREATE TABLE estimates (
        id INTEGER PRIMARY KEY,
        opportunity_id INTEGER NOT NULL UNIQUE REFERENCES opportunities(id) ON DELETE CASCADE,
        freight_quoted REAL CHECK (freight_quoted IS NULL OR freight_quoted >= 0),
        other_costs REAL NOT NULL DEFAULT 0 CHECK (other_costs >= 0),
        notes TEXT NOT NULL DEFAULT '',
        verdict TEXT NOT NULL DEFAULT 'INCOMPLETE' CHECK (verdict IN ('PASS', 'REJECT', 'INCOMPLETE')),
        price_total REAL NOT NULL DEFAULT 0,
        cost_total REAL NOT NULL DEFAULT 0,
        net_profit REAL NOT NULL DEFAULT 0,
        margin_pct REAL NOT NULL DEFAULT 0,
        result_json TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    ){_STRICT};

    CREATE TABLE estimate_lines (
        id INTEGER PRIMARY KEY,
        estimate_id INTEGER NOT NULL REFERENCES estimates(id) ON DELETE CASCADE,
        line_no INTEGER NOT NULL,
        clin TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        part_number TEXT NOT NULL DEFAULT '',
        nsn TEXT NOT NULL DEFAULT '',
        brand TEXT NOT NULL DEFAULT '',
        quantity REAL CHECK (quantity IS NULL OR quantity > 0),
        unit TEXT NOT NULL DEFAULT 'EA',
        product_type TEXT NOT NULL,
        supplier TEXT NOT NULL DEFAULT '',
        supplier_unit_cost REAL CHECK (supplier_unit_cost IS NULL OR supplier_unit_cost >= 0),
        freight REAL CHECK (freight IS NULL OR freight >= 0),
        unit_price REAL,
        line_total REAL
    ){_STRICT};

    CREATE INDEX idx_estimate_lines_estimate ON estimate_lines (estimate_id, line_no);
    """,
    # 3 — REVIEW verdict and a market-low price per line. SQLite can't change a
    # CHECK constraint, so both tables are rebuilt. Lines are copied into a new
    # table that points at the new estimates table before the old ones are
    # dropped, so the ON DELETE CASCADE never fires on your data.
    f"""
    CREATE TABLE estimates_v3 (
        id INTEGER PRIMARY KEY,
        opportunity_id INTEGER NOT NULL UNIQUE REFERENCES opportunities(id) ON DELETE CASCADE,
        freight_quoted REAL CHECK (freight_quoted IS NULL OR freight_quoted >= 0),
        other_costs REAL NOT NULL DEFAULT 0 CHECK (other_costs >= 0),
        notes TEXT NOT NULL DEFAULT '',
        verdict TEXT NOT NULL DEFAULT 'INCOMPLETE' CHECK (verdict IN ('PASS', 'REVIEW', 'REJECT', 'INCOMPLETE')),
        price_total REAL NOT NULL DEFAULT 0,
        cost_total REAL NOT NULL DEFAULT 0,
        net_profit REAL NOT NULL DEFAULT 0,
        margin_pct REAL NOT NULL DEFAULT 0,
        result_json TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    ){_STRICT};

    INSERT INTO estimates_v3 (id, opportunity_id, freight_quoted, other_costs, notes, verdict, price_total,
        cost_total, net_profit, margin_pct, result_json, created_at, updated_at)
    SELECT id, opportunity_id, freight_quoted, other_costs, notes, verdict, price_total,
        cost_total, net_profit, margin_pct, result_json, created_at, updated_at FROM estimates;

    CREATE TABLE estimate_lines_v3 (
        id INTEGER PRIMARY KEY,
        estimate_id INTEGER NOT NULL REFERENCES estimates_v3(id) ON DELETE CASCADE,
        line_no INTEGER NOT NULL,
        clin TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        part_number TEXT NOT NULL DEFAULT '',
        nsn TEXT NOT NULL DEFAULT '',
        brand TEXT NOT NULL DEFAULT '',
        quantity REAL CHECK (quantity IS NULL OR quantity > 0),
        unit TEXT NOT NULL DEFAULT 'EA',
        product_type TEXT NOT NULL,
        supplier TEXT NOT NULL DEFAULT '',
        supplier_unit_cost REAL CHECK (supplier_unit_cost IS NULL OR supplier_unit_cost >= 0),
        freight REAL CHECK (freight IS NULL OR freight >= 0),
        market_unit_price REAL CHECK (market_unit_price IS NULL OR market_unit_price >= 0),
        unit_price REAL,
        line_total REAL
    ){_STRICT};

    INSERT INTO estimate_lines_v3 (id, estimate_id, line_no, clin, description, part_number, nsn, brand,
        quantity, unit, product_type, supplier, supplier_unit_cost, freight, unit_price, line_total)
    SELECT id, estimate_id, line_no, clin, description, part_number, nsn, brand,
        quantity, unit, product_type, supplier, supplier_unit_cost, freight, unit_price, line_total
    FROM estimate_lines;

    DROP TABLE estimate_lines;
    DROP TABLE estimates;
    ALTER TABLE estimates_v3 RENAME TO estimates;
    ALTER TABLE estimate_lines_v3 RENAME TO estimate_lines;
    CREATE INDEX idx_estimate_lines_estimate ON estimate_lines (estimate_id, line_no);
    """,
    # 4 — service / construction estimates: labor hours x burdened rate, subcontractor
    # quotes, materials, equipment, wage determinations, bonding and option years.
    f"""
    CREATE TABLE service_estimates (
        id INTEGER PRIMARY KEY,
        opportunity_id INTEGER NOT NULL UNIQUE REFERENCES opportunities(id) ON DELETE CASCADE,
        work_type TEXT NOT NULL DEFAULT 'services'
            CHECK (work_type IN ('services', 'specialty_trade', 'general_construction')),
        wage_rule TEXT NOT NULL DEFAULT 'SCA' CHECK (wage_rule IN ('SCA', 'DBA', 'none')),
        set_aside INTEGER NOT NULL DEFAULT 0 CHECK (set_aside IN (0, 1)),
        option_years INTEGER NOT NULL DEFAULT 0 CHECK (option_years BETWEEN 0 AND 9),
        escalation_pct REAL CHECK (escalation_pct IS NULL OR (escalation_pct >= 0 AND escalation_pct <= 25)),
        price_to_beat REAL CHECK (price_to_beat IS NULL OR price_to_beat > 0),
        notes TEXT NOT NULL DEFAULT '',
        verdict TEXT NOT NULL DEFAULT 'INCOMPLETE' CHECK (verdict IN ('PASS', 'REVIEW', 'REJECT', 'INCOMPLETE')),
        base_price REAL NOT NULL DEFAULT 0,
        price_total REAL NOT NULL DEFAULT 0,
        cost_total REAL NOT NULL DEFAULT 0,
        net_profit REAL NOT NULL DEFAULT 0,
        margin_pct REAL NOT NULL DEFAULT 0,
        result_json TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    ){_STRICT};

    CREATE TABLE service_estimate_lines (
        id INTEGER PRIMARY KEY,
        estimate_id INTEGER NOT NULL REFERENCES service_estimates(id) ON DELETE CASCADE,
        line_no INTEGER NOT NULL,
        category TEXT NOT NULL DEFAULT 'labor'
            CHECK (category IN ('labor', 'subcontractor', 'materials', 'equipment', 'other')),
        clin TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        hours REAL CHECK (hours IS NULL OR hours >= 0),
        wage_rate REAL CHECK (wage_rate IS NULL OR wage_rate >= 0),
        fringe_rate REAL CHECK (fringe_rate IS NULL OR fringe_rate >= 0),
        amount REAL CHECK (amount IS NULL OR amount >= 0),
        similarly_situated INTEGER NOT NULL DEFAULT 0 CHECK (similarly_situated IN (0, 1)),
        base_price REAL,
        line_total REAL
    ){_STRICT};

    CREATE INDEX idx_service_lines_estimate ON service_estimate_lines (estimate_id, line_no);
    """,
]


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; we manage txns
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations. Returns the resulting schema version."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > len(MIGRATIONS):
        raise RuntimeError(
            f"Database schema version {current} is newer than this code ({len(MIGRATIONS)}). "
            "Update the application."
        )
    for version, sql in enumerate(MIGRATIONS[current:], start=current + 1):
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in _split_sql(sql):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {version}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _split_sql(script: str) -> list[str]:
    """Split a migration into statements (no semicolons inside our literals)."""
    statements = []
    for chunk in script.split(";"):
        lines = [ln for ln in chunk.splitlines() if not ln.strip().startswith("--")]
        stmt = "\n".join(lines).strip()
        if stmt:
            statements.append(stmt)
    return statements


@contextmanager
def get_conn(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a connection (migrating on first use) and always close it."""
    db_path = path or get_settings().database_path
    conn = _connect(db_path)
    try:
        migrate(conn)  # cheap no-op when already current
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def init_db(path: Path | None = None) -> int:
    with get_conn(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]
