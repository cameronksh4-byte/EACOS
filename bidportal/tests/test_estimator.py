"""Fixed-rule estimator: pricing math, verdicts, the status gate, web routes and the CLI."""
from __future__ import annotations

import csv
import io
import sys

import pytest
from fastapi.testclient import TestClient

from app import repository as repo
from app.db import get_conn
from app.schemas import BidStatus, EstimateInputs, EstimateLineIn, ProductType, Verdict
from app.services import estimator
from app.services.scanner import run_scan
from app.web.main import create_app


def _line(cost, qty, ptype=ProductType.JANITORIAL, **kw):
    return EstimateLineIn(description=kw.pop("description", "Trash liners"), quantity=qty,
                          supplier_unit_cost=cost, product_type=ptype, **kw)


def _price(lines, settings, **inputs):
    return estimator.price_estimate(lines, EstimateInputs(**inputs), settings)


# --------------------------------------------------------------------------- pricing math

def test_markup_freight_and_card_fee(settings):
    # $1,000 of janitorial goods, no freight given: 8% default = $80 freight.
    r = _price([_line(10.0, 100, clin="0001")], settings)
    assert r.verdict == Verdict.PASS
    p = r.lines[0]
    assert p.markup_pct == 12
    assert p.freight == 80 and p.freight_estimated
    assert r.cost_total == 1080
    # Under $15K, so the 3% card fee is grossed up: 1080 * 1.12 / 0.97 per 100 units, rounded up to the cent.
    assert p.unit_price == 12.48 and p.price_basis == "markup"
    assert r.price_total == 1248.00
    assert r.card_fee == pytest.approx(37.44)
    assert r.net_profit == pytest.approx(1248 - 1080 - 37.44)
    assert r.floor_pct == 8
    assert any("no market low" in w.lower() for w in r.warnings)
    assert any("abilityone" in w.lower() for w in r.warnings)
    assert any("estimated" in w.lower() for w in r.warnings)
    assert any("card fee" in w.lower() for w in r.warnings)


def test_unit_price_rounds_up_never_down(settings):
    r = _price([_line(1.0, 3, freight=0.0)], settings, other_costs=0)
    # 3.00 * 1.12 / 0.97 = 3.4639 -> 1.1546 per unit -> 1.16
    assert r.lines[0].unit_price == 1.16


def test_freight_minimum_and_quoted_split(settings):
    small = _price([_line(5.0, 10)], settings)  # $50 goods, 8% = $4 -> $25 minimum
    assert small.freight_total == 25
    quoted = _price([_line(10.0, 10), _line(30.0, 10, clin="0002")], settings, freight_quoted=40)
    assert [p.freight for p in quoted.lines] == [10, 30]
    assert not any(p.freight_estimated for p in quoted.lines)


def test_no_card_fee_above_micro_threshold(settings):
    r = _price([_line(100.0, 200, freight=0.0)], settings)  # $20K goods
    assert r.card_fee == 0 and r.card_fee_pct == 0
    assert r.price_total == pytest.approx(22400)  # 20,000 * 1.12
    assert r.verdict == Verdict.PASS


# --------------------------------------------------------------------------- verdicts

def test_reject_under_minimum_profit(settings):
    r = _price([_line(2.0, 50, freight=0.0)], settings)  # $100 goods -> about $15 profit
    assert r.verdict == Verdict.REJECT
    assert r.required_profit == 75
    assert r.supplier_cost_cut_needed and r.supplier_cost_cut_needed > 0
    assert r.min_passing_price and r.min_passing_price > r.price_total
    assert any("$75" in x or "75.00" in x for x in r.reasons)


def test_default_markups_clear_their_floors(settings):
    assert settings.markups["it"] == 6 and settings.markups["medical"] == 10
    assert settings.floor_for("it") == 5 and settings.floor_for("medical") == 5
    assert settings.floor_for("janitorial") == 8
    assert not estimator.markup_floor_conflicts(settings)
    # IT at 6% clears its 5% floor even after the 3% card fee.
    r = _price([_line(500.0, 20, ProductType.IT, freight=0.0)], settings)
    assert r.verdict == Verdict.PASS and r.card_fee > 0 and r.margin_pct >= 5


