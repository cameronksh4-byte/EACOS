"""Deterministic relevance filter and scoring.

Runs on the search record first (title, NAICS, PSC, set-aside) so we only
spend SAM.gov quota on descriptions for notices worth reading, then again
after the description is fetched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from app.config import Settings
from app.schemas import OpportunityIn

SET_ASIDE_POINTS = {
    "SDVOSBS": 45,  # SDVOSB sole source
    "SDVOSBC": 40,  # SDVOSB set-aside
    "VSS": 22,      # VOSB sole source (VA)
    "VSA": 20,      # VOSB set-aside (VA)
    "SBA": 12,      # Total small business
    "SBP": 10,      # Partial small business
    "": 0,
}
PTYPE_POINTS = {"k": 20, "o": 18, "r": 12, "p": 5}


@dataclass
class FilterResult:
    passed: bool
    score: float
    terms: list[str] = field(default_factory=list)
    reason: str = ""


def _contains(text: str, phrase: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", text) is not None


def evaluate(opp: OpportunityIn, settings: Settings, extra_text: str = "", now: Optional[datetime] = None) -> FilterResult:
    """Score a notice. ``extra_text`` is the description/attachment text when known."""
    title = opp.title.lower()
    text = f"{title}\n{extra_text.lower()}"
    terms: list[str] = []

    # Hard exclusions first.
    for phrase in settings.exclude_keywords:
        if phrase and _contains(title, phrase):
            return FilterResult(False, 0.0, [phrase], f"excluded keyword '{phrase}'")

    # Deadline already passed?
    if opp.response_deadline:
        try:
            deadline = datetime.fromisoformat(opp.response_deadline.replace("Z", "+00:00"))
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            if deadline < (now or datetime.now(timezone.utc)):
                return FilterResult(False, 0.0, [], "response deadline has passed")
        except ValueError:
            pass

    naics_hit = bool(opp.naics) and opp.naics in settings.naics_codes
    psc_hit = bool(opp.psc) and any(opp.psc.upper().startswith(p) for p in settings.psc_prefixes)
    if naics_hit:
        terms.append(f"NAICS {opp.naics}")
    if psc_hit:
        terms.append(f"PSC {opp.psc}")

    keyword_hits = [k for k in settings.keywords if k and _contains(text, k)]
    terms.extend(keyword_hits[:8])

    if not (naics_hit or psc_hit or keyword_hits):
        return FilterResult(False, 0.0, terms, "no NAICS, PSC or keyword match")

    score = 0.0
    score += SET_ASIDE_POINTS.get(opp.set_aside_code.upper(), 5)
    score += PTYPE_POINTS.get(opp.ptype, 0)
    score += 20 if naics_hit else 0
    score += 15 if psc_hit else 0
    score += min(20, 5 * len(keyword_hits))

    # A service PSC (letter-prefixed) is a weak fit for a product reseller.
    if opp.psc and opp.psc[0].isalpha():
        score -= 15
        terms.append("service PSC")

    passed = score >= settings.min_relevance_score
    return FilterResult(passed, round(score, 1), terms, "" if passed else f"score {score:.0f} below minimum")


def agency_matches(opp: OpportunityIn, settings: Settings) -> bool:
    """Client-side agency check, in case the API ignored the agency parameter."""
    if not settings.sam_agency_match:
        return True
    haystack = f"{opp.agency} {opp.sub_agency} {opp.raw.get('fullParentPathName', '')}".upper()
    return any(token in haystack for token in settings.sam_agency_match)
