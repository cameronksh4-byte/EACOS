"""JSON API (all CRUD, generation, exports)."""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import schemas
from ..config import SAMPLES_DIR, Settings
from ..models import (CompanyProfile, LaunchTask, OutreachTemplate, PrimeContact, QCReport,
                      ReconciliationRun, Solicitation)
from ..seed import default_checklist
from ..services import documents, qa_extraction
from ..services.pipeline import ReviewError, finalize_report, solicitation_view
from ..services.reconciliation import ReconciliationError, reconcile_csv, result_to_csv

router = APIRouter(prefix="/api", tags=["api"])


def get_db(request: Request) -> Iterator[Session]:
    yield from request.app.state.db.session()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def _get(db: Session, model, obj_id: int):
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {obj_id} not found")
    return obj


def _patch(obj, data: dict) -> None:
    for k, v in data.items():
        setattr(obj, k, v)


def _csv_response(text: str, filename: str) -> Response:
    return Response(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _pdf_response(pdf: bytes, filename: str) -> Response:
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})


# ---- Launch tasks ----------------------------------------------------------------
@router.get("/launch-tasks", response_model=list[schemas.LaunchTaskOut])
def list_tasks(category: str | None = None, status: str | None = None, db: Session = Depends(get_db)):
    q = select(LaunchTask).order_by(LaunchTask.sort_order, LaunchTask.id)
    if category:
        q = q.where(LaunchTask.category == category)
    if status:
        q = q.where(LaunchTask.status == status)
    return db.scalars(q).all()


@router.post("/launch-tasks", response_model=schemas.LaunchTaskOut, status_code=201)
def create_task(body: schemas.LaunchTaskIn, db: Session = Depends(get_db)):
    obj = LaunchTask(**body.model_dump())
    db.add(obj)
    db.commit()
    return obj


@router.get("/launch-tasks.csv")
def tasks_csv(db: Session = Depends(get_db)):
    rows = [schemas.LaunchTaskOut.model_validate(t).model_dump() for t in db.scalars(select(LaunchTask).order_by(LaunchTask.sort_order))]
    return _csv_response(documents.rows_to_csv(rows), "launch-tasks.csv")


@router.get("/launch-tasks/{task_id}", response_model=schemas.LaunchTaskOut)
def get_task(task_id: int, db: Session = Depends(get_db)):
    return _get(db, LaunchTask, task_id)


@router.patch("/launch-tasks/{task_id}", response_model=schemas.LaunchTaskOut)
def update_task(task_id: int, body: schemas.LaunchTaskUpdate, db: Session = Depends(get_db)):
    obj = _get(db, LaunchTask, task_id)
    _patch(obj, body.model_dump(exclude_unset=True))
    db.commit()
    return obj


@router.delete("/launch-tasks/{task_id}", status_code=204)
def delete_task(task_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, LaunchTask, task_id))
    db.commit()


# ---- Solicitations -----------------------------------------------------------------
def _sol_out(s, settings) -> dict:
    return {**schemas.SolicitationOut.model_validate(s).model_dump(), **solicitation_view(s, settings)}