def test_low_markup_flags_review_types_and_rejects_others(settings):
    s = settings.model_copy(update={"markups": {**settings.markups, "it": 3.0, "janitorial": 4.0}})
    conflicts = " ".join(estimator.markup_floor_conflicts(s)).lower()
    assert "flagged for your review" in conflicts and "rejected" in conflicts


# --------------------------------------------------------------------------- market-low pricing

def test_micro_purchase_prices_one_percent_under_market(settings):
    # Markup price would be about $11.55; the market low is $20, so quote $19.80 and keep the margin.
    r = _price([_line(10.0, 100, freight=0.0, market_unit_price=20.0)], settings)
    p = r.lines[0]
    assert p.price_basis == "market" and p.unit_price == 19.80
    assert p.market_unit_price == 20.0 and p.markup_unit_price < p.unit_price
    assert r.verdict == Verdict.PASS
    assert any("1% under" in w for w in r.warnings)


def test_competitive_rfq_uses_lower_of_markup_and_market(settings):
    markup = _price([_line(100.0, 200, freight=0.0, market_unit_price=200.0)], settings)
    assert markup.lines[0].price_basis == "markup" and markup.lines[0].unit_price == 112.00
    market = _price([_line(100.0, 200, freight=0.0, market_unit_price=111.0)], settings)
    assert market.lines[0].price_basis == "market" and market.lines[0].unit_price == 109.89
    assert market.verdict == Verdict.PASS and market.card_fee == 0


def test_market_under_floor_review_for_it(settings):
    # $20K of IT gear; market low $520 -> quote $514.80: profitable but under the 5% floor.
    r = _price([_line(500.0, 40, ProductType.IT, freight=0.0, market_unit_price=520.0)], settings)
    assert r.verdict == Verdict.REVIEW
    assert r.net_profit > 75 and r.margin_pct < 5
    assert r.reasons[0].startswith("Flagged for your review")


def test_market_under_floor_review_for_medical(settings):
    r = _price([_line(100.0, 200, ProductType.MEDICAL, freight=0.0, market_unit_price=104.0)], settings)
    assert r.verdict == Verdict.REVIEW and 0 < r.margin_pct < 5


def test_losing_bid_always_rejected_even_for_review_types(settings):
    r = _price([_line(500.0, 20, ProductType.MEDICAL, freight=0.0, market_unit_price=490.0)], settings)
    assert r.verdict == Verdict.REJECT and r.net_profit < 0
    assert any("loses money" in x for x in r.reasons)


def test_mixed_lines_reject_when_non_review_line_under_floor(settings):
    r = _price([_line(500.0, 40, ProductType.IT, freight=0.0, market_unit_price=520.0),
                _line(100.0, 40, clin="0002", freight=0.0, market_unit_price=105.0)], settings)
    assert r.verdict == Verdict.REJECT and r.net_profit > 0
    assert any("0002" in x for x in r.reasons)


def test_incomplete_when_cost_or_qty_missing(settings):
    r = _price([_line(None, 10), _line(4.0, None, clin="0002")], settings)
    assert r.verdict == Verdict.INCOMPLETE
    assert r.lines[0].missing and r.lines[1].missing


def test_guess_product_type():
    assert estimator.guess_product_type("MERV 13 pleated air filter 20x20x2") == ProductType.HVAC_FILTERS
    assert estimator.guess_product_type("Toilet tissue, 2-ply, 96 rolls") == ProductType.PAPER_TOILETRIES
    assert estimator.guess_product_type("LED troffer 2x4") == ProductType.ELECTRICAL_LIGHTING
    assert estimator.guess_product_type("Widget assembly") == ProductType.GENERAL_MRO


def test_quote_sheet_sorted_by_clin(settings):
    r = _price([_line(10.0, 100, clin="0002"), _line(5.0, 100, clin="0001", description="Mop heads")], settings)
    rows = list(csv.reader(io.StringIO(estimator.quote_sheet_csv(r))))
    assert rows[0][0] == "CLIN"
    assert [row[0] for row in rows[1:3]] == ["0001", "0002"]
    assert rows[-1][1] == "TOTAL"


# --------------------------------------------------------------------------- repository and status gate

def _opp_id(settings):
    run_scan(mode="offline", settings=settings)
    with get_conn() as conn:
        return repo.list_opportunities(conn)[0].id


