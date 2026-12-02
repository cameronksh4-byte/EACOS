"""Server-rendered dashboard (Jinja2 + HTMX + Tailwind)."""
from __future__ import annotations

from collections import OrderedDict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import schemas
from ..config import FRONTEND_DIR, SAMPLES_DIR, Settings
from ..models import (BID_STAGES, OUTREACH_STAGES, PRIME_TYPES, TASK_CATEGORIES, TASK_STATUSES, CompanyProfile,
                      LaunchTask, OutreachTemplate, PrimeContact, QCReport, ReconciliationRun, Solicitation)
from ..seed import default_checklist
from ..services import documents
from ..services.pipeline import ReviewError, finalize_report, solicitation_view
from ..services.reconciliation import ReconciliationError
from .api import generate_qc, get_db, get_settings, merge_values, run_reconciliation

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(FRONTEND_DIR / "templates"))
templates.env.filters["money"] = lambda v: "" if v is None else f"${v:,.2f}"
templates.env.filters["pct"] = lambda v: "" if v is None else f"{v:,.1f}%"


def _d(s: str) -> date | None:
    return date.fromisoformat(s) if s else None


def _f(s: str) -> float | None:
    s = (s or "").replace(",", "").replace("$", "").strip()
    return float(s) if s else None


def page(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, {"today": date.today(), **ctx})


# ---- Dashboard ---------------------------------------------------------------------------
@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    tasks = db.scalars(select(LaunchTask)).all()
    soon = date.today() + timedelta(days=30)
    progress = OrderedDict()
    for cat in TASK_CATEGORIES:
        ts = [t for t in tasks if t.category == cat]
        if ts:
            progress[cat] = (sum(1 for t in ts if t.status == "Active"), len(ts))
    deadlines = []
    for t in tasks:
        if t.target_date and t.target_date <= soon and t.status != "Active":
            deadlines.append((t.target_date, f"Target: {t.title}", "/launch"))
        for label, d in (("Renewal", t.renewal_date), ("Expires", t.expiration_date)):
            if d and d <= soon:
                deadlines.append((d, f"{label}: {t.title}", "/launch"))
    for s in db.scalars(select(Solicitation)):
        if s.due_date and s.due_date <= soon and s.stage not in ("Submitted", "Awarded", "Lost", "No-Go"):
            deadlines.append((s.due_date, f"Bid due: {s.agency} {s.solicitation_number}", "/bids"))
    for p in db.scalars(select(PrimeContact)):
        if p.follow_up_date and p.follow_up_date <= soon:
            deadlines.append((p.follow_up_date, f"Follow up: {p.company}", "/primes"))
    deadlines.sort(key=lambda x: x[0])
    warnings = [t for t in tasks if t.warning and t.status != "Active"]
    qc_pending = db.scalars(select(QCReport).where(QCReport.status != "Final")).all()
    return page(request, "dashboard.html", progress=progress, deadlines=deadlines[:12], warnings=warnings,
                qc_pending=qc_pending, provider=settings.resolved_llm_provider())


# ---- Launch tracker ------------------------------------------------------------------------
@router.get("/launch", response_class=HTMLResponse)
def launch(request: Request, db: Session = Depends(get_db)):
    tasks = db.scalars(select(LaunchTask).order_by(LaunchTask.sort_order, LaunchTask.id)).all()
    grouped = OrderedDict((c, [t for t in tasks if t.category == c]) for c in TASK_CATEGORIES)
    total_cost = sum(t.cost or 0 for t in tasks)
    return page(request, "launch.html", grouped=grouped, statuses=TASK_STATUSES, categories=TASK_CATEGORIES, total_cost=total_cost)


@router.post("/launch/{task_id}/status", response_class=HTMLResponse)
def launch_status(request: Request, task_id: int, status: str = Form(...), db: Session = Depends(get_db)):
    t = db.get(LaunchTask, task_id) or _404()
    if status not in TASK_STATUSES:
        raise HTTPException(422, "Bad status")
    t.status = status
    db.commit()
    return page(request, "partials/task_row.html", t=t, statuses=TASK_STATUSES)


@router.get("/launch/{task_id}/edit", response_class=HTMLResponse)
def launch_edit(request: Request, task_id: int, db: Session = Depends(get_db)):
    return page(request, "task_form.html", t=db.get(LaunchTask, task_id) or _404(), statuses=TASK_STATUSES, categories=TASK_CATEGORIES)


@router.get("/launch/new", response_class=HTMLResponse)
def launch_new(request: Request):
    return page(request, "task_form.html", t=None, statuses=TASK_STATUSES, categories=TASK_CATEGORIES)


