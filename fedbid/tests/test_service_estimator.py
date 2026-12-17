"""Service estimator: labor math, overhead/G&A/profit, bonds, option years, price to beat,
limitations on subcontracting, the status gate, web routes and the CLI."""
from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient

from app import repository as repo
from app.db import get_conn
from app.schemas import (BidStatus, EstimateInputs, EstimateLineIn, ProductType, ServiceCategory, ServiceInputs,
                         ServiceLineIn, Verdict, WageRule, WorkType)
from app.services import service_estimator as se
from app.services.scanner import run_scan
from app.web.main import create_app

L, S, M, E = ServiceCategory.LABOR, ServiceCategory.SUBCONTRACTOR, ServiceCategory.MATERIALS, ServiceCategory.EQUIPMENT


def _labor(hours, wage, fringe, **kw):
    return ServiceLineIn(category=L, description=kw.pop("description", "Janitor"), hours=hours, wage_rate=wage,
                         fringe_rate=fringe, **kw)


def _cost(cat, amount, **kw):
    return ServiceLineIn(category=cat, description=kw.pop("description", cat.value), amount=amount, **kw)


def _price(lines, settings, **inputs):
    return se.price_service_estimate(lines, ServiceInputs(**inputs), settings)


def _opp_id(settings):
    run_scan(mode="offline", settings=settings)
    with get_conn() as conn:
        return repo.list_opportunities(conn)[0].id


# --------------------------------------------------------------------------- labor and cost build-up

def test_sca_labor_cost_includes_leave_burden_and_fringe(settings):
    r = _price([_labor(100, 20.0, 5.0)], settings, wage_rule=WageRule.SCA)
    # 20 * 1.06 * 1.15 + 5 * 1.06 = 24.38 + 5.30 = 29.68 per hour
    assert r.lines[0].cost_per_hour == pytest.approx(29.68)
    assert r.labor_cost == pytest.approx(2968.0)
    assert r.paid_leave_pct == 6


def test_dba_labor_has_no_paid_leave(settings):
    r = _price([_labor(100, 20.0, 5.0)], settings, work_type=WorkType.SPECIALTY_TRADE, wage_rule=WageRule.DBA)
    assert r.lines[0].cost_per_hour == pytest.approx(20 * 1.15 + 5)
    assert r.paid_leave_pct == 0


def test_overhead_ga_profit_stack(settings):
    lines = [_labor(100, 20.0, 5.0), _cost(M, 1000.0), _cost(S, 2000.0, similarly_situated=True)]
    r = _price(lines, settings, option_years=0)
    labor = 2968.0
    overhead = labor * 0.15
    ga = (labor + overhead + 3000.0) * 0.08
    cost = labor + overhead + 3000.0 + ga
    assert r.overhead == pytest.approx(overhead, abs=0.01)
    assert r.ga == pytest.approx(ga, abs=0.01)
    assert r.base_cost == pytest.approx(cost, abs=0.01)
    assert r.rules_base_price == pytest.approx(cost * 1.12, abs=0.01)
    assert r.price_total == r.base_price == r.rules_base_price
    assert r.margin_pct == pytest.approx(12 / 112 * 100, abs=0.05)
    assert r.verdict == Verdict.PASS
    # line prices add up to the base price exactly
    assert sum(p.base_price for p in r.lines) == pytest.approx(r.base_price, abs=0.001)
    assert r.lines[0].billing_rate == pytest.approx(r.lines[0].base_price / 100, abs=0.01)


def test_missing_fringe_is_incomplete_unless_no_wage_rule(settings):
    r = _price([_labor(100, 20.0, None)], settings, wage_rule=WageRule.SCA)
    assert r.verdict == Verdict.INCOMPLETE
    assert any("fringe" in x or "health" in x for x in r.reasons)
    r2 = _price([_labor(100, 20.0, None)], settings, wage_rule=WageRule.NONE)
    assert r2.verdict == Verdict.PASS


