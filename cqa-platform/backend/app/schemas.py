"""Pydantic v2 request/response schemas for the JSON API."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Status = Literal["Not Started", "In Progress", "Submitted", "Active"]
Category = Literal["Compliance & Legal", "Procurement Registration", "RGV Local Portal", "Training & Credentials", "Insurance"]
BidStage = Literal["Identified", "Reviewing", "Go", "No-Go", "Submitted", "Awarded", "Lost"]
Level = Literal["Federal", "Texas State", "Texas Local"]
PrimeType = Literal["General Contractor", "Electrical Contractor", "Solar EPC", "Other"]
OutreachStage = Literal["Research", "Contacted", "Meeting Set", "Sample Sent", "Teaming Discussion", "Teaming Agreement", "Inactive"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- Launch tasks -----------------------------------------------------------
class LaunchTaskIn(BaseModel):
    category: Category
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    status: Status = "Not Started"
    target_date: date | None = None
    cost: float | None = Field(default=None, ge=0)
    portal_url: str = ""
    renewal_date: date | None = None
    expiration_date: date | None = None
    notes: str = ""
    warning: str = ""
    sort_order: int = 0


class LaunchTaskUpdate(BaseModel):
    category: Category | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: Status | None = None
    target_date: date | None = None
    cost: float | None = Field(default=None, ge=0)
    portal_url: str | None = None
    renewal_date: date | None = None
    expiration_date: date | None = None
    notes: str | None = None


class LaunchTaskOut(ORM, LaunchTaskIn):
    id: int
    updated_at: datetime | None = None


# ---- Solicitations ------------------------------------------------------------
class SolicitationIn(BaseModel):
    agency: str = Field(min_length=1, max_length=200)
    solicitation_number: str = ""
    title: str = ""
    level: Level = "Texas Local"
    naics: str = ""
    nigp: str = ""
    due_date: date | None = None
    estimated_value: float | None = Field(default=None, ge=0)
    stage: BidStage = "Identified"
    url: str = ""
    checklist: dict[str, bool] | None = None
    notes: str = ""


class SolicitationUpdate(BaseModel):
    agency: str | None = None
    solicitation_number: str | None = None
    title: str | None = None
    level: Level | None = None
    naics: str | None = None
    nigp: str | None = None
    due_date: date | None = None
    estimated_value: float | None = Field(default=None, ge=0)
    stage: BidStage | None = None
    url: str | None = None
    checklist: dict[str, bool] | None = None
    notes: str | None = None


class SolicitationOut(ORM):
    id: int
    agency: str
    solicitation_number: str
    title: str
    level: str
    naics: str
    nigp: str
    due_date: date | None
    estimated_value: float | None
    stage: str
    url: str
    checklist: dict[str, bool]
    notes: str
    is_sample: bool
    # computed
    purchase_category: str = ""
    hhs_conflict: bool = False
    go_score: str = ""
    recommendation: str = ""


# ---- Prime contacts -----------------------------------------------------------
class PrimeIn(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    company_type: PrimeType = "General Contractor"
    city: str = ""
    target_project: str = ""
    contact_name: str = ""
    contact_role: str = ""
    email: str = ""
    phone: str = ""
    linkedin: str = ""
    website: str = ""
    sample_report_sent: bool = False
    stage: OutreachStage = "Research"
    follow_up_date: date | None = None
    notes: str = ""


class PrimeUpdate(BaseModel):
    company: str | None = None
    company_type: PrimeType | None = None
    city: str | None = None
    target_project: str | None = None
    contact_name: str | None = None
    contact_role: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin: str | None = None
    website: str | None = None
    sample_report_sent: bool | None = None
    stage: OutreachStage | None = None
    follow_up_date: date | None = None
    notes: str | None = None


class PrimeOut(ORM, PrimeIn):
    id: int


class TemplateIn(BaseModel):
    name: str = Field(min_length=1)
    channel: Literal["Email", "LinkedIn"] = "Email"
    subject: str = ""
    body: str = ""


class TemplateOut(ORM, TemplateIn):
    id: int


class RenderedTemplate(BaseModel):
    subject: str
    body: str


# ---- QC reports -------------------------------------------------------------------
class QCGenerateIn(BaseModel):
    project_name: str = Field(min_length=1)
    project_number: str = ""
    contract_number: str = ""
    location: str = ""
    report_date: date
    inspector: str = ""
    notes: str = Field(min_length=1)
    photo_filenames: list[str] = []
    provider: Literal["auto", "anthropic", "openai", "mock"] = "auto"

    @field_validator("photo_filenames")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        return [p.strip() for p in v if p and p.strip()]


class FinalizeIn(BaseModel):
    reviewer_name: str = Field(min_length=2)
    attest: bool = Field(description="Reviewer confirms they verified every finding, severity, owner, date and citation.")
    acknowledged_flags: list[int] = Field(default_factory=list, description="Indexes of review_flags the reviewer resolved.")
    review_notes: str = ""


class QCReportOut(ORM):
    id: int
    project_name: str
    report_date: date
    inspector: str
    source: str
    status: str
    reviewer_name: str
    reviewed_at: datetime | None
    report: dict
    created_at: datetime


# ---- Company profile ---------------------------------------------------------------
class CompanyProfileIn(BaseModel):
    company_name: str = Field(min_length=1)
    tagline: str = ""
    city: str = ""
    service_area: str = ""
    poc_name: str = ""
    poc_title: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    uei: str = ""
    cage: str = ""
    naics: list[str] = []
    nigp: list[str] = []
    overview: str = ""
    core_competencies: list[str] = []
    differentiators: list[str] = []
    past_performance: list[str] = []