@router.post("/launch/save")
def launch_save(task_id: str = Form(""), category: str = Form(...), title: str = Form(...), description: str = Form(""),
                status: str = Form("Not Started"), target_date: str = Form(""), cost: str = Form(""), portal_url: str = Form(""),
                renewal_date: str = Form(""), expiration_date: str = Form(""), notes: str = Form(""),
                db: Session = Depends(get_db)):
    data = schemas.LaunchTaskIn(category=category, title=title, description=description, status=status,
                                target_date=_d(target_date), cost=_f(cost), portal_url=portal_url,
                                renewal_date=_d(renewal_date), expiration_date=_d(expiration_date), notes=notes).model_dump()
    if task_id:
        t = db.get(LaunchTask, int(task_id)) or _404()
        for k in ("warning", "sort_order"):
            data.pop(k)
        for k, v in data.items():
            setattr(t, k, v)
    else:
        db.add(LaunchTask(**data, sort_order=999))
    db.commit()
    return RedirectResponse("/launch", status_code=303)


# ---- Bids ---------------------------------------------------------------------------------
@router.get("/bids", response_class=HTMLResponse)
def bids(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    sols = db.scalars(select(Solicitation).order_by(Solicitation.due_date.is_(None), Solicitation.due_date)).all()
    return page(request, "bids.html", rows=[(s, solicitation_view(s, settings)) for s in sols], stages=BID_STAGES, settings=settings)


@router.post("/bids/new")
def bids_new(agency: str = Form(...), solicitation_number: str = Form(""), title: str = Form(""), level: str = Form("Texas Local"),
             naics: str = Form(""), nigp: str = Form(""), due_date: str = Form(""), estimated_value: str = Form(""),
             url: str = Form(""), notes: str = Form(""), db: Session = Depends(get_db)):
    data = schemas.SolicitationIn(agency=agency, solicitation_number=solicitation_number, title=title, level=level, naics=naics,
                                  nigp=nigp, due_date=_d(due_date), estimated_value=_f(estimated_value), url=url, notes=notes).model_dump()
    data["checklist"] = default_checklist()
    db.add(Solicitation(**data))
    db.commit()
    return RedirectResponse("/bids", status_code=303)


@router.post("/bids/{sol_id}/update", response_class=HTMLResponse)
async def bids_update(request: Request, sol_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    s = db.get(Solicitation, sol_id) or _404()
    form = await request.form()
    if "stage" in form and form["stage"] in BID_STAGES:
        s.stage = form["stage"]
    if "question" in form:
        cl = dict(s.checklist or {})
        q = str(form["question"])
        if q in cl:
            cl[q] = not cl[q]
            s.checklist = cl
    db.commit()
    return page(request, "partials/bid_card.html", s=s, v=solicitation_view(s, settings), stages=BID_STAGES)


@router.post("/bids/{sol_id}/delete")
def bids_delete(sol_id: int, db: Session = Depends(get_db)):
    db.delete(db.get(Solicitation, sol_id) or _404())
    db.commit()
    return RedirectResponse("/bids", status_code=303)


# ---- Primes CRM -----------------------------------------------------------------------------
@router.get("/primes", response_class=HTMLResponse)
def primes(request: Request, db: Session = Depends(get_db)):
    rows = db.scalars(select(PrimeContact).order_by(PrimeContact.follow_up_date.is_(None), PrimeContact.follow_up_date, PrimeContact.company)).all()
    tpls = db.scalars(select(OutreachTemplate).order_by(OutreachTemplate.id)).all()
    return page(request, "primes.html", rows=rows, tpls=tpls, stages=OUTREACH_STAGES, types=PRIME_TYPES)


@router.post("/primes/save")
def primes_save(prime_id: str = Form(""), company: str = Form(...), company_type: str = Form("General Contractor"), city: str = Form(""),
                target_project: str = Form(""), contact_name: str = Form(""), contact_role: str = Form(""), email: str = Form(""),
                phone: str = Form(""), linkedin: str = Form(""), stage: str = Form("Research"), follow_up_date: str = Form(""),
                sample_report_sent: str = Form(""), notes: str = Form(""), db: Session = Depends(get_db)):
    data = schemas.PrimeIn(company=company, company_type=company_type, city=city, target_project=target_project,
                           contact_name=contact_name, contact_role=contact_role, email=email, phone=phone, linkedin=linkedin,
                           stage=stage, follow_up_date=_d(follow_up_date), sample_report_sent=bool(sample_report_sent),
                           notes=notes).model_dump()
    if prime_id:
        p = db.get(PrimeContact, int(prime_id)) or _404()
        for k, v in data.items():
            setattr(p, k, v)
    else:
        db.add(PrimeContact(**data))
    db.commit()
    return RedirectResponse("/primes", status_code=303)


@router.get("/primes/{prime_id}/edit", response_class=HTMLResponse)
def primes_edit(request: Request, prime_id: int, db: Session = Depends(get_db)):
    return page(request, "prime_form.html", p=db.get(PrimeContact, prime_id) or _404(), stages=OUTREACH_STAGES, types=PRIME_TYPES)


@router.get("/primes/compose", response_class=HTMLResponse)
def primes_compose(request: Request, prime_id: int, template_id: int, db: Session = Depends(get_db)):
    p = db.get(PrimeContact, prime_id) or _404()
    tpl = db.get(OutreachTemplate, template_id) or _404()
    values = merge_values(db, p)
    return page(request, "partials/compose.html", subject=documents.merge_template(tpl.subject, values),
                body=documents.merge_template(tpl.body, values), tpl=tpl, p=p)


@router.post("/templates/save")
def templates_save(tpl_id: str = Form(""), name: str = Form(...), channel: str = Form("Email"), subject: str = Form(""),
                   body: str = Form(""), db: Session = Depends(get_db)):
    if tpl_id:
        t = db.get(OutreachTemplate, int(tpl_id)) or _404()
        t.name, t.channel, t.subject, t.body = name, channel, subject, body
    else:
        db.add(OutreachTemplate(name=name, channel=channel, subject=subject, body=body))
    db.commit()
    return RedirectResponse("/primes#templates", status_code=303)


# ---- QA reports ---------------------------------------------------------------------------------
@router.get("/qa", response_class=HTMLResponse)
def qa(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    reports = db.scalars(select(QCReport).order_by(QCReport.created_at.desc())).all()
    sample = (SAMPLES_DIR / "sample_field_notes.txt").read_text(encoding="utf-8") if (SAMPLES_DIR / "sample_field_notes.txt").exists() else ""
    return page(request, "qa.html", reports=reports, sample=sample, provider=settings.resolved_llm_provider())


@router.post("/qa/new")
def qa_new(project_name: str = Form(...), project_number: str = Form(""), contract_number: str = Form(""), location: str = Form(""),
           report_date: str = Form(...), inspector: str = Form(""), notes: str = Form(...), photos: str = Form(""),
           provider: str = Form("auto"), db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    body = schemas.QCGenerateIn(project_name=project_name, project_number=project_number, contract_number=contract_number,
                                location=location, report_date=date.fromisoformat(report_date), inspector=inspector, notes=notes,
                                photo_filenames=[p for p in photos.replace(",", "\n").splitlines()], provider=provider)
    rec = generate_qc(db, settings, body)
    return RedirectResponse(f"/qa/{rec.id}", status_code=303)


@router.get("/qa/{rid}", response_class=HTMLResponse)
def qa_view(request: Request, rid: int, error: str = "", db: Session = Depends(get_db)):
    rec = db.get(QCReport, rid) or _404()
    return page(request, "qa_report.html", rec=rec, r=rec.report, error=error)


@router.post("/qa/{rid}/deficiency/{did}")
def qa_edit_deficiency(rid: int, did: str, severity: str = Form(...), owner: str = Form(...), target_closeout_date: str = Form(...),
                       corrective_action: str = Form(...), citations: str = Form(""), description: str = Form(...),
                       location: str = Form(""), db: Session = Depends(get_db)):
    rec = db.get(QCReport, rid) or _404()
    if rec.status == "Final":
        return RedirectResponse(f"/qa/{rid}?error=Report is final. Reopen it to edit.", status_code=303)
    report = dict(rec.report)
    defs = []
    for d in report.get("deficiencies", []):
        if d["id"] == did:
            cites = []
            for line in citations.splitlines():
                parts = line.strip().split(" ", 1)
                if len(parts) == 2 and parts[0] in ("NEC", "IBC", "OSHA", "Other"):
                    cites.append({"code": parts[0], "section": parts[1].strip(), "note": "Reviewer-entered."})
                elif line.strip().startswith("Project Spec "):
                    cites.append({"code": "Project Spec", "section": line.strip()[13:], "note": "Reviewer-entered."})
            d = {**d, "severity": severity, "owner": owner, "target_closeout_date": target_closeout_date,
                 "corrective_action": corrective_action, "description": description, "location": location, "citations": cites}
        defs.append(d)
    report["deficiencies"] = defs
    rec.report = report
    db.commit()
    return RedirectResponse(f"/qa/{rid}#{did}", status_code=303)


@router.post("/qa/{rid}/finalize")
async def qa_finalize(request: Request, rid: int, db: Session = Depends(get_db)):
    rec = db.get(QCReport, rid) or _404()
    form = await request.form()
    acknowledged = [int(k.split("_", 1)[1]) for k in form.keys() if k.startswith("flag_")]
    try:
        finalize_report(rec, str(form.get("reviewer_name", "")), bool(form.get("attest")), acknowledged,
                        str(form.get("review_notes", "")))
    except ReviewError as e:
        db.rollback()
        return RedirectResponse(f"/qa/{rid}?error={e}", status_code=303)
    db.commit()
    return RedirectResponse(f"/qa/{rid}", status_code=303)


@router.post("/qa/{rid}/reopen")
def qa_reopen(rid: int, db: Session = Depends(get_db)):
    rec = db.get(QCReport, rid) or _404()
    rec.status, rec.reviewer_name, rec.reviewed_at = "Needs Review", "", None
    rec.report = {**rec.report, "requires_human_review": True}
    db.commit()
    return RedirectResponse(f"/qa/{rid}", status_code=303)


# ---- Reconciliation ---------------------------------------------------------------------------------
@router.get("/recon", response_class=HTMLResponse)
def recon(request: Request, error: str = "", db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    runs = db.scalars(select(ReconciliationRun).order_by(ReconciliationRun.created_at.desc())).all()
    return page(request, "recon.html", runs=runs, error=error, threshold=settings.front_load_threshold_pct)


@router.post("/recon/new")
async def recon_new(project_name: str = Form("Untitled project"), pay_app_number: str = Form(""), threshold_pct: str = Form("10"),
                    use_sample: str = Form(""), sov_file: UploadFile | None = File(default=None),
                    field_file: UploadFile | None = File(default=None), db: Session = Depends(get_db)):
    try:
        if use_sample:
            sov = (SAMPLES_DIR / "sample_pay_app_g703.csv").read_text(encoding="utf-8")
            fld = (SAMPLES_DIR / "sample_field_verification_invoices.csv").read_text(encoding="utf-8")
        else:
            if not (sov_file and sov_file.filename and field_file and field_file.filename):
                raise ReconciliationError("Upload both CSV files, or tick 'Use sample data'.")
            sov = (await sov_file.read()).decode("utf-8-sig")
            fld = (await field_file.read()).decode("utf-8-sig")
        run = run_reconciliation(db, sov, fld, project_name, pay_app_number, float(threshold_pct or 10))
    except (ReconciliationError, ValueError) as e:
        return RedirectResponse(f"/recon?error={e}", status_code=303)
    return RedirectResponse(f"/recon/{run.id}", status_code=303)


@router.get("/recon/{run_id}", response_class=HTMLResponse)
def recon_view(request: Request, run_id: int, db: Session = Depends(get_db)):
    run = db.get(ReconciliationRun, run_id) or _404()
    return page(request, "recon_result.html", run=run, res=run.result)


# ---- Capability statement & site ---------------------------------------------------------------------
LIST_FIELDS = ("naics", "nigp", "core_competencies", "differentiators", "past_performance")


@router.get("/capability", response_class=HTMLResponse)
def capability(request: Request, saved: str = "", db: Session = Depends(get_db)):
    prof = db.get(CompanyProfile, 1) or _404()
    tasks = db.scalars(select(LaunchTask)).all()
    held, pending = documents.credential_lists(tasks)
    return page(request, "capability.html", p=prof.data, list_fields=LIST_FIELDS, held=held, pending=pending, saved=saved,
                preview=documents.capability_html(prof.data, tasks, for_pdf=False))


@router.post("/capability/save")
async def capability_save(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    data = {k: str(v) for k, v in form.items()}
    for k in LIST_FIELDS:
        data[k] = [line.strip() for line in data.get(k, "").splitlines() if line.strip()]
    validated = schemas.CompanyProfileIn(**data).model_dump()
    prof = db.get(CompanyProfile, 1) or CompanyProfile(id=1, data={})
    prof.data = validated
    db.add(prof)
    db.commit()
    return RedirectResponse("/capability?saved=Profile saved", status_code=303)


@router.post("/capability/site")
def capability_site(db: Session = Depends(get_db)):
    prof = db.get(CompanyProfile, 1) or _404()
    path = documents.build_site(prof.data, db.scalars(select(LaunchTask)).all())
    return RedirectResponse(f"/capability?saved=Static site written to {path.parent}", status_code=303)


def _404():
    raise HTTPException(404, "Not found")
