"""FastAPI app: HTML/HTMX dashboard plus a JSON API.

HTML pages
    /                         dashboard: latest briefing, pipeline, quota, scan buttons
    /opportunities            filterable list (HTMX partial refresh)
    /opportunities/{id}       detail: line items, NMR flags, distributors, price history,
                              RFQ email, pricing calculator, saved quotes, status, notes
    /opportunities/{id}/estimate  fixed-rule estimate: lines, supplier cost, PASS/REJECT,
                              quote sheet (CSV) in CLIN order
    /opportunities/{id}/service-estimate  service / construction estimate: labor hours,
                              wage determination, subs, materials, bonds, option years
    /calculator               stand-alone pricing & margin calculator
    /briefings, /briefings/{date}

JSON API (all under /api, documented at /docs)
"""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, ValidationError

from app import repository as repo
from app.config import Settings, get_settings
from app.db import get_conn
from app.schemas import (
    STATUS_VALUES,
    BidStatus,
    PRODUCT_TYPE_LABELS,
    Category,
    Estimate,
    EstimateInputs,
    EstimateLineIn,
    NotesUpdate,
    OpportunityDetail,
    OpportunityOut,
    PricingInput,
    PricingResult,
    ProductType,
    Verdict,
    Quote,
    QuoteCreate,
    QuotaStatus,
    SERVICE_CATEGORY_LABELS,
    ServiceCategory,
    ServiceEstimate,
    ServiceInputs,
    ServiceLineIn,
    StatusUpdate,
    WORK_TYPE_LABELS,
    WageRule,
    WorkType,
)
from app.services import daily_brief, estimator, pricing, scanner, service_estimator
from app.services.daily_brief import days_left, money, rfq_email

log = logging.getLogger("bidportal.web")
WEB_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Background scan state (one scan at a time)
# ---------------------------------------------------------------------------


class ScanState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.mode = ""
        self.started_at: Optional[str] = None
        self.last: Optional[dict[str, Any]] = None
        self.error: Optional[str] = None

    def snapshot(self) -> dict[str, Any]:
        return {"running": self.running, "mode": self.mode, "started_at": self.started_at,
                "last": self.last, "error": self.error}


class ScanRequest(BaseModel):
    mode: str = Field("live", pattern="^(live|mock|offline)$")
    days: Optional[int] = Field(None, ge=1, le=364)
    brief: bool = True



class EstimateUpdate(BaseModel):
    """PUT body for /api/opportunities/{id}/estimate: estimate inputs and line edits keyed by line id."""
    inputs: Optional[EstimateInputs] = None
    lines: dict[int, EstimateLineIn] = Field(default_factory=dict)


class ServiceEstimateUpdate(BaseModel):
    """PUT body for /api/opportunities/{id}/service-estimate: inputs and line edits keyed by line id."""
    inputs: Optional[ServiceInputs] = None
    lines: dict[int, ServiceLineIn] = Field(default_factory=dict)

