"""Business rules for the solicitation pipeline and QC report review."""
from __future__ import annotations

import re
from datetime import datetime

from ..config import Settings

HHS_PAT = re.compile(r"\b(hhsc|hhs|health and human services|dshs|dfps)\b", re.I)


def purchase_category(level: str, value: float | None, settings: Settings) -> str:
    if value is None:
        return "Value unknown"
    if level == "Federal":
        return ("Federal micro-purchase" if value <= settings.federal_micro_purchase_threshold
                else "Federal simplified acquisition" if value <= 350000 else "Federal large acquisition")
    if level == "Texas Local":
        return "Texas local informal (below formal bid threshold)" if value < settings.texas_local_informal_threshold else "Texas local formal bid"
    return "Texas state purchase"


def solicitation_view(s, settings: Settings) -> dict:
    """Computed fields: purchase category, HHS conflict, go/no-go score and recommendation."""
    checklist = s.checklist or {}
    yes = sum(1 for v in checklist.values() if v)
    total = len(checklist)
    conflict = bool(HHS_PAT.search(f"{s.agency} {s.title} {s.notes}"))
    if conflict:
        rec = "No-Go: HHSC/HHS conflict (outside-employment exclusion)"
    elif total and yes == total:
        rec = "Go: every checklist item confirmed"
    elif total and yes >= total * 0.7:
        rec = "Review: most items confirmed"
    else:
        rec = "Not ready: complete the checklist"
    return {
        "purchase_category": purchase_category(s.level, s.estimated_value, settings),
        "hhs_conflict": conflict,
        "go_score": f"{yes}/{total}",
        "recommendation": rec,
    }


class ReviewError(ValueError):
    pass


def finalize_report(record, reviewer_name: str, attest: bool, acknowledged: list[int], notes: str) -> None:
    """Human-in-the-loop gate. A report becomes Final / Client-Ready only when a named reviewer
    attests to it and acknowledges every review flag."""
    flags = (record.report or {}).get("review_flags", [])
    if record.status == "Final":
        raise ReviewError("Report is already final.")
    if not attest:
        raise ReviewError("The reviewer must attest that every finding, severity, owner, date and citation was verified.")
    if len((reviewer_name or "").strip()) < 2:
        raise ReviewError("A reviewer name is required.")
    missing = [i for i in range(len(flags)) if i not in set(acknowledged)]
    if missing:
        raise ReviewError(f"{len(missing)} review flag(s) not acknowledged: " + "; ".join(flags[i][:80] for i in missing[:3]))
    for d in (record.report or {}).get("deficiencies", []):
        if not d.get("owner") or not d.get("target_closeout_date"):
            raise ReviewError(f"Deficiency {d.get('id')} needs an owner and a target closeout date.")
    record.status = "Final"
    record.reviewer_name = reviewer_name.strip()
    record.reviewed_at = datetime.now()
    record.review_notes = notes
    report = dict(record.report)
    report["requires_human_review"] = False
    record.report = report