def test_status_gate_blocks_rejected_estimate(settings):
    opp_id = _opp_id(settings)
    with get_conn() as conn:
        # No estimate yet: the move is allowed.
        repo.set_status(conn, opp_id, BidStatus.SOURCING, settings=settings)
        est = repo.create_estimate(conn, opp_id, [_line(2.0, 50, freight=0.0)], settings=settings)
        assert est.result.verdict == Verdict.REJECT
        with pytest.raises(repo.BidRejected):
            repo.set_status(conn, opp_id, BidStatus.QUOTED, settings=settings)
        line_id = est.lines[0].id
        est = repo.save_estimate(conn, opp_id, line_updates={line_id: _line(20.0, 50, freight=0.0)}, settings=settings)
        assert est.result.verdict == Verdict.PASS
        repo.set_status(conn, opp_id, BidStatus.QUOTED, settings=settings)
        assert repo.estimate_verdicts(conn, [opp_id])[opp_id]["verdict"] == "PASS"


# --------------------------------------------------------------------------- web

def test_estimate_pages_and_api(settings):
    opp_id = _opp_id(settings)
    with TestClient(create_app(settings)) as c:
        page = c.get(f"/opportunities/{opp_id}/estimate")
        assert page.status_code == 200 and "VERDICT" in page.text.upper()
        with get_conn() as conn:
            assert repo.get_estimate(conn, opp_id, settings) is not None
            repo.delete_estimate(conn, opp_id)
            est = repo.create_estimate(conn, opp_id, [_line(None, None)], settings=settings)
        lid = est.lines[0].id

        # CSV is refused until the estimate passes.
        assert c.get(f"/opportunities/{opp_id}/estimate/quote-sheet.csv").status_code == 409

        form = {f"l{lid}_description": "Trash liners", f"l{lid}_quantity": "100",
                f"l{lid}_supplier_unit_cost": "$10.00", f"l{lid}_product_type": "janitorial",
                f"l{lid}_unit": "BX", "freight_quoted": "", "other_costs": "0"}
        r = c.post(f"/opportunities/{opp_id}/estimate", data=form)
        assert r.status_code == 200 and "PASS" in r.text

        csv_resp = c.get(f"/opportunities/{opp_id}/estimate/quote-sheet.csv")
        assert csv_resp.status_code == 200 and "TOTAL" in csv_resp.text

        r = c.post(f"/opportunities/{opp_id}/estimate/lines", follow_redirects=False)
        assert r.status_code == 303
        api = c.get(f"/api/opportunities/{opp_id}/estimate").json()
        assert len(api["lines"]) == 2 and api["result"]["verdict"] == "INCOMPLETE"
        new_id = api["lines"][1]["id"]
        assert c.post(f"/opportunities/{opp_id}/estimate/lines/{new_id}/delete",
                      follow_redirects=False).status_code == 303

        bad = c.put(f"/api/opportunities/{opp_id}/estimate", json={"lines": {"999999": {"description": "x"}}})
        assert bad.status_code == 422
        put = c.put(f"/api/opportunities/{opp_id}/estimate",
                    json={"lines": {str(lid): {"description": "Trash liners", "quantity": 50,
                                               "supplier_unit_cost": 2, "freight": 0}}})
        assert put.status_code == 200, put.text
        assert put.json()["result"]["verdict"] == "REJECT"

        blocked = c.patch(f"/api/opportunities/{opp_id}/status", json={"status": "Submitted"})
        assert blocked.status_code == 409
        html = c.post(f"/opportunities/{opp_id}/status", data={"status": "Quoted"})
        assert html.status_code == 200 and "estimate is REJECT" in html.text

        assert c.post(f"/opportunities/{opp_id}/estimate/reset", follow_redirects=False).status_code == 303
        assert "Estimate" in c.get(f"/opportunities/{opp_id}").text


# --------------------------------------------------------------------------- CLI

def test_cli_estimate(settings, tmp_path, monkeypatch, capsys):
    import main

    opp_id = _opp_id(settings)
    out = tmp_path / "quote.csv"
    with get_conn() as conn:
        n = len(repo.create_estimate(conn, opp_id, [_line(None, None)], settings=settings).lines)
    assert n == 1
    monkeypatch.setattr(sys, "argv", ["main.py", "estimate", str(opp_id), "--cost", "1=$2", "--qty", "1=50",
                                      "--type", "1=janitorial", "--freight", "1=0"])
    assert main.main() == 3
    assert "REJECT" in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", ["main.py", "estimate", str(opp_id), "--cost", "1=20", "--csv", str(out)])
    assert main.main() == 0
    assert out.read_text().splitlines()[0].startswith("CLIN")

    monkeypatch.setattr(sys, "argv", ["main.py", "estimate", str(opp_id), "--cost", "9=1"])
    assert main.main() == 2
    monkeypatch.setattr(sys, "argv", ["main.py", "estimate", str(opp_id), "--type", "1=spaceships"])
    assert main.main() == 2