def test_missing_hours_or_empty_is_incomplete(settings):
    assert _price([_labor(None, 20.0, 5.0)], settings).verdict == Verdict.INCOMPLETE
    assert _price([], settings).verdict == Verdict.INCOMPLETE
    assert _price([_cost(M, None)], settings).verdict == Verdict.INCOMPLETE


# --------------------------------------------------------------------------- bonds and option years

def test_bond_only_for_construction_at_threshold(settings):
    big = [_cost(M, 140_000.0)]
    svc = _price(big, settings, work_type=WorkType.SERVICES, wage_rule=WageRule.NONE)
    assert not svc.bond_required and svc.bond_premium == 0
    con = _price(big, settings, work_type=WorkType.GENERAL_CONSTRUCTION, wage_rule=WageRule.DBA)
    assert con.bond_required
    assert con.bond_premium == pytest.approx(con.base_price * 0.025, abs=0.01)
    # margin is still the profit rate after the bond
    assert con.margin_pct == pytest.approx(12 / 112 * 100, abs=0.05)
    assert any("Miller Act" in w for w in con.warnings)
    small = _price([_cost(M, 50_000.0)], settings, work_type=WorkType.SPECIALTY_TRADE, wage_rule=WageRule.DBA)
    assert not small.bond_required
    assert any("payment protection" in w for w in small.warnings)


def test_option_years_escalate(settings):
    r = _price([_cost(M, 10_000.0)], settings, wage_rule=WageRule.NONE, option_years=2, escalation_pct=5)
    assert r.year_labels == ["Base year", "Option year 1", "Option year 2"]
    b = r.base_price
    assert r.year_prices == pytest.approx([b, b * 1.05, b * 1.05 ** 2], abs=0.02)
    assert r.price_total == pytest.approx(sum(r.year_prices), abs=0.001)
    assert r.lines[0].line_total == pytest.approx(r.price_total, abs=0.02)
    # default escalation comes from settings
    assert _price([_cost(M, 10_000.0)], settings, option_years=1).escalation_pct == 3


# --------------------------------------------------------------------------- price to beat

def test_price_to_beat_lowers_price_and_can_flag_review(settings):
    lines = [_cost(M, 10_000.0)]
    rules = _price(lines, settings, wage_rule=WageRule.NONE).rules_base_price  # ~ 10,800 * 1.12
    r = _price(lines, settings, wage_rule=WageRule.NONE, price_to_beat=12_000)
    assert r.price_basis == "price_to_beat"
    assert r.base_price == pytest.approx(12_000 * 0.98)
    assert r.base_price < rules
    assert r.verdict == Verdict.REVIEW
    assert r.min_passing_base_price and r.min_passing_base_price > r.base_price
    loss = _price(lines, settings, wage_rule=WageRule.NONE, price_to_beat=10_000)
    assert loss.verdict == Verdict.REJECT
    room = _price(lines, settings, wage_rule=WageRule.NONE, price_to_beat=20_000)
    assert room.price_basis == "rules" and any("room" in w for w in room.warnings)


# --------------------------------------------------------------------------- limitations on subcontracting

def test_los_rejects_on_set_aside_and_warns_otherwise(settings):
    lines = [_labor(100, 20.0, 5.0), _cost(S, 20_000.0)]
    sa = _price(lines, settings, set_aside=True)
    assert sa.los_pct > 50 and sa.verdict == Verdict.REJECT
    open_ = _price(lines, settings, set_aside=False)
    assert open_.verdict == Verdict.PASS and any("125.6" in w for w in open_.warnings)
    # a similarly situated sub counts as your own work
    ss = _price([_labor(100, 20.0, 5.0), _cost(S, 20_000.0, similarly_situated=True)], settings, set_aside=True)
    assert ss.los_pct == 0 and ss.verdict == Verdict.PASS
    # general construction allows 85%
    gc = _price([_labor(100, 20.0, 5.0), _cost(S, 20_000.0)], settings, set_aside=True,
                work_type=WorkType.GENERAL_CONSTRUCTION, wage_rule=WageRule.DBA)
    assert gc.los_limit_pct == 85 and gc.verdict == Verdict.PASS