@router.get("/solicitations")
def list_solicitations(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    sols = db.scalars(select(Solicitation).order_by(Solicitation.due_date.is_(None), Solicitation.due_date)).all()
    return [_sol_out(s, settings) for s in sols]


@router.post("/solicitations", status_code=201)
def create_solicitation(body: schemas.SolicitationIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    data = body.model_dump()
    data["checklist"] = {**default_checklist(), **(data.get("checklist") or {})}
    obj = Solicitation(**data)
    db.add(obj)
    db.commit()
    return _sol_out(obj, settings)


@router.get("/solicitations.csv")
def solicitations_csv(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rows = [_sol_out(s, settings) for s in db.scalars(select(Solicitation))]
    return _csv_response(documents.rows_to_csv(rows), "solicitations.csv")


@router.get("/solicitations/{sol_id}")
def get_solicitation(sol_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    return _sol_out(_get(db, Solicitation, sol_id), settings)


@router.patch("/solicitations/{sol_id}")
def update_solicitation(sol_id: int, body: schemas.SolicitationUpdate, db: Session = Depends(get_db),
                        settings: Settings = Depends(get_settings)):
    obj = _get(db, Solicitation, sol_id)
    data = body.model_dump(exclude_unset=True)
    if "checklist" in data and data["checklist"] is not None:
        data["checklist"] = {**(obj.checklist or {}), **data["checklist"]}
    _patch(obj, data)
    db.commit()
    return _sol_out(obj, settings)


@router.delete("/solicitations/{sol_id}", status_code=204)
def delete_solicitation(sol_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Solicitation, sol_id))
    db.commit()


# ---- Prime contacts & templates ---------------------------------------------------------
@router.get("/primes", response_model=list[schemas.PrimeOut])
def list_primes(db: Session = Depends(get_db)):
    return db.scalars(select(PrimeContact).order_by(PrimeContact.follow_up_date.is_(None), PrimeContact.follow_up_date, PrimeContact.company)).all()


@router.post("/primes", response_model=schemas.PrimeOut, status_code=201)
def create_prime(body: schemas.PrimeIn, db: Session = Depends(get_db)):
    obj = PrimeContact(**body.model_dump())
    db.add(obj)
    db.commit()
    return obj


@router.get("/primes.csv")
def primes_csv(db: Session = Depends(get_db)):
    rows = [schemas.PrimeOut.model_validate(p).model_dump() for p in db.scalars(select(PrimeContact))]
    return _csv_response(documents.rows_to_csv(rows), "prime-contacts.csv")


@router.get("/primes/{prime_id}", response_model=schemas.PrimeOut)
def get_prime(prime_id: int, db: Session = Depends(get_db)):
    return _get(db, PrimeContact, prime_id)


@router.patch("/primes/{prime_id}", response_model=schemas.PrimeOut)
def update_prime(prime_id: int, body: schemas.PrimeUpdate, db: Session = Depends(get_db)):
    obj = _get(db, PrimeContact, prime_id)
    _patch(obj, body.model_dump(exclude_unset=True))
    db.commit()
    return obj


@router.delete("/primes/{prime_id}", status_code=204)
def delete_prime(prime_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, PrimeContact, prime_id))
    db.commit()


@router.get("/templates", response_model=list[schemas.TemplateOut])
def list_templates(db: Session = Depends(get_db)):
    return db.scalars(select(OutreachTemplate).order_by(OutreachTemplate.id)).all()


@router.post("/templates", response_model=schemas.TemplateOut, status_code=201)
def create_template(body: schemas.TemplateIn, db: Session = Depends(get_db)):
    obj = OutreachTemplate(**body.model_dump())
    db.add(obj)
    db.commit()
    return obj


@router.patch("/templates/{tpl_id}", response_model=schemas.TemplateOut)
def update_template(tpl_id: int, body: schemas.TemplateIn, db: Session = Depends(get_db)):
    obj = _get(db, OutreachTemplate, tpl_id)
    _patch(obj, body.model_dump())
    db.commit()
    return obj


@router.delete("/templates/{tpl_id}", status_code=204)
def delete_template(tpl_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, OutreachTemplate, tpl_id))
    db.commit()


def merge_values(db: Session, prime: PrimeContact) -> dict:
    profile = (db.get(CompanyProfile, 1) or CompanyProfile(data={})).data
    return {
        "contact_name": prime.contact_name, "company": prime.company, "target_project": prime.target_project,
        "my_name": profile.get("poc_name"), "my_company": profile.get("company_name"),
        "my_phone": profile.get("phone"), "my_email": profile.get("email"),
    }


@router.get("/templates/{tpl_id}/render", response_model=schemas.RenderedTemplate)
def render_template(tpl_id: int, prime_id: int, db: Session = Depends(get_db)):
    tpl = _get(db, OutreachTemplate, tpl_id)
    values = merge_values(db, _get(db, PrimeContact, prime_id))
    return {"subject": documents.merge_template(tpl.subject, values), "body": documents.merge_template(tpl.body, values)}


# ---- QC reports ------------------------------------------------------------------------------
def generate_qc(db: Session, settings: Settings, body: schemas.QCGenerateIn) -> QCReport:
    meta = body.model_dump()
    meta["report_date"] = body.report_date.isoformat()
    provider = None if body.provider == "auto" else body.provider
    report, source = qa_extraction.build_report(meta, body.notes, body.photo_filenames, settings, provider=provider)
    rec = QCReport(project_name=body.project_name, project_number=body.project_number, contract_number=body.contract_number,
                   location=body.location, report_date=body.report_date, inspector=body.inspector, raw_notes=body.notes,
                   photo_filenames=body.photo_filenames, report=qa_extraction.report_to_json(report), source=source,
                   status="Needs Review")
    db.add(rec)
    db.commit()
    return rec


@router.post("/qc-reports", response_model=schemas.QCReportOut, status_code=201)
def create_qc_report(body: schemas.QCGenerateIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    return generate_qc(db, settings, body)


@router.get("/qc-reports", response_model=list[schemas.QCReportOut])
def list_qc_reports(db: Session = Depends(get_db)):
    return db.scalars(select(QCReport).order_by(QCReport.created_at.desc())).all()


@router.get("/qc-reports/{rid}", response_model=schemas.QCReportOut)
def get_qc_report(rid: int, db: Session = Depends(get_db)):
    return _get(db, QCReport, rid)


@router.put("/qc-reports/{rid}/report", response_model=schemas.QCReportOut)
def replace_qc_report(rid: int, body: dict, db: Session = Depends(get_db)):
    """Edit the report content. Any edit to a final report is refused; reopen it first."""
    from ..services.qa_schemas import DailyQCReport
    rec = _get(db, QCReport, rid)
    if rec.status == "Final":
        raise HTTPException(409, "Report is final. Reopen it before editing.")
    try:
        validated = DailyQCReport.model_validate(body)
    except Exception as e:  # pydantic.ValidationError
        raise HTTPException(422, str(e)) from e
    data = qa_extraction.report_to_json(validated)
    data["requires_human_review"] = True
    rec.report = data
    db.commit()
    return rec


@router.post("/qc-reports/{rid}/finalize", response_model=schemas.QCReportOut)
def finalize(rid: int, body: schemas.FinalizeIn, db: Session = Depends(get_db)):
    rec = _get(db, QCReport, rid)
    try:
        finalize_report(rec, body.reviewer_name, body.attest, body.acknowledged_flags, body.review_notes)
    except ReviewError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return rec


@router.post("/qc-reports/{rid}/reopen", response_model=schemas.QCReportOut)
def reopen(rid: int, db: Session = Depends(get_db)):
    rec = _get(db, QCReport, rid)
    rec.status = "Needs Review"
    rec.reviewer_name = ""
    rec.reviewed_at = None
    report = dict(rec.report)
    report["requires_human_review"] = True
    rec.report = report
    db.commit()
    return rec


@router.get("/qc-reports/{rid}/pdf")
def qc_pdf(rid: int, db: Session = Depends(get_db)):
    rec = _get(db, QCReport, rid)
    pdf = documents.html_to_pdf(documents.qc_report_html(rec, rec.report))
    tag = "FINAL" if rec.status == "Final" else "DRAFT"
    return _pdf_response(pdf, f"QC-report-{rec.report_date}-{rid}-{tag}.pdf")


@router.delete("/qc-reports/{rid}", status_code=204)
def delete_qc(rid: int, db: Session = Depends(get_db)):
    db.delete(_get(db, QCReport, rid))
    db.commit()


# ---- Reconciliation -------------------------------------------------------------------------
def run_reconciliation(db: Session, sov_text: str, field_text: str, project_name: str, pay_app_number: str,
                       threshold: float) -> ReconciliationRun:
    result = reconcile_csv(sov_text, field_text, threshold_pct=threshold)
    run = ReconciliationRun(project_name=project_name, pay_app_number=pay_app_number, threshold_pct=threshold, result=result)
    db.add(run)
    db.commit()
    return run


@router.post("/reconciliations", status_code=201)
async def create_reconciliation(
    request: Request,
    sov_file: UploadFile | None = File(default=None),
    field_file: UploadFile | None = File(default=None),
    project_name: str = Form("Untitled project"),
    pay_app_number: str = Form(""),
    threshold_pct: float | None = Form(default=None),
    use_sample: bool = Form(False),
    db: Session = Depends(get_db),
):
    settings: Settings = request.app.state.settings
    threshold = threshold_pct if threshold_pct is not None else settings.front_load_threshold_pct
    if use_sample:
        sov = (SAMPLES_DIR / "sample_pay_app_g703.csv").read_text(encoding="utf-8")
        fld = (SAMPLES_DIR / "sample_field_verification_invoices.csv").read_text(encoding="utf-8")
    elif sov_file and field_file:
        sov = (await sov_file.read()).decode("utf-8-sig")
        fld = (await field_file.read()).decode("utf-8-sig")
    else:
        raise HTTPException(422, "Upload both CSV files or choose the sample data.")
    try:
        run = run_reconciliation(db, sov, fld, project_name, pay_app_number, threshold)
    except ReconciliationError as e:
        raise HTTPException(422, str(e)) from e
    return {"id": run.id, **run.result}


@router.get("/reconciliations/{run_id}")
def get_reconciliation(run_id: int, db: Session = Depends(get_db)):
    run = _get(db, ReconciliationRun, run_id)
    return {"id": run.id, "project_name": run.project_name, "pay_app_number": run.pay_app_number, **run.result}


@router.get("/reconciliations/{run_id}/csv")
def reconciliation_csv(run_id: int, db: Session = Depends(get_db)):
    run = _get(db, ReconciliationRun, run_id)
    return _csv_response(result_to_csv(run.result), f"reconciliation-{run_id}.csv")


@router.get("/reconciliations/{run_id}/pdf")
def reconciliation_pdf(run_id: int, db: Session = Depends(get_db)):
    run = _get(db, ReconciliationRun, run_id)
    return _pdf_response(documents.html_to_pdf(documents.recon_html(run, run.result)), f"reconciliation-{run_id}.pdf")


# ---- Company profile / capability statement / site -------------------------------------------
@router.get("/company-profile")
def get_profile(db: Session = Depends(get_db)):
    return _get(db, CompanyProfile, 1).data


@router.put("/company-profile")
def put_profile(body: schemas.CompanyProfileIn, db: Session = Depends(get_db)):
    obj = db.get(CompanyProfile, 1) or CompanyProfile(id=1, data={})
    obj.data = body.model_dump()
    db.add(obj)
    db.commit()
    return obj.data


@router.get("/capability-statement.pdf")
def capability_pdf(db: Session = Depends(get_db)):
    profile = _get(db, CompanyProfile, 1).data
    tasks = db.scalars(select(LaunchTask)).all()
    return _pdf_response(documents.html_to_pdf(documents.capability_html(profile, tasks)), "capability-statement.pdf")


@router.post("/site/build")
def build_site(db: Session = Depends(get_db)):
    profile = _get(db, CompanyProfile, 1).data
    tasks = db.scalars(select(LaunchTask)).all()
    path = documents.build_site(profile, tasks)
    return JSONResponse({"written": [str(path), str(path.parent / "capability-statement.pdf")]})
