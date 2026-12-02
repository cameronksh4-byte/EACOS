"""Pydantic models for the Daily QC & Deficiency Report.

`QCExtraction` is what an LLM (or the offline extractor) returns from raw field notes.
`DailyQCReport` wraps it with project metadata and the human-review state."""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Phase(str, Enum):
    preparatory = "Preparatory"
    initial = "Initial"
    follow_up = "Follow-Up"


class Severity(str, Enum):
    critical = "Critical"
    major = "Major"
    minor = "Minor"


class CodeBody(str, Enum):
    nec = "NEC"
    ibc = "IBC"
    osha = "OSHA"
    spec = "Project Spec"
    other = "Other"


class Citation(BaseModel):
    code: CodeBody
    section: str = Field(description="Section number exactly as written, e.g. '690.12' or '1926.501(b)(1)'.")
    note: str = Field(description="One short sentence on why this section applies.")


class PhaseInspection(BaseModel):
    phase: Phase
    feature_of_work: str
    findings: str
    result: str = Field(description="Acceptable, Deficient, or Pending.")


class Deficiency(BaseModel):
    description: str
    location: str
    severity: Severity
    citations: list[Citation]
    corrective_action: str
    owner: str = Field(description="Party responsible for correcting it, e.g. 'Electrical subcontractor'.")
    days_to_close: int = Field(description="Calendar days allowed to close: Critical 0-1, Major about 3, Minor about 7.")
    photo_refs: list[str] = Field(description="Photo filenames from the provided list that show this deficiency.")


class QCExtraction(BaseModel):
    weather: str
    work_performed: list[str]
    inspections: list[PhaseInspection]
    deficiencies: list[Deficiency]
    safety_observations: list[str]
    summary: str
    uncertainties: list[str] = Field(description="Anything in the notes that was unclear or assumed and must be checked by the reviewer.")


class DeficiencyOut(Deficiency):
    id: str
    target_closeout_date: str
    status: str = "Open"


class DailyQCReport(BaseModel):
    project_name: str
    project_number: str = ""
    contract_number: str = ""
    location: str = ""
    report_date: str
    inspector: str = ""
    weather: str = ""
    work_performed: list[str] = []
    inspections: list[PhaseInspection] = []
    deficiencies: list[DeficiencyOut] = []
    safety_observations: list[str] = []
    photos: list[dict] = []
    summary: str = ""
    generated_by: str = "mock"
    requires_human_review: bool = True
    review_flags: list[str] = []