# --------------------------------------------------------------------------- REVIEW: gate, CSV, CLI, migration

def test_review_estimate_passes_gate_and_csv(settings):
    opp_id = _opp_id(settings)
    review_line = _line(500.0, 40, ProductType.IT, freight=0.0, market_unit_price=520.0)
    with get_conn() as conn:
        est = repo.create_estimate(conn, opp_id, [review_line], settings=settings)
        assert est.result.verdict == Verdict.REVIEW
        repo.set_status(conn, opp_id, BidStatus.QUOTED, settings=settings)
        assert repo.estimate_verdicts(conn, [opp_id])[opp_id]["verdict"] == "REVIEW"
    with TestClient(create_app(settings)) as c:
        page = c.get(f"/opportunities/{opp_id}/estimate")
        assert "REVIEW" in page.text and "Bid anyway" in page.text
        csv_resp = c.get(f"/opportunities/{opp_id}/estimate/quote-sheet.csv")
        assert csv_resp.status_code == 200 and "TOTAL" in csv_resp.text


def test_cli_market_flag_review_exit_code(settings, monkeypatch, capsys):
    import main

    opp_id = _opp_id(settings)
    with get_conn() as conn:
        repo.create_estimate(conn, opp_id, [_line(None, None)], settings=settings)
    monkeypatch.setattr(sys, "argv", ["main.py", "estimate", str(opp_id), "--cost", "1=500", "--qty", "1=40",
                                      "--type", "1=it", "--freight", "1=0", "--market", "1=$520"])
    assert main.main() == 4
    out = capsys.readouterr().out
    assert "REVIEW" in out and "514.80*" in out
    monkeypatch.setattr(sys, "argv", ["main.py", "estimate", str(opp_id), "--market", "1=abc"])
    assert main.main() == 2


def _insert_min(conn, table, **values):
    """Insert a row filling any other NOT NULL column that has no default with a plain value."""
    for _, name, typ, notnull, default, pk in conn.execute(f"PRAGMA table_info({table})"):
        if notnull and default is None and not pk and name not in values:
            values[name] = 1 if typ.upper() in ("INTEGER", "REAL") else "2026-01-01T00:00:00+00:00"
    cols = ", ".join(values)
    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' * len(values))})", list(values.values()))
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def test_migration_3_keeps_v2_estimates(settings):
    """A database at the phase-1 schema (v2) with an estimate upgrades without losing it."""
    import sqlite3

    from app import db

    path = settings.database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA foreign_keys = ON")
    for version, sql in enumerate(db.MIGRATIONS[:2], start=1):
        for stmt in db._split_sql(sql):
            raw.execute(stmt)
        raw.execute(f"PRAGMA user_version = {version}")
    opp = _insert_min(raw, "opportunities", notice_id="N-1", title="Trash liners")
    est = _insert_min(raw, "estimates", opportunity_id=opp, verdict="PASS")
    _insert_min(raw, "estimate_lines", estimate_id=est, description="Trash liners", quantity=100,
                supplier_unit_cost=10.0, product_type="janitorial")
    raw.commit()
    raw.close()

    with get_conn() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        row = conn.execute("SELECT description, quantity, market_unit_price FROM estimate_lines").fetchone()
        assert tuple(row) == ("Trash liners", 100, None)
        assert conn.execute("SELECT verdict FROM estimates WHERE id = ?", (est,)).fetchone()[0] == "PASS"
        # The rebuilt tables accept REVIEW and market prices, and deletes still cascade.
        est2 = repo.save_estimate(conn, opp, line_updates={1: _line(500.0, 40, ProductType.IT, freight=0.0,
                                                                     market_unit_price=520.0)}, settings=settings)
        assert est2.result.verdict == Verdict.REVIEW and est2.lines[0].market_unit_price == 520.0
        repo.delete_estimate(conn, opp)
        assert conn.execute("SELECT COUNT(*) FROM estimate_lines").fetchone()[0] == 0
