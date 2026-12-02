"""ORM tables."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

TASK_STATUSES = ("Not Started", "In Progress", "Submitted", "Active")
TASK_CATEGORIES = (
    "Compliance & Legal",
    "Procurement Registration",
    "RGV Local Portal",
    "Training & Credentials",
    "Insurance",
)
BID_STAGES = ("Identified", "Reviewing", "Go", "No-Go", "Submitted", "Awarded", "Lost")
PRIME_TYPES = ("General Contractor", "Electrical Contractor", "Solar EPC", "Other")
OUTREACH_STAGES = ("Research", "Contacted", "Meeting Set", "Sample Sent", "Teaming Discussion", "Teaming Agreement", "Inactive")
REPORT_STATUSES = ("Needs Review", "Final")


def _now() -> datetime:
    return datetime.now()


class LaunchTask(Base):
    __tablename__ = "launch_tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="Not Started")
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    portal_url: Mapped[str] = mapped_column(String(400), default="")
    renewal_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiration_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    warning: Mapped[str] = mapped_column(Text, default="")  # compliance flag shown in red
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class Solicitation(Base):
    __tablename__ = "solicitations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agency: Mapped[str] = mapped_column(String(200))
    solicitation_number: Mapped[str] = mapped_column(String(100), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    level: Mapped[str] = mapped_column(String(30), default="Texas Local")  # Federal | Texas State | Texas Local
    naics: Mapped[str] = mapped_column(String(100), default="")
    nigp: Mapped[str] = mapped_column(String(100), default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimated_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    stage: Mapped[str] = mapped_column(String(20), default="Identified")
    url: Mapped[str] = mapped_column(String(400), default="")
    checklist: Mapped[dict] = mapped_column(JSON, default=dict)  # question -> bool
    notes: Mapped[str] = mapped_column(Text, default="")
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class PrimeContact(Base):
    __tablename__ = "prime_contacts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company: Mapped[str] = mapped_column(String(200))
    company_type: Mapped[str] = mapped_column(String(40), default="General Contractor")
    city: Mapped[str] = mapped_column(String(100), default="")
    target_project: Mapped[str] = mapped_column(String(300), default="")
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    contact_role: Mapped[str] = mapped_column(String(120), default="")  # Pre-con / PM
    email: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(60), default="")
    linkedin: Mapped[str] = mapped_column(String(300), default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    sample_report_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    stage: Mapped[str] = mapped_column(String(30), default="Research")
    follow_up_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class OutreachTemplate(Base):
    __tablename__ = "outreach_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    channel: Mapped[str] = mapped_column(String(20), default="Email")  # Email | LinkedIn
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")


class QCReport(Base):
    __tablename__ = "qc_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_name: Mapped[str] = mapped_column(String(200))
    project_number: Mapped[str] = mapped_column(String(100), default="")
    contract_number: Mapped[str] = mapped_column(String(100), default="")
    location: Mapped[str] = mapped_column(String(200), default="")
    report_date: Mapped[date] = mapped_column(Date)
    inspector: Mapped[str] = mapped_column(String(120), default="")
    raw_notes: Mapped[str] = mapped_column(Text, default="")
    photo_filenames: Mapped[list] = mapped_column(JSON, default=list)
    report: Mapped[dict] = mapped_column(JSON, default=dict)  # DailyQCReport JSON
    source: Mapped[str] = mapped_column(String(30), default="mock")  # mock | anthropic | openai | manual
    status: Mapped[str] = mapped_column(String(20), default="Needs Review")
    reviewer_name: Mapped[str] = mapped_column(String(120), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ReconciliationRun(Base):
    __tablename__ = "reconciliation_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_name: Mapped[str] = mapped_column(String(200), default="")
    pay_app_number: Mapped[str] = mapped_column(String(50), default="")
    threshold_pct: Mapped[float] = mapped_column(Float, default=10.0)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class CompanyProfile(Base):
    """Single-row table holding capability-statement / website content."""
    __tablename__ = "company_profile"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