def test_guess_work_type_and_recommendation(settings):
    assert se.guess_work_type("238160", "") == WorkType.SPECIALTY_TRADE
    assert se.guess_work_type("236220", "") == WorkType.GENERAL_CONSTRUCTION
    assert se.guess_work_type("", "Z2JZ") == WorkType.GENERAL_CONSTRUCTION
    assert se.guess_work_type("561720", "S201") == WorkType.SERVICES
    assert se.default_wage_rule(WorkType.SERVICES) == WageRule.SCA
    assert se.default_wage_rule(WorkType.SPECIALTY_TRADE) == WageRule.DBA


def test_quote_sheet_csv(settings):
    r = _price([_labor(2080, 15.0, 5.0, clin="0001"), _cost(M, 500.0, clin="0002")], settings, option_years=1)
    rows = list(csv.reader(io.StringIO(se.quote_sheet_csv(r))))
    assert rows[0] == ["CLIN", "Description", "Type", "Hours", "Rate / hour", "Base year", "Option year 1", "Total"]
    assert rows[1][0] == "0001" and rows[1][3] == "2080"
    assert rows[-1][1] == "Total" and float(rows[-1][-1]) == pytest.approx(r.price_total)


# --------------------------------------------------------------------------- repository, gate, migration

def test_repository_round_trip_and_gate(settings):
    opp_id = _opp_id(settings)
    with get_conn() as conn:
        est = repo.create_service_estimate(conn, opp_id, [_labor(None, None, None)], settings=settings)
        assert est.result.verdict == Verdict.INCOMPLETE
        repo.set_status(conn, opp_id, BidStatus.SOURCING, settings=settings)
        with pytest.raises(repo.BidRejected, match="service"):
            repo.set_status(conn, opp_id, BidStatus.QUOTED, settings=settings)
        line = est.lines[0]
        est = repo.save_service_estimate(conn, opp_id, None, {line.id: _labor(100, 20.0, 5.0)}, settings=settings)
        assert est.result.verdict == Verdict.PASS
        est = repo.add_service_line(conn, opp_id, _cost(M, 2500.0), settings=settings)
        assert [l.line_no for l in est.lines] == [1, 2]
        est = repo.delete_service_line(conn, opp_id, est.lines[0].id, settings=settings)
        assert [l.line_no for l in est.lines] == [1] and est.lines[0].category == M
        repo.set_status(conn, opp_id, BidStatus.QUOTED, settings=settings)
        summ = repo.estimate_summaries(conn, [opp_id])[opp_id]
        assert summ["service"]["verdict"] == "PASS"
        # the estimate saved last decides the gate: a failing product estimate saved later blocks again
        repo.set_status(conn, opp_id, BidStatus.SOURCING, settings=settings)
        repo.create_estimate(conn, opp_id, [EstimateLineIn(description="x", quantity=50, supplier_unit_cost=2.0,
                                                           product_type=ProductType.JANITORIAL)],
                             settings=settings)
        assert repo.active_estimate(conn, opp_id, settings)[0] == "product"
        repo.delete_service_estimate(conn, opp_id)
        assert repo.get_service_estimate(conn, opp_id, settings) is None
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert user_version >= 4


# --------------------------------------------------------------------------- web