def create_app(settings: Optional[Settings] = None, db_path: Optional[Path] = None,
               start_scheduler: bool = False) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with get_conn(db_path):
            pass  # applies migrations before the first request
        if start_scheduler and settings.scheduler_enabled:
            from app.services.scheduler import start_background
            app.state.scheduler = start_background(settings)
        try:
            yield
        finally:
            if app.state.scheduler is not None:
                app.state.scheduler.shutdown(wait=False)

    app = FastAPI(title="Bid Portal – Federal Research & Bid Management", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db_path = db_path
    app.state.scan = ScanState()
    app.state.scheduler = None
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))
    templates.env.filters["money"] = money
    templates.env.globals.update(STATUS_VALUES=STATUS_VALUES, CATEGORIES=[c.value for c in Category],
                                 PRODUCT_TYPES=[(t.value, PRODUCT_TYPE_LABELS[t]) for t in ProductType],
                                 PRODUCT_TYPE_LABEL={t.value: PRODUCT_TYPE_LABELS[t] for t in ProductType},
                                 WORK_TYPES=[(t.value, WORK_TYPE_LABELS[t]) for t in WorkType],
                                 WAGE_RULES=[w.value for w in WageRule],
                                 SERVICE_CATEGORIES=[(c.value, SERVICE_CATEGORY_LABELS[c]) for c in ServiceCategory],
                                 SERVICE_CATEGORY_LABEL={c.value: SERVICE_CATEGORY_LABELS[c] for c in ServiceCategory},
                                 LOS_LIMITS={t.value: v for t, v in service_estimator.LOS_LIMITS.items()},
                                 settings=settings,
                                 due=lambda d: days_left(d, date.today()).replace("**", ""))

    def conn():
        return get_conn(db_path)

    def render(request: Request, name: str, **ctx: Any) -> HTMLResponse:
        return templates.TemplateResponse(request, name, ctx)

    def quota() -> QuotaStatus:
        with conn() as c:
            used = repo.get_usage(c, "sam")
            usa = repo.get_usage(c, "usaspending")
        return QuotaStatus(
            date=datetime.now(timezone.utc).strftime("%Y-%m-%d"), sam_calls_used=used,
            sam_daily_limit=settings.sam_daily_call_limit,
            sam_remaining=max(0, settings.sam_daily_call_limit - used),
            usaspending_calls=usa, has_sam_key=settings.has_sam_key,
        )

    def load_detail(opp_id: int) -> OpportunityDetail:
        with conn() as c:
            detail = repo.get_opportunity(c, opp_id)
        if detail is None:
            raise HTTPException(404, "Opportunity not found")
        return detail

    def calc_for(opp_id: Optional[int], data: PricingInput) -> PricingResult:
        benchmark_unit = None
        if opp_id is not None:
            with conn() as c:
                benchmark_unit = repo.summarize_benchmarks(repo.get_benchmarks(c, opp_id)).median_unit_price
        return pricing.calculate(data, settings, benchmark_unit)

    def start_scan(req: ScanRequest) -> bool:
        state: ScanState = app.state.scan
        with state.lock:
            if state.running:
                return False
            if req.mode == "live" and not settings.has_sam_key:
                state.error = "SAM_API_KEY is not set. Add it to .env or use mock mode."
                return False
            state.running, state.mode, state.error = True, req.mode, None
            state.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        def work() -> None:
            try:
                result = scanner.run_scan(mode=req.mode, days=req.days, settings=settings, db_path=db_path)
                if req.brief:
                    daily_brief.generate_brief(settings=settings, db_path=db_path)
                state.last = result.model_dump(mode="json")
            except Exception as exc:  # surfaced on the dashboard; never crash the server
                log.exception("scan failed")
                state.error = str(exc)
            finally:
                state.running = False

        threading.Thread(target=work, name="bidportal-scan", daemon=True).start()
        return True

    # ------------------------------------------------------------------
    # HTML pages
    # ------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        with conn() as c:
            counts = repo.pipeline_counts(c)
            last = repo.latest_scan_run(c)
            briefs = repo.list_briefings(c, limit=1)
            urgent = repo.list_opportunities(c, limit=8)
        brief_html, brief_date = None, None
        if briefs:
            brief_date = briefs[0]["brief_date"]
            brief_html = daily_brief.load_brief_fragment(brief_date, settings, db_path)
        next_run = None
        if app.state.scheduler is not None:
            from app.services.scheduler import next_run as _next
            next_run = _next(app.state.scheduler)
        return render(request, "dashboard.html", counts=counts, last=last, quota=quota(), brief_html=brief_html,
                      brief_date=brief_date, top=urgent, scan=app.state.scan.snapshot(), next_run=next_run)

    @app.get("/opportunities", response_class=HTMLResponse)
    def opportunities_page(request: Request, status: str = "", category: str = "", q: str = "",
                           include_closed: bool = False):
        with conn() as c:
            rows = repo.list_opportunities(c, status or None, category or None, q or None, include_closed)
        ctx = dict(rows=rows, status=status, category=category, q=q, include_closed=include_closed)
        if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "opp-table":
            return render(request, "partials/opp_table.html", **ctx)
        return render(request, "opportunities.html", **ctx)

    @app.get("/opportunities/{opp_id}", response_class=HTMLResponse)
    def opportunity_page(request: Request, opp_id: int):
        detail = load_detail(opp_id)
        with conn() as c:
            row = repo.get_row(c, opp_id)
            history = repo.status_history(c, opp_id)
        distributor = detail.analysis.distributors[0].name if detail.analysis and detail.analysis.distributors else "Distributor"
        email = rfq_email(row, detail.analysis, distributor, settings)
        first_qty = None
        if detail.analysis and detail.analysis.line_items:
            first_qty = next((i.quantity for i in detail.analysis.line_items if i.quantity), None)
        with conn() as c:
            estimates = repo.estimate_summaries(c, [opp_id]).get(opp_id, {})
        return render(request, "detail.html", o=detail, history=history, email=email,
                      default_qty=first_qty or 1, estimates=estimates,
                      service_first=service_estimator.recommends_service(detail))

    @app.post("/opportunities/{opp_id}/status", response_class=HTMLResponse)
    def update_status_form(request: Request, opp_id: int, status: str = Form(...), note: str = Form("")):
        try:
            update = StatusUpdate(status=status, note=note)
        except ValidationError:
            raise HTTPException(422, f"Status must be one of {STATUS_VALUES}")
        error = None
        with conn() as c:
            try:
                if not repo.set_status(c, opp_id, update.status, update.note, settings=settings):
                    raise HTTPException(404, "Opportunity not found")
            except repo.BidRejected as exc:
                error = str(exc)
            history = repo.status_history(c, opp_id)
            current = repo.get_row(c, opp_id)["status"]
        return render(request, "partials/status.html", status=current, history=history, opp_id=opp_id,
                      error=error)

    @app.post("/opportunities/{opp_id}/notes", response_class=HTMLResponse)
    def update_notes_form(opp_id: int, notes: str = Form("")):
        data = NotesUpdate(notes=notes)
        with conn() as c:
            if not repo.set_notes(c, opp_id, data.notes):
                raise HTTPException(404, "Opportunity not found")
        return HTMLResponse('<span class="ok">Saved ' + datetime.now().strftime("%H:%M:%S") + "</span>")

    def _pricing_from_form(form: dict[str, Any]) -> PricingInput:
        def num(key: str, default: float = 0.0) -> float:
            raw = str(form.get(key, "")).replace(",", "").replace("$", "").strip()
            return float(raw) if raw else default
        return PricingInput(
            unit_cost=num("unit_cost"), quantity=num("quantity", 1), shipping_total=num("shipping_total"),
            other_costs=num("other_costs"), markup_pct=num("markup_pct", settings.default_markup_pct),
            card_fee_pct=num("card_fee_pct", settings.default_card_fee_pct),
        )

    @app.post("/pricing/calc", response_class=HTMLResponse)
    async def calc_form(request: Request):
        form = dict(await request.form())
        opp_id = int(form["opportunity_id"]) if str(form.get("opportunity_id", "")).isdigit() else None
        try:
            data = _pricing_from_form(form)
        except (ValueError, ValidationError) as exc:
            return render(request, "partials/pricing_result.html", result=None, error=_err(exc))
        return render(request, "partials/pricing_result.html", result=calc_for(opp_id, data), error=None)

    @app.post("/opportunities/{opp_id}/quotes", response_class=HTMLResponse)
    async def add_quote_form(request: Request, opp_id: int):
        form = dict(await request.form())
        load_detail(opp_id)
        try:
            base = _pricing_from_form(form)
            quote = QuoteCreate(**base.model_dump(), distributor=str(form.get("distributor", "")).strip(),
                                part_number=str(form.get("part_number", "")).strip(),
                                item_description=str(form.get("item_description", "")).strip(),
                                notes=str(form.get("notes", "")).strip())
        except (ValueError, ValidationError) as exc:
            with conn() as c:
                quotes = repo.list_quotes(c, opp_id)
            return render(request, "partials/quotes.html", quotes=quotes, opp_id=opp_id, error=_err(exc))
        result = calc_for(opp_id, quote)
        with conn() as c:
            repo.add_quote(c, opp_id, quote, result)
            quotes = repo.list_quotes(c, opp_id)
        return render(request, "partials/quotes.html", quotes=quotes, opp_id=opp_id, error=None)

    @app.post("/opportunities/{opp_id}/quotes/{quote_id}/delete", response_class=HTMLResponse)
    def delete_quote_form(request: Request, opp_id: int, quote_id: int):
        with conn() as c:
            repo.delete_quote(c, opp_id, quote_id)
            quotes = repo.list_quotes(c, opp_id)
        return render(request, "partials/quotes.html", quotes=quotes, opp_id=opp_id, error=None)

    # ------------------------------------------------------------------
    # Fixed-rule estimate
    # ------------------------------------------------------------------
    def ensure_estimate(opp_id: int) -> Estimate:
        detail = load_detail(opp_id)
        with conn() as c:
            est = repo.get_estimate(c, opp_id, settings)
            if est is None:
                est = repo.create_estimate(c, opp_id, estimator.seed_lines(detail), settings=settings)
        return est

    def _opt_num(raw: Any) -> Optional[float]:
        text = str(raw if raw is not None else "").replace(",", "").replace("$", "").strip()
        return float(text) if text else None

    def _estimate_edits_from_form(est: Estimate, form: dict[str, Any]) -> tuple[EstimateInputs, dict[int, EstimateLineIn]]:
        inputs = EstimateInputs(freight_quoted=_opt_num(form.get("freight_quoted")),
                                other_costs=_opt_num(form.get("other_costs")) or 0.0,
                                notes=str(form.get("notes", est.inputs.notes)))
        updates: dict[int, EstimateLineIn] = {}
        for line in est.lines:
            key = f"l{line.id}_"
            if not any(k.startswith(key) for k in form):
                continue
            current = line.model_dump()
            data = {}
            for field in EstimateLineIn.model_fields:
                if key + field not in form:
                    data[field] = current[field]
                elif field in ("quantity", "supplier_unit_cost", "freight", "market_unit_price"):
                    data[field] = _opt_num(form[key + field])
                else:
                    data[field] = str(form[key + field])
            updates[line.id] = EstimateLineIn(**data)
        return inputs, updates

    @app.get("/opportunities/{opp_id}/estimate", response_class=HTMLResponse)
    def estimate_page(request: Request, opp_id: int):
        est = ensure_estimate(opp_id)
        detail = load_detail(opp_id)
        return render(request, "estimate.html", o=detail, est=est, r=est.result, error=None,
                      conflicts=estimator.markup_floor_conflicts(settings))

    @app.post("/opportunities/{opp_id}/estimate", response_class=HTMLResponse)
    async def estimate_save(request: Request, opp_id: int):
        form = dict(await request.form())
        est = ensure_estimate(opp_id)
        try:
            inputs, updates = _estimate_edits_from_form(est, form)
        except (ValueError, ValidationError) as exc:
            return render(request, "partials/estimate_result.html", est=est, r=est.result, o=load_detail(opp_id),
                          error=_err(exc))
        with conn() as c:
            est = repo.save_estimate(c, opp_id, inputs, updates, settings=settings)
        return render(request, "partials/estimate_result.html", est=est, r=est.result, o=load_detail(opp_id),
                      error=None)

    @app.post("/opportunities/{opp_id}/estimate/lines")
    def estimate_add_line(opp_id: int):
        ensure_estimate(opp_id)
        with conn() as c:
            repo.add_estimate_line(c, opp_id, EstimateLineIn(), settings=settings)
        return RedirectResponse(f"/opportunities/{opp_id}/estimate", status_code=303)

    @app.post("/opportunities/{opp_id}/estimate/lines/{line_id}/delete")
    def estimate_delete_line(opp_id: int, line_id: int):
        ensure_estimate(opp_id)
        with conn() as c:
            repo.delete_estimate_line(c, opp_id, line_id, settings=settings)
        return RedirectResponse(f"/opportunities/{opp_id}/estimate", status_code=303)

    @app.post("/opportunities/{opp_id}/estimate/reset")
    def estimate_reset(opp_id: int):
        load_detail(opp_id)
        with conn() as c:
            repo.delete_estimate(c, opp_id)
        return RedirectResponse(f"/opportunities/{opp_id}/estimate", status_code=303)

    @app.get("/opportunities/{opp_id}/estimate/quote-sheet.csv")
    def estimate_csv(opp_id: int):
        est = ensure_estimate(opp_id)
        if est.result.verdict not in (Verdict.PASS, Verdict.REVIEW):
            raise HTTPException(409, f"The estimate is {est.result.verdict.value}; fix it before exporting a quote sheet.")
        detail = load_detail(opp_id)
        body = estimator.quote_sheet_csv(est.result)
        name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (detail.solicitation_number or str(opp_id)))
        return Response(body, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="quote_{name}.csv"'})

    @app.get("/api/opportunities/{opp_id}/estimate", response_model=Estimate)
    def api_estimate(opp_id: int):
        return ensure_estimate(opp_id)

    @app.put("/api/opportunities/{opp_id}/estimate", response_model=Estimate)
    def api_estimate_update(opp_id: int, update: EstimateUpdate):
        est = ensure_estimate(opp_id)
        unknown = set(update.lines) - {line.id for line in est.lines}
        if unknown:
            raise HTTPException(422, f"Unknown line ids: {sorted(unknown)}")
        with conn() as c:
            return repo.save_estimate(c, opp_id, update.inputs, update.lines, settings=settings)

    # ------------------------------------------------------------------
    # Service / construction estimate
    # ------------------------------------------------------------------
    def ensure_service_estimate(opp_id: int) -> ServiceEstimate:
        detail = load_detail(opp_id)
        with conn() as c:
            est = repo.get_service_estimate(c, opp_id, settings)
            if est is None:
                est = repo.create_service_estimate(c, opp_id, service_estimator.seed_lines(detail),
                                                   service_estimator.default_inputs(detail), settings=settings)
        return est

    _SVC_NUMBERS = ("hours", "wage_rate", "fringe_rate", "amount")

    def _service_edits_from_form(est: ServiceEstimate, form: dict[str, Any]) -> tuple[ServiceInputs, dict[int, ServiceLineIn]]:
        options = str(form.get("option_years", est.inputs.option_years)).strip()
        inputs = ServiceInputs(
            work_type=str(form.get("work_type", est.inputs.work_type.value)),
            wage_rule=str(form.get("wage_rule", est.inputs.wage_rule.value)),
            set_aside=bool(form.get("set_aside")),
            option_years=int(options) if options else 0,
            escalation_pct=_opt_num(form.get("escalation_pct")),
            price_to_beat=_opt_num(form.get("price_to_beat")) or None,
            notes=str(form.get("notes", est.inputs.notes)),
        )
        updates: dict[int, ServiceLineIn] = {}
        for line in est.lines:
            key = f"l{line.id}_"
            if not any(k.startswith(key) for k in form):
                continue
            current = line.model_dump()
            data: dict[str, Any] = {}
            for field in ServiceLineIn.model_fields:
                if field == "similarly_situated":
                    data[field] = bool(form.get(key + field))
                elif key + field not in form:
                    data[field] = current[field]
                elif field in _SVC_NUMBERS:
                    data[field] = _opt_num(form[key + field])
                else:
                    data[field] = str(form[key + field])
            updates[line.id] = ServiceLineIn(**data)
        return inputs, updates

    def render_service(request: Request, name: str, est: ServiceEstimate, error: Optional[str] = None):
        return render(request, name, o=load_detail(est.opportunity_id), est=est, r=est.result, error=error)

    @app.get("/opportunities/{opp_id}/service-estimate", response_class=HTMLResponse)
    def service_estimate_page(request: Request, opp_id: int):
        return render_service(request, "service_estimate.html", ensure_service_estimate(opp_id))

    @app.post("/opportunities/{opp_id}/service-estimate", response_class=HTMLResponse)
    async def service_estimate_save(request: Request, opp_id: int):
        form = dict(await request.form())
        est = ensure_service_estimate(opp_id)
        try:
            inputs, updates = _service_edits_from_form(est, form)
        except (ValueError, ValidationError) as exc:
            return render_service(request, "partials/service_estimate_result.html", est, _err(exc))
        with conn() as c:
            est = repo.save_service_estimate(c, opp_id, inputs, updates, settings=settings)
        return render_service(request, "partials/service_estimate_result.html", est)

    @app.post("/opportunities/{opp_id}/service-estimate/lines")
    def service_add_line(opp_id: int, category: str = Form("labor")):
        ensure_service_estimate(opp_id)
        try:
            cat = ServiceCategory(category)
        except ValueError:
            raise HTTPException(422, f"Unknown category {category!r}")
        with conn() as c:
            repo.add_service_line(c, opp_id, ServiceLineIn(category=cat), settings=settings)
        return RedirectResponse(f"/opportunities/{opp_id}/service-estimate", status_code=303)

    @app.post("/opportunities/{opp_id}/service-estimate/lines/{line_id}/delete")
    def service_delete_line(opp_id: int, line_id: int):
        ensure_service_estimate(opp_id)
        with conn() as c:
            repo.delete_service_line(c, opp_id, line_id, settings=settings)
        return RedirectResponse(f"/opportunities/{opp_id}/service-estimate", status_code=303)

    @app.post("/opportunities/{opp_id}/service-estimate/reset")
    def service_reset(opp_id: int, then: str = Form("")):
        load_detail(opp_id)
        with conn() as c:
            repo.delete_service_estimate(c, opp_id)
        target = f"/opportunities/{opp_id}" if then == "detail" else f"/opportunities/{opp_id}/service-estimate"
        return RedirectResponse(target, status_code=303)

    @app.get("/opportunities/{opp_id}/service-estimate/quote-sheet.csv")
    def service_estimate_csv(opp_id: int):
        est = ensure_service_estimate(opp_id)
        if est.result.verdict not in (Verdict.PASS, Verdict.REVIEW):
            raise HTTPException(409, f"The estimate is {est.result.verdict.value}; fix it before exporting a quote sheet.")
        detail = load_detail(opp_id)
        name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (detail.solicitation_number or str(opp_id)))
        return Response(service_estimator.quote_sheet_csv(est.result), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="service_quote_{name}.csv"'})

    @app.get("/api/opportunities/{opp_id}/service-estimate", response_model=ServiceEstimate)
    def api_service_estimate(opp_id: int):
        return ensure_service_estimate(opp_id)

    @app.put("/api/opportunities/{opp_id}/service-estimate", response_model=ServiceEstimate)
    def api_service_estimate_update(opp_id: int, update: ServiceEstimateUpdate):
        est = ensure_service_estimate(opp_id)
        unknown = set(update.lines) - {line.id for line in est.lines}
        if unknown:
            raise HTTPException(422, f"Unknown line ids: {sorted(unknown)}")
        with conn() as c:
            return repo.save_service_estimate(c, opp_id, update.inputs, update.lines, settings=settings)

    @app.get("/calculator", response_class=HTMLResponse)
    def calculator_page(request: Request):
        return render(request, "calculator.html")

    @app.post("/actions/scan", response_class=HTMLResponse)
    def scan_form(request: Request, mode: str = Form("live"), days: str = Form("")):
        try:
            req = ScanRequest(mode=mode, days=int(days) if days.strip() else None)
        except (ValueError, ValidationError) as exc:
            app.state.scan.error = _err(exc)
        else:
            start_scan(req)
        return render(request, "partials/scan_status.html", scan=app.state.scan.snapshot())

    @app.get("/actions/scan-status", response_class=HTMLResponse)
    def scan_status_partial(request: Request):
        return render(request, "partials/scan_status.html", scan=app.state.scan.snapshot())

    @app.post("/actions/brief")
    def brief_form():
        daily_brief.generate_brief(settings=settings, db_path=db_path)
        return RedirectResponse("/", status_code=303)

    @app.get("/briefings", response_class=HTMLResponse)
    def briefings_page(request: Request):
        with conn() as c:
            briefs = repo.list_briefings(c)
        return render(request, "briefings.html", briefs=briefs)

    @app.get("/briefings/{brief_date}", response_class=HTMLResponse)
    def briefing_page(request: Request, brief_date: str):
        _check_date(brief_date)
        fragment = daily_brief.load_brief_fragment(brief_date, settings, db_path)
        if fragment is None:
            raise HTTPException(404, "No briefing for that date")
        return render(request, "briefing.html", brief_date=brief_date, brief_html=fragment)

    @app.get("/briefings/{brief_date}/download")
    def briefing_download(brief_date: str, fmt: str = "md"):
        _check_date(brief_date)
        with conn() as c:
            record = repo.get_briefing(c, brief_date)
        if not record:
            raise HTTPException(404, "No briefing for that date")
        path = Path(record["html_path"] if fmt == "html" else record["markdown_path"])
        if not path.exists():
            raise HTTPException(404, "Briefing file is missing")
        return FileResponse(path, filename=path.name)

    # ------------------------------------------------------------------
    # JSON API
    # ------------------------------------------------------------------
    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        with conn() as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
        return {"ok": True, "schema_version": version, "has_sam_key": settings.has_sam_key}

    @app.get("/api/quota", response_model=QuotaStatus)
    def api_quota():
        return quota()

    @app.get("/api/opportunities", response_model=list[OpportunityOut])
    def api_list(status: Optional[BidStatus] = None, category: Optional[Category] = None, q: str = "",
                 include_closed: bool = False, limit: int = 300):
        with conn() as c:
            return repo.list_opportunities(c, status.value if status else None,
                                           category.value if category else None, q or None,
                                           include_closed, max(1, min(limit, 1000)))

    @app.get("/api/opportunities/{opp_id}", response_model=OpportunityDetail)
    def api_detail(opp_id: int):
        return load_detail(opp_id)

    @app.patch("/api/opportunities/{opp_id}/status", response_model=OpportunityDetail)
    def api_status(opp_id: int, update: StatusUpdate):
        with conn() as c:
            try:
                if not repo.set_status(c, opp_id, update.status, update.note, settings=settings):
                    raise HTTPException(404, "Opportunity not found")
            except repo.BidRejected as exc:
                raise HTTPException(409, str(exc))
        return load_detail(opp_id)

    @app.put("/api/opportunities/{opp_id}/notes", response_model=OpportunityDetail)
    def api_notes(opp_id: int, update: NotesUpdate):
        with conn() as c:
            if not repo.set_notes(c, opp_id, update.notes):
                raise HTTPException(404, "Opportunity not found")
        return load_detail(opp_id)

    @app.get("/api/opportunities/{opp_id}/rfq-email")
    def api_rfq(opp_id: int, distributor: Optional[str] = None) -> dict[str, str]:
        detail = load_detail(opp_id)
        with conn() as c:
            row = repo.get_row(c, opp_id)
        name = distributor or (detail.analysis.distributors[0].name
                               if detail.analysis and detail.analysis.distributors else "Distributor")
        return {"distributor": name, "email": rfq_email(row, detail.analysis, name, settings)}

    @app.post("/api/opportunities/{opp_id}/quotes", response_model=Quote, status_code=201)
    def api_add_quote(opp_id: int, quote: QuoteCreate):
        load_detail(opp_id)
        result = calc_for(opp_id, quote)
        with conn() as c:
            return repo.add_quote(c, opp_id, quote, result)

    @app.delete("/api/opportunities/{opp_id}/quotes/{quote_id}", status_code=204)
    def api_delete_quote(opp_id: int, quote_id: int):
        with conn() as c:
            if not repo.delete_quote(c, opp_id, quote_id):
                raise HTTPException(404, "Quote not found")

    @app.post("/api/pricing/calc", response_model=PricingResult)
    def api_calc(data: PricingInput, opportunity_id: Optional[int] = None):
        return calc_for(opportunity_id, data)

    @app.post("/api/scan", status_code=202)
    def api_scan(req: ScanRequest = Body(default_factory=ScanRequest)) -> dict[str, Any]:
        started = start_scan(req)
        snap = app.state.scan.snapshot()
        if not started and not snap["running"]:
            raise HTTPException(400, snap["error"] or "Scan could not start")
        return {"started": started, **snap}

    @app.get("/api/scan")
    def api_scan_status() -> dict[str, Any]:
        return app.state.scan.snapshot()

    @app.post("/api/brief")
    def api_brief(brief_date: Optional[date] = None) -> dict[str, Any]:
        result = daily_brief.generate_brief(brief_date, settings=settings, db_path=db_path)
        return {"brief_date": result.brief_date, "items": result.count,
                "markdown_path": str(result.md_path), "html_path": str(result.html_path)}

    return app


def _err(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
    return "Please enter numbers only." if isinstance(exc, ValueError) else str(exc)


def _check_date(value: str) -> None:
    try:
        date.fromisoformat(value)
    except ValueError:
        raise HTTPException(400, "Date must be YYYY-MM-DD")
