"""Document rendering: HTML (Jinja2) -> PDF (xhtml2pdf, pure Python, works on Windows),
CSV exports, outreach template merge, capability statement and static site."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..config import DOC_TEMPLATES_DIR, SITE_DIR

_env = Environment(loader=FileSystemLoader(str(DOC_TEMPLATES_DIR)), autoescape=select_autoescape(["html"]))
_env.filters["money"] = lambda v: "" if v is None else f"${v:,.2f}"
_env.filters["pct"] = lambda v: "" if v is None else f"{v:,.2f}%"


def render_doc(template: str, **ctx) -> str:
    return _env.get_template(template).render(generated=datetime.now().strftime("%Y-%m-%d %H:%M"), **ctx)


def html_to_pdf(html: str) -> bytes:
    from xhtml2pdf import pisa

    out = io.BytesIO()
    result = pisa.CreatePDF(src=html, dest=out, encoding="utf-8")
    if result.err:
        raise RuntimeError(f"PDF rendering failed with {result.err} error(s)")
    return out.getvalue()


def qc_report_html(record, report: dict) -> str:
    return render_doc("qc_report.html", r=report, rec=record, final=record.status == "Final")


def recon_html(run, result: dict) -> str:
    return render_doc("recon_report.html", run=run, res=result)


# ---------------------------------------------------------------------------
# Capability statement & static site
# ---------------------------------------------------------------------------

def credential_lists(tasks) -> tuple[list[str], list[str]]:
    """Held vs. in-progress credentials, taken from the launch tracker so the capability
    statement never claims something that isn't Active."""
    held, pending = [], []
    names = {
        "SBA VetCert": "SBA VetCert", "VetHUB": "Texas VetHUB certified", "CMBL": "Texas CMBL vendor",
        "SAM.gov": "SAM.gov registered", "OSHA 30": "OSHA 30-Hour Construction", "CQM-C": "USACE CQM-C",
        "NABCEP": "NABCEP PV Associate", "Onward to Opportunity": "PMP / CAPM / Lean Six Sigma (IVMF)",
        "General liability": "General liability 1M / 2M", "Professional liability": "Professional liability (E&O) 1M",
    }
    for t in tasks:
        for key, label in names.items():
            if key in t.title:
                if key == "SBA VetCert":  # label follows the task title: "SBA VetCert SDVOSB" or "SBA VetCert VOSB"
                    label = ("SBA VetCert SDVOSB" if "SDVOSB" in t.title and "VOSB / SDVOSB" not in t.title
                             else "SBA VetCert VOSB" if "VOSB" in t.title and "SDVOSB" not in t.title else "SBA VetCert")
                (held if t.status == "Active" else pending).append(label)
    return held, pending


def capability_html(profile: dict, tasks, for_pdf: bool = True) -> str:
    held, pending = credential_lists(tasks)
    return render_doc("capability_statement.html", p=profile, held=held, pending=pending, for_pdf=for_pdf,
                      today=date.today().strftime("%B %Y"))


def build_site(profile: dict, tasks, out_dir: Path | None = None) -> Path:
    out_dir = out_dir or SITE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    held, pending = credential_lists(tasks)
    html = render_doc("site_index.html", p=profile, held=held, pending=pending, year=date.today().year)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    (out_dir / "capability-statement.pdf").write_bytes(html_to_pdf(capability_html(profile, tasks)))
    return out_dir / "index.html"


# ---------------------------------------------------------------------------
# CSV & templates
# ---------------------------------------------------------------------------

def rows_to_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    if not rows:
        return ""
    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    w.writeheader()
    for r in rows:
        w.writerow({k: ("; ".join(f"{a}={b}" for a, b in v.items()) if isinstance(v, dict) else v) for k, v in r.items()})
    return out.getvalue()


def merge_template(text: str, values: dict) -> str:
    """Replace {placeholders}; unknown or empty ones are left visible as [placeholder]."""
    def sub(m):
        v = values.get(m.group(1))
        return str(v) if v not in (None, "") else f"[{m.group(1)}]"
    return re.sub(r"\{([a-z_]+)\}", sub, text or "")