def test_service_pages_api_and_csv(settings):
    opp_id = _opp_id(settings)
    with TestClient(create_app(settings)) as c:
        page = c.get(f"/opportunities/{opp_id}/service-estimate")
        assert page.status_code == 200 and "Service estimate" in page.text and 'id="svc-result"' in page.text
        detail = c.get(f"/opportunities/{opp_id}").text
        assert "Service estimate" in detail and "Product estimate" in detail
        with get_conn() as conn:
            est = repo.get_service_estimate(conn, opp_id, settings)
        labor = next(l for l in est.lines if l.category == L)
        form = {"work_type": "services", "wage_rule": "SCA", "option_years": "2", "escalation_pct": "",
                "price_to_beat": "", "notes": "WD 2015-5xxx", f"l{labor.id}_category": "labor",
                f"l{labor.id}_clin": "0001", f"l{labor.id}_description": "Janitor",
                f"l{labor.id}_hours": "2080", f"l{labor.id}_wage_rate": "15.40", f"l{labor.id}_fringe_rate": "5.36"}
        for l in est.lines:
            if l is not labor:
                form.update({f"l{l.id}_category": l.category.value, f"l{l.id}_clin": l.clin,
                             f"l{l.id}_description": l.description, f"l{l.id}_amount": "800"})
        part = c.post(f"/opportunities/{opp_id}/service-estimate", data=form)
        assert part.status_code == 200 and part.text.lstrip().startswith('<section id="svc-result"')
        assert "PASS" in part.text and "Option year 2" in part.text
        bad = c.post(f"/opportunities/{opp_id}/service-estimate", data={**form, "option_years": "x"})
        assert bad.status_code == 200 and "flag alert" in bad.text
        add = c.post(f"/opportunities/{opp_id}/service-estimate/lines", data={"category": "subcontractor"},
                     follow_redirects=False)
        assert add.status_code == 303
        api = c.get(f"/api/opportunities/{opp_id}/service-estimate").json()
        assert api["inputs"]["option_years"] == 2 and len(api["lines"]) == len(est.lines) + 1
        # the new sub line has no amount: incomplete, so the CSV is locked
        assert c.get(f"/opportunities/{opp_id}/service-estimate/quote-sheet.csv").status_code == 409
        new_line = api["lines"][-1]
        dele = c.post(f"/opportunities/{opp_id}/service-estimate/lines/{new_line['id']}/delete", follow_redirects=False)
        assert dele.status_code == 303
        sheet = c.get(f"/opportunities/{opp_id}/service-estimate/quote-sheet.csv")
        assert sheet.status_code == 200 and "Option year 2" in sheet.text
        put = c.put(f"/api/opportunities/{opp_id}/service-estimate",
                    json={"inputs": {**api["inputs"], "set_aside": True}})
        assert put.status_code == 200 and put.json()["inputs"]["set_aside"] is True
        gone = c.post(f"/opportunities/{opp_id}/service-estimate/reset", data={"then": "detail"},
                      follow_redirects=False)
        assert gone.status_code == 303 and gone.headers["location"].endswith(f"/opportunities/{opp_id}")
        with get_conn() as conn:
            assert repo.get_service_estimate(conn, opp_id, settings) is None


# --------------------------------------------------------------------------- CLI

def _run_cli(monkeypatch, *argv):
    import main
    return main.main(list(argv))


def test_cli_service_estimate(settings, monkeypatch, capsys, tmp_path):
    opp_id = _opp_id(settings)
    code = _run_cli(monkeypatch, "service-estimate", str(opp_id))
    assert code == 3 and "Created a service estimate" in capsys.readouterr().out
    out_csv = tmp_path / "svc.csv"
    code = _run_cli(monkeypatch, "service-estimate", str(opp_id), "--work-type", "services", "--wage-rule", "SCA",
                    "--options", "1", "--hours", "1=2080", "--wage", "1=15.40", "--fringe", "1=5.36",
                    "--amount", "2=600", "--add", "subcontractor:Carpet cleaning (Acme)", "--csv", str(out_csv))
    out = capsys.readouterr()
    # the new sub line has no amount yet
    assert code == 1 and "INCOMPLETE" in out.out
    code = _run_cli(monkeypatch, "service-estimate", str(opp_id), "--amount", "3=1500", "--ss", "3=yes",
                    "--csv", str(out_csv))
    out = capsys.readouterr().out
    assert code == 0 and "VERDICT: PASS" in out and out_csv.exists()
    assert "Option year 1" in out_csv.read_text()
    assert _run_cli(monkeypatch, "service-estimate", str(opp_id), "--hours", "9=1") == 2
    assert _run_cli(monkeypatch, "service-estimate", str(opp_id), "--add", "nonsense:x") == 2
    assert _run_cli(monkeypatch, "service-estimate", "99999") == 1
