from backend.app.config import Settings
from backend.app.services import qa_extraction
from backend.app.services.qa_schemas import QCExtraction

from .conftest import SAMPLES

META = {"project_name": "P", "report_date": "2026-12-02"}


def test_mock_extraction_classifies_sample_notes():
    notes = (SAMPLES / "sample_field_notes.txt").read_text()
    ext = qa_extraction.mock_extract(notes, ["IMG_0419_guardrail_gap_row3.jpg"])
    assert ext.weather.startswith("clear skies")
    sev = {d.description[:20]: d.severity.value for d in ext.deficiencies}
    assert "Critical" in sev.values()
    assert any(i.phase.value == "Preparatory" for i in ext.inspections)
    assert any(i.phase.value == "Follow-Up" and i.result == "Acceptable" for i in ext.inspections)
    guard = next(d for d in ext.deficiencies if "Guardrail" in d.description)
    assert guard.photo_refs == ["IMG_0419_guardrail_gap_row3.jpg"]


def test_build_report_dates_ids_and_flags():
    notes = "Rapid shutdown label missing at the main disconnect.\nTwo installers on the roof edge without harnesses."
    report, source = qa_extraction.build_report(META, notes, ["unused.jpg"], Settings(llm_provider="mock"))
    assert source == "mock"
    ids = [d.id for d in report.deficiencies]
    assert ids == ["D-001", "D-002"]
    crit = next(d for d in report.deficiencies if d.severity.value == "Critical")
    assert crit.target_closeout_date == "2026-12-02"
    assert report.requires_human_review is True
    assert any("Draft only" in f for f in report.review_flags)
    assert any("unused.jpg" in f for f in report.review_flags)
    assert any("Critical deficiencies" in f for f in report.review_flags)


def test_ai_failure_falls_back_to_offline(monkeypatch):
    def boom(*a, **k):
        raise qa_extraction.LLMError("simulated outage")
    monkeypatch.setattr(qa_extraction, "anthropic_extract", boom)
    report, source = qa_extraction.build_report(META, "Grounding lug not torqued at row 5.", [], Settings(llm_provider="anthropic"))
    assert source == "mock"
    assert any("simulated outage" in f for f in report.review_flags)


def test_ai_photo_refs_outside_upload_list_are_dropped(monkeypatch):
    fake = QCExtraction.model_validate({
        "weather": "Clear", "work_performed": [], "inspections": [], "safety_observations": [], "summary": "s",
        "uncertainties": [],
        "deficiencies": [{"description": "Label missing", "location": "MSP", "severity": "Minor", "citations": [],
                          "corrective_action": "Install", "owner": "EC", "days_to_close": 7,
                          "photo_refs": ["real.jpg", "invented.jpg"]}],
    })
    monkeypatch.setattr(qa_extraction, "anthropic_extract", lambda *a, **k: fake)
    report, source = qa_extraction.build_report(META, "x", ["real.jpg"], Settings(llm_provider="anthropic"))
    assert source == "anthropic"
    assert report.deficiencies[0].photo_refs == ["real.jpg"]
    assert report.deficiencies[0].target_closeout_date == "2026-12-09"
    assert any("invented.jpg" in f for f in report.review_flags)


def test_schema_is_valid_json_schema():
    schema = QCExtraction.model_json_schema()
    assert "deficiencies" in schema["properties"]
