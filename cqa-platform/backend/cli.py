"""Command-line toolkit.

    python -m backend.cli init                      create and seed the database
    python -m backend.cli serve [--port 8000]       start the dashboard
    python -m backend.cli recon SOV.csv FIELD.csv [--threshold 10] [--out report.pdf|report.csv]
    python -m backend.cli qa NOTES.txt --project "Name" [--date 2026-12-02] [--photos a.jpg b.jpg] [--provider mock] [--out report.pdf]
    python -m backend.cli capability [--out capability-statement.pdf]
    python -m backend.cli site                      write site/index.html and site/capability-statement.pdf
    python -m backend.cli export tasks|bids|primes [--out file.csv]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import select


def _db():
    from .app.config import get_settings
    from .app.db import Database
    from .app.seed import seed_if_empty
    settings = get_settings()
    db = Database(settings.database_url)
    db.create_all()
    s = db.SessionLocal()
    seed_if_empty(s)
    return settings, s


def cmd_init(_args) -> int:
    settings, s = _db()
    from .app.models import LaunchTask
    n = len(s.scalars(select(LaunchTask)).all())
    print(f"Database ready at {settings.database_url} ({n} launch tasks).")
    return 0


def cmd_serve(args) -> int:
    import uvicorn
    uvicorn.run("backend.app.main:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def cmd_recon(args) -> int:
    from .app.services import documents
    from .app.services.reconciliation import ReconciliationError, reconcile_csv, result_to_csv
    try:
        res = reconcile_csv(Path(args.sov).read_text(encoding="utf-8-sig"), Path(args.field).read_text(encoding="utf-8-sig"),
                            threshold_pct=args.threshold)
    except (ReconciliationError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    s = res["summary"]
    print(f"Contract sum ${s['contract_sum']:,.2f} | billed ${s['billed_to_date']:,.2f} ({s['billed_pct']}%) | "
          f"field-verified ${s['field_verified_value']:,.2f} ({s['field_verified_pct']}%)")
    print(f"Front-loaded ${s['front_loaded_amount']:,.2f} | suggested withholding ${s['recommended_withholding']:,.2f} | "
          f"flags High {s['flag_counts']['High']} Medium {s['flag_counts']['Medium']} Info {s['flag_counts']['Info']}")
    for f in res["flags"]:
        print(f"  [{f['severity']}] {f['code']}: {f['message']}")
    if args.out:
        out = Path(args.out)
        if out.suffix.lower() == ".pdf":
            run = type("Run", (), {"project_name": args.project, "pay_app_number": args.pay_app})()
            out.write_bytes(documents.html_to_pdf(documents.recon_html(run, res)))
        else:
            out.write_text(result_to_csv(res), encoding="utf-8")
        print(f"Wrote {out}")
    return 0


def cmd_qa(args) -> int:
    from .app.services import documents, qa_extraction
    settings, _ = _db()
    meta = {"project_name": args.project, "project_number": args.number, "location": args.location,
            "report_date": args.date or date.today().isoformat(), "inspector": args.inspector}
    report, source = qa_extraction.build_report(meta, Path(args.notes).read_text(encoding="utf-8"), args.photos or [],
                                                settings, provider=None if args.provider == "auto" else args.provider)
    data = qa_extraction.report_to_json(report)
    print(f"Source: {source} | {len(data['deficiencies'])} deficiencies | {len(data['review_flags'])} review flags | status: Needs Review")
    if args.out:
        out = Path(args.out)
        if out.suffix.lower() == ".pdf":
            rec = type("Rec", (), {"status": "Needs Review", "reviewer_name": "", "reviewed_at": None, "review_notes": ""})()
            out.write_bytes(documents.html_to_pdf(documents.qc_report_html(rec, data)))
        else:
            out.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"Wrote {out} (DRAFT; finalize it in the dashboard after review)")
    return 0


def cmd_capability(args) -> int:
    from .app.models import CompanyProfile, LaunchTask
    from .app.services import documents
    _, s = _db()
    pdf = documents.html_to_pdf(documents.capability_html(s.get(CompanyProfile, 1).data, s.scalars(select(LaunchTask)).all()))
    Path(args.out).write_bytes(pdf)
    print(f"Wrote {args.out}")
    return 0


def cmd_site(_args) -> int:
    from .app.models import CompanyProfile, LaunchTask
    from .app.services import documents
    _, s = _db()
    path = documents.build_site(s.get(CompanyProfile, 1).data, s.scalars(select(LaunchTask)).all())
    print(f"Wrote {path} and {path.parent / 'capability-statement.pdf'}")
    return 0


def cmd_export(args) -> int:
    from .app import schemas
    from .app.models import LaunchTask, PrimeContact, Solicitation
    from .app.services import documents
    from .app.services.pipeline import solicitation_view
    settings, s = _db()
    if args.what == "tasks":
        rows = [schemas.LaunchTaskOut.model_validate(t).model_dump() for t in s.scalars(select(LaunchTask))]
    elif args.what == "bids":
        rows = [{**schemas.SolicitationOut.model_validate(b).model_dump(), **solicitation_view(b, settings)} for b in s.scalars(select(Solicitation))]
    else:
        rows = [schemas.PrimeOut.model_validate(p).model_dump() for p in s.scalars(select(PrimeContact))]
    text = documents.rows_to_csv(rows)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote {args.out} ({len(rows)} rows)")
    else:
        sys.stdout.write(text)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m backend.cli", description="RGV CQA & Project Controls toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create and seed the database").set_defaults(fn=cmd_init)
    sp = sub.add_parser("serve", help="start the dashboard")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8000)
    sp.add_argument("--reload", action="store_true")
    sp.set_defaults(fn=cmd_serve)
    rp = sub.add_parser("recon", help="reconcile a pay application against field data")
    rp.add_argument("sov")
    rp.add_argument("field")
    rp.add_argument("--threshold", type=float, default=10.0)
    rp.add_argument("--project", default="Project")
    rp.add_argument("--pay-app", default="")
    rp.add_argument("--out")
    rp.set_defaults(fn=cmd_recon)
    qp = sub.add_parser("qa", help="draft a daily QC report from field notes")
    qp.add_argument("notes")
    qp.add_argument("--project", required=True)
    qp.add_argument("--number", default="")
    qp.add_argument("--location", default="")
    qp.add_argument("--inspector", default="")
    qp.add_argument("--date")
    qp.add_argument("--photos", nargs="*")
    qp.add_argument("--provider", default="auto", choices=["auto", "anthropic", "openai", "mock"])
    qp.add_argument("--out")
    qp.set_defaults(fn=cmd_qa)
    cp = sub.add_parser("capability", help="export the capability statement PDF")
    cp.add_argument("--out", default="capability-statement.pdf")
    cp.set_defaults(fn=cmd_capability)
    sub.add_parser("site", help="generate the static website").set_defaults(fn=cmd_site)
    ep = sub.add_parser("export", help="export a table to CSV")
    ep.add_argument("what", choices=["tasks", "bids", "primes"])
    ep.add_argument("--out")
    ep.set_defaults(fn=cmd_export)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
