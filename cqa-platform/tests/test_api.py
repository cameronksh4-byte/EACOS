"""CRUD endpoints, QC human-review gate, exports and pages."""
from .conftest import SAMPLES


def test_seeded_on_first_run(client):
    tasks = client.get("/api/launch-tasks").json()
    titles = [t["title"] for t in tasks]
    assert any("HHS Ethics" in t for t in titles)
    assert any("SAM.gov" in t for t in titles)
    assert sum(1 for t in tasks if t["category"] == "RGV Local Portal") == 10
    vvl = next(t for t in tasks if "Veteran Verification Letter" in t["title"])
    assert vvl["status"] == "Active"
    hhs = next(t for t in tasks if "HHS Ethics" in t["title"])
    assert "HHSC" in hhs["warning"]


def test_launch_task_crud(client):
    r = client.post("/api/launch-tasks", json={"category": "Insurance", "title": "Commercial auto", "cost": 1200})
    assert r.status_code == 201
    tid = r.json()["id"]
    r = client.patch(f"/api/launch-tasks/{tid}", json={"status": "Submitted", "target_date": "2026-12-15"})
    assert r.json()["status"] == "Submitted" and r.json()["target_date"] == "2026-12-15"
    assert client.patch(f"/api/launch-tasks/{tid}", json={"status": "Done"}).status_code == 422
    assert client.delete(f"/api/launch-tasks/{tid}").status_code == 204
    assert client.get(f"/api/launch-tasks/{tid}").status_code == 404


def test_solicitation_crud_and_rules(client):
    r = client.post("/api/solicitations", json={"agency": "City of McAllen", "solicitation_number": "Q-1",
                                                 "level": "Federal", "estimated_value": 9000})
    assert r.status_code == 201
    s = r.json()
    assert s["purchase_category"] == "Federal micro-purchase"
    assert s["go_score"].endswith("/9") and not s["hhs_conflict"]
    checklist = {q: True for q in s["checklist"]}
    r = client.patch(f"/api/solicitations/{s['id']}", json={"checklist": checklist, "stage": "Go"})
    assert r.json()["recommendation"].startswith("Go") and r.json()["stage"] == "Go"
    hhs = client.post("/api/solicitations", json={"agency": "Texas Health and Human Services Commission"}).json()
    assert hhs["hhs_conflict"] and hhs["recommendation"].startswith("No-Go")
    assert client.delete(f"/api/solicitations/{s['id']}").status_code == 204


def test_prime_crud_and_template_render(client):
    r = client.post("/api/primes", json={"company": "Example GC", "contact_name": "Ana", "target_project": "PSJA ISD gym"})
    pid = r.json()["id"]
    assert client.patch(f"/api/primes/{pid}", json={"stage": "Contacted", "follow_up_date": "2026-12-09"}).json()["stage"] == "Contacted"
    tpl = client.get("/api/templates").json()[0]
    out = client.get(f"/api/templates/{tpl['id']}/render", params={"prime_id": pid}).json()
    assert "Ana" in out["body"] and "PSJA ISD gym" in out["subject"]
    assert "[my_name]" in out["body"]  # profile contact not filled in yet
    assert client.delete(f"/api/primes/{pid}").status_code == 204


