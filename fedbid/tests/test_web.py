import time

from fastapi.testclient import TestClient

from app import repository as repo
from app.db import get_conn
from app.services.daily_brief import generate_brief
from app.services.scanner import run_scan
from app.web.main import create_app


def _client(settings):
    run_scan(mode="offline", settings=settings)
    generate_brief(settings=settings)
    return TestClient(create_app(settings))


def _first_id():
    with get_conn() as conn:
        return repo.list_opportunities(conn)[0].id


def test_html_pages_render(settings):
    with _client(settings) as c:
        opp_id = _first_id()
        for path in ("/", "/opportunities", f"/opportunities/{opp_id}", "/calculator", "/briefings",
                     "/opportunities?status=New&q=filter", "/static/style.css", "/static/htmx.min.js"):
            r = c.get(path)
            assert r.status_code == 200, path
        home = c.get("/").text
        assert "Daily briefing" in home and "Top micro-purchases" in home
        detail = c.get(f"/opportunities/{opp_id}").text
        assert "RFQ email" in detail and "Where to source" in detail
        partial = c.get("/opportunities?q=glove", headers={"HX-Request": "true", "HX-Target": "opp-table"}).text
        assert partial.lstrip().startswith('<div id="opp-table"')
        brief_date = c.get("/api/brief", ).status_code  # GET not allowed: 405
        assert brief_date == 405


def test_status_notes_pricing_and_quotes_forms(settings):
    with _client(settings) as c:
        opp_id = _first_id()
        r = c.post(f"/opportunities/{opp_id}/status", data={"status": "Sourcing", "note": "called Grainger"})
        assert r.status_code == 200 and "Sourcing" in r.text and "called Grainger" in r.text
        assert c.post(f"/opportunities/{opp_id}/status", data={"status": "Bogus"}).status_code == 422
        assert "Saved" in c.post(f"/opportunities/{opp_id}/notes", data={"notes": "ask about lead time"}).text

        form = {"unit_cost": "12.50", "quantity": "40", "shipping_total": "25", "other_costs": "0",
                "markup_pct": "20", "card_fee_pct": "0", "opportunity_id": str(opp_id)}
        calc = c.post("/pricing/calc", data=form)
        assert calc.status_code == 200 and "Net profit" in calc.text
        assert "numbers only" in c.post("/pricing/calc", data={**form, "unit_cost": "abc"}).text

        saved = c.post(f"/opportunities/{opp_id}/quotes", data={**form, "distributor": "Grainger (Government)",
                                                                "part_number": "4YT59"})
        assert saved.status_code == 200 and "4YT59" in saved.text
        quote_id = c.get(f"/api/opportunities/{opp_id}").json()["quotes"][0]["id"]
        gone = c.post(f"/opportunities/{opp_id}/quotes/{quote_id}/delete")
        assert "4YT59" not in gone.text


def test_json_api(settings):
    with _client(settings) as c:
        assert c.get("/api/health").json()["ok"]
        assert c.get("/api/quota").json()["has_sam_key"] is False
        items = c.get("/api/opportunities").json()
        assert items and all("relevance_score" in i for i in items)
        opp_id = items[0]["id"]
        detail = c.get(f"/api/opportunities/{opp_id}").json()
        assert detail["analysis"]["distributors"]
        assert c.patch(f"/api/opportunities/{opp_id}/status", json={"status": "Quoted"}).json()["status"] == "Quoted"
        assert c.put(f"/api/opportunities/{opp_id}/notes", json={"notes": "x"}).json()["notes"] == "x"
        email = c.get(f"/api/opportunities/{opp_id}/rfq-email").json()["email"]
        assert "SDVOSB" in email and "drop-ship" in email.lower()
        q = c.post(f"/api/opportunities/{opp_id}/quotes", json={
            "unit_cost": 10, "quantity": 5, "shipping_total": 8, "markup_pct": 18, "distributor": "Fastenal"})
        assert q.status_code == 201
        assert c.delete(f"/api/opportunities/{opp_id}/quotes/{q.json()['id']}").status_code == 204
        calc = c.post("/api/pricing/calc", json={"unit_cost": 10, "quantity": 5, "shipping_total": 8, "markup_pct": 18})
        assert calc.json()["acquisition_band"] == "Micro-purchase"
        assert c.get("/api/opportunities/999999").status_code == 404
        assert c.post("/api/scan", json={"mode": "live"}).status_code == 400  # no SAM key
        brief = c.post("/api/brief").json()
        assert brief["items"] >= 5
        assert c.get(f"/briefings/{brief['brief_date']}").status_code == 200
        assert c.get(f"/briefings/{brief['brief_date']}/download?fmt=md").status_code == 200
        assert c.get("/briefings/not-a-date").status_code == 400


def test_background_offline_scan(settings):
    with TestClient(create_app(settings)) as c:
        r = c.post("/api/scan", json={"mode": "offline"})
        assert r.status_code == 202
        for _ in range(100):
            state = c.get("/api/scan").json()
            if not state["running"]:
                break
            time.sleep(0.1)
        assert state["last"]["new"] >= 5 and state["error"] is None
        assert "Scan finished" in c.get("/actions/scan-status").text
