from datetime import date

from app import repository as repo
from app.db import get_conn
from app.services.daily_brief import generate_brief
from app.services.scanner import run_scan


def test_offline_scan_dedups_and_applies_amendment(settings):
    first = run_scan(mode="offline", settings=settings)
    assert first.new >= 5
    assert first.amendments == 1           # MOCK-0009 amends MOCK-0001's solicitation
    assert first.enriched == first.new
    assert not first.errors

    second = run_scan(mode="offline", settings=settings)
    assert second.new == 0 and second.amendments == 0
    assert second.duplicates == second.fetched  # nothing re-fetched or re-enriched
    assert second.descriptions_fetched == 0 and second.usaspending_calls == 0

    with get_conn() as conn:
        rows = repo.list_opportunities(conn)
        titles = [r.title for r in rows]
        assert not any("Elevator" in t or "Design-Build" in t for t in titles)
        hvac = next(r for r in rows if r.solicitation_number == "MOCK-36C25727Q0101")
        assert hvac.amendment_count == 1
        detail = repo.get_opportunity(conn, hvac.id)
        assert detail.analysis is not None and detail.benchmarks


def test_brief_has_all_sections(settings):
    run_scan(mode="offline", settings=settings)
    result = generate_brief(date.today(), settings=settings)
    md = result.markdown
    assert result.md_path.name == f"{date.today().isoformat()}_briefing.md"
    assert result.md_path.exists() and result.html_path.exists()
    for needle in ("Top micro-purchases", "Historical price check", "Recommended sourcing",
                   "Draft RFQ email", "SDVOSB", "blind drop-ship", "Compliance notes"):
        assert needle in md, needle
    assert result.count >= 5


def test_purge_mock(settings):
    run_scan(mode="offline", settings=settings)
    with get_conn() as conn:
        removed = repo.delete_mock_data(conn)
        assert removed >= 5
        assert repo.list_opportunities(conn, include_closed=True) == []
    again = run_scan(mode="offline", settings=settings)
    assert again.new >= 5  # seen-list cleared too, so sample data can be reloaded