def test_qc_report_requires_human_review(client):
    notes = (SAMPLES / "sample_field_notes.txt").read_text()
    r = client.post("/api/qc-reports", json={"project_name": "Test", "report_date": "2026-12-02", "notes": notes,
                                             "photo_filenames": ["IMG_0412_missing_rapid_shutdown_label.jpg", "guardrail_gap.jpg"],
                                             "provider": "mock"})
    assert r.status_code == 201
    rec = r.json()
    assert rec["status"] == "Needs Review" and rec["report"]["requires_human_review"] is True
    defs = rec["report"]["deficiencies"]
    assert any(d["severity"] == "Critical" for d in defs)  # fall protection
    assert any(c["section"] == "690.12" for d in defs for c in d["citations"])
    flags = rec["report"]["review_flags"]
    rid = rec["id"]
    # draft PDF is available before review
    pdf = client.get(f"/api/qc-reports/{rid}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # finalize refused without attestation, without all flags, or without reviewer
    base = {"reviewer_name": "C. Reviewer", "attest": True, "acknowledged_flags": list(range(len(flags)))}
    assert client.post(f"/api/qc-reports/{rid}/finalize", json={**base, "attest": False}).status_code == 409
    assert client.post(f"/api/qc-reports/{rid}/finalize", json={**base, "acknowledged_flags": []}).status_code == 409
    assert client.post(f"/api/qc-reports/{rid}/finalize", json={**base, "reviewer_name": "X"}).status_code == 422
    r = client.post(f"/api/qc-reports/{rid}/finalize", json=base)
    assert r.status_code == 200 and r.json()["status"] == "Final" and r.json()["report"]["requires_human_review"] is False
    # edits blocked while final; allowed after reopen
    assert client.put(f"/api/qc-reports/{rid}/report", json=r.json()["report"]).status_code == 409
    assert client.post(f"/api/qc-reports/{rid}/reopen").json()["status"] == "Needs Review"
    assert client.put(f"/api/qc-reports/{rid}/report", json=r.json()["report"]).status_code == 200


def test_reconciliation_endpoints(client):
    r = client.post("/api/reconciliations", data={"use_sample": "true", "project_name": "Sample", "pay_app_number": "4"})
    assert r.status_code == 201
    run_id = r.json()["id"]
    assert r.json()["summary"]["flag_counts"]["High"] > 0
    assert client.get(f"/api/reconciliations/{run_id}/csv").text.startswith("Item,")
    assert client.get(f"/api/reconciliations/{run_id}/pdf").content[:4] == b"%PDF"
    sov = (SAMPLES / "sample_pay_app_g703.csv").read_bytes()
    bad = client.post("/api/reconciliations", files={"sov_file": ("a.csv", sov), "field_file": ("b.csv", b"foo,bar\n1,2\n")})
    assert bad.status_code == 422


def test_profile_capability_and_site(client, tmp_path, monkeypatch):
    prof = client.get("/api/company-profile").json()
    prof["poc_name"] = "Test Owner"
    assert client.put("/api/company-profile", json=prof).json()["poc_name"] == "Test Owner"
    assert client.get("/api/capability-statement.pdf").content[:4] == b"%PDF"
    from backend.app.services import documents
    monkeypatch.setattr(documents, "SITE_DIR", tmp_path / "site")
    assert client.post("/api/site/build").status_code == 200
    html = (tmp_path / "site" / "index.html").read_text()
    assert "Test Owner" in html and (tmp_path / "site" / "capability-statement.pdf").exists()
    # credentials not marked Active must not be claimed as held
    assert "SBA VetCert (VOSB)" not in html


def test_csv_exports(client):
    for path in ("/api/launch-tasks.csv", "/api/solicitations.csv", "/api/primes.csv"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")


def test_html_pages_render(client):
    for path in ("/", "/launch", "/launch/new", "/bids", "/primes", "/qa", "/recon", "/capability"):
        assert client.get(path).status_code == 200, path


def test_vetcert_label_follows_task_title(client):
    from backend.app.services.documents import credential_lists

    class T:
        def __init__(self, title, status):
            self.title, self.status = title, status
    held, _ = credential_lists([T("SBA VetCert SDVOSB", "Active"), T("Texas VetHUB certification (Comptroller)", "Active")])
    assert "SBA VetCert SDVOSB" in held and "Texas VetHUB certified" in held
    held, pending = credential_lists([T("SBA VetCert (VOSB / SDVOSB)", "Not Started")])
    assert held == [] and pending == ["SBA VetCert"]
