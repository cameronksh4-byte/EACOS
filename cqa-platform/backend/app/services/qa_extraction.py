"""Field notes -> structured Daily QC & Deficiency Report.

Providers:
  * anthropic - Claude via the official Anthropic SDK with Pydantic structured outputs
  * openai    - any OpenAI-compatible /chat/completions endpoint with a JSON schema
  * mock      - deterministic offline rule-based extractor (used when no key is set,
                and as the fallback when an AI call fails)

Every report produced here starts in "Needs Review" with review flags; nothing is
client-ready until a named reviewer finalizes it (see routers/qa.py).
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta

from ..config import Settings
from .qa_schemas import (Citation, CodeBody, DailyQCReport, Deficiency, DeficiencyOut, Phase,
                         PhaseInspection, QCExtraction, Severity)

SYSTEM_PROMPT = """You are a construction quality-control (CQC) documentation assistant for a veteran-owned \
construction quality assurance firm in the Rio Grande Valley of Texas. You turn a field inspector's raw notes \
into a structured daily QC and deficiency report organized by the USACE Three-Phase Control system \
(Preparatory, Initial, Follow-Up).

Rules:
- Use only facts in the notes. Never invent measurements, locations, quantities, names or dates.
- A deficiency is anything the notes describe as missing, damaged, incorrect, unsafe or not per plans/specs.
- Severity: Critical = immediate risk to life or of fire/shock, or work that must stop; Major = code or spec \
non-conformance that must be corrected before acceptance; Minor = workmanship, housekeeping or documentation.
- Cite NEC, IBC, OSHA (29 CFR 1926) or project-spec sections only when you are confident the section applies, \
and write the section number exactly. Fewer correct citations are better than many weak ones. If unsure, give \
no citation and add an entry to `uncertainties`.
- `photo_refs` may contain only filenames from the provided photo list.
- `owner` names the responsible party or trade, not a person, unless the notes name one.
- Put anything unclear or assumed in `uncertainties` so the human reviewer checks it."""

# ---------------------------------------------------------------------------
# Offline rule-based extractor
# ---------------------------------------------------------------------------

# (pattern, code, section, note, severity, owner, feature_of_work)
RULES: list[tuple[str, CodeBody, str, str, Severity, str, str]] = [
    (r"fall protection|guardrail|harness|unprotected (side|edge)|roof edge|leading edge",
     CodeBody.osha, "1926.501(b)(1)", "Fall protection is required at unprotected sides and edges 6 ft or more above a lower level.",
     Severity.critical, "General contractor (site safety)", "Site safety"),
    (r"trench|excavation", CodeBody.osha, "1926.652", "Excavations require a protective system unless an exception applies.",
     Severity.critical, "Sitework subcontractor", "Excavation"),
    (r"exposed (live|energized)|energized|open knockout|missing (dead ?front|cover)|unguarded",
     CodeBody.nec, "110.27", "Live parts must be guarded against accidental contact.",
     Severity.critical, "Electrical subcontractor", "Electrical safety"),
    (r"ladder", CodeBody.osha, "1926.1053(b)(1)", "Portable ladder side rails must extend at least 3 ft above the upper landing.",
     Severity.major, "General contractor (site safety)", "Site safety"),
    (r"gfci|ground[- ]fault", CodeBody.osha, "1926.404(b)(1)", "Temporary receptacles on construction sites require GFCI protection or an assured grounding program.",
     Severity.major, "Electrical subcontractor", "Temporary power"),
    (r"hard ?hat|safety glasses|eye protection|\bppe\b", CodeBody.osha, "1926.100", "Head protection is required where there is a danger of head injury (see also 1926.102 for eye protection).",
     Severity.major, "General contractor (site safety)", "Site safety"),
    (r"rapid shutdown", CodeBody.nec, "690.12", "PV systems on buildings require rapid shutdown of PV circuits.",
     Severity.major, "Electrical subcontractor", "PV rapid shutdown"),
    (r"torque", CodeBody.nec, "110.14(D)", "Terminal connections must be tightened to the manufacturer's specified torque.",
     Severity.major, "Electrical subcontractor", "Electrical terminations"),
    (r"ground(ing|ed)?\b|bonding|\begc\b|grounding lug|wee[bs]", CodeBody.nec, "690.43", "PV module frames and equipment must be bonded and connected to an equipment grounding conductor.",
     Severity.major, "Electrical subcontractor", "PV grounding and bonding"),
    (r"working (space|clearance)|clearance in front", CodeBody.nec, "110.26", "Working space is required in front of electrical equipment.",
     Severity.major, "Electrical subcontractor", "Electrical equipment"),
    (r"interconnect|backfeed|busbar|bus bar", CodeBody.nec, "705.12", "Load-side interconnection must meet busbar and conductor ampacity limits.",
     Severity.major, "Electrical subcontractor", "Utility interconnection"),
    (r"conduit|strap|unsupported|support(ed)? (every|at)", CodeBody.nec, "300.11", "Raceways and cables must be securely fastened in place.",
     Severity.major, "Electrical subcontractor", "Raceways"),
    (r"wire management|cable management|conductors? (touching|resting|laying)|wiring (touching|resting)|pv wire|\bwire[sd]?\b",
     CodeBody.nec, "690.31", "PV system wiring methods; conductors must be supported and protected from physical damage (see also 300.4).",
     Severity.major, "Electrical subcontractor", "PV DC wiring"),
    (r"label|placard|signage|marking", CodeBody.nec, "690.56", "PV systems require identification and rapid-shutdown labeling at specified locations.",
     Severity.minor, "Electrical subcontractor", "PV labeling"),
    (r"flashing|roof penetration|penetrations?|leak", CodeBody.ibc, "1503.2", "Roof flashing must be installed to prevent moisture entry at penetrations and intersections.",
     Severity.major, "Roofing subcontractor", "Roof penetrations"),
    (r"concrete|footing|pier|pile|anchor bolt|foundation", CodeBody.ibc, "1705.3", "Concrete construction requires special inspection per the statement of special inspections.",
     Severity.major, "Concrete subcontractor", "Foundations"),
    (r"\brack(s|ing)?\b|\brails?\b|\bclamps?\b|\bmodules?\b|\bpanels?\b|\binverters?\b|optimizer|microinverter|combiner",
     CodeBody.nec, "110.3(B)", "Listed equipment must be installed per its listing and the manufacturer's instructions.",
     Severity.major, "Solar installation subcontractor", "PV array and equipment"),
    (r"housekeeping|debris|trash|cluttered", CodeBody.osha, "1926.25", "Work areas must be kept clear of scrap and debris.",
     Severity.minor, "General contractor (site safety)", "Housekeeping"),
    (r"submittal|shop drawing|approved product", CodeBody.spec, "01 33 00", "Submittal procedures (UFGS-style section numbering; confirm against the project manual).",
     Severity.minor, "General contractor", "Submittals"),
]

DEFICIENCY_PAT = re.compile(
    r"\b(missing|not (installed|torqued|labeled|labelled|grounded|bonded|secured|supported|per|to)|no |without|lacks?|"
    r"damaged|cracked|broken|loose|exposed|improper(ly)?|incorrect(ly)?|failed|fails|unsecured|unsupported|"
    r"deficient|out of tolerance|does not|doesn't|did not|didn't|open knockout|leak(ing)?|undersized|wrong|"
    r"short of|insufficient|not wearing|scattered|left (on|in) the)", re.I)
WEATHER_PAT = re.compile(r"\b(weather|sunny|cloudy|overcast|rain|wind|humid|°f|degrees|clear skies|hot)\b", re.I)
SAFETY_PAT = re.compile(r"\b(toolbox talk|safety meeting|jha|jsa|ppe|hard ?hats?|safety)\b", re.I)
INSPECT_PAT = re.compile(r"\b(inspect(ed|ion)?|checked|verified|observed|walked|witnessed|reviewed|preparatory|initial|follow[- ]up)\b", re.I)
PREP_PAT = re.compile(r"\b(preparatory|prep meeting|pre-?installation|pre-?con|submittal|delivered|received|staged|before work)\b", re.I)
INITIAL_PAT = re.compile(r"\b(initial|first (section|row|array|pour|install)|mock-?up|start(ed)? of|began)\b", re.I)
LOC_THE_PAT = re.compile(r"\b(?:at|on|near|in)\s+(the\s+(?:[a-z0-9-]+\s){0,4}?(?:disconnect|parapet|yard|area|roof(?: deck)?|deck|panel|inverter \w+|inverter|row \w+|bay \w+|building|wall|edge|switchgear|meter|combiner|carport|lot|trench|footing|pad))\b", re.I)
LOC_PAT = re.compile(r"\b(?:at|on|near|in)\s+((?:row|array|bay|building|bldg|roof|panel|inverter|combiner|area|level|grid|column|unit|lot|carport|string|zone|section|room)\s*[\w.-]+)", re.I)


def _sentences(notes: str) -> list[str]:
    out = []
    for raw_line in notes.splitlines():
        line = raw_line.strip(" -*•\t")
        if not line:
            continue
        parts = re.split(r"(?<=[.;])\s+(?=[A-Z0-9])", line)
        out.extend(p.strip().rstrip(".;") for p in parts if p.strip())
    return out


def _photo_refs(sentence: str, photos: list[str]) -> list[str]:
    refs = []
    s = sentence.lower()
    words = set(re.findall(r"[a-z]{4,}", s))
    for p in photos:
        stem = p.rsplit(".", 1)[0].lower()
        if stem and stem in s:
            refs.append(p)
            continue
        tokens = {t for t in re.split(r"[^a-z]+", stem) if len(t) >= 4}
        if tokens & words:
            refs.append(p)
    return refs


def _days_for(sev: Severity) -> int:
    return {Severity.critical: 0, Severity.major: 3, Severity.minor: 7}[sev]


def mock_extract(notes: str, photos: list[str]) -> QCExtraction:
    weather, work, safety, inspections, deficiencies, uncertainties = "", [], [], [], [], []
    for s in _sentences(notes):
        if WEATHER_PAT.search(s) and not DEFICIENCY_PAT.search(s) and not weather:
            weather = re.sub(r"^weather\s*[:\-]\s*", "", s, flags=re.I)
            continue
        matches = [r for r in RULES if re.search(r[0], s, re.I)]
        if any(m[6] == "Housekeeping" for m in matches):  # "module packaging" is debris, not equipment
            matches = [m for m in matches if m[6] in ("Housekeeping", "Site safety")]
        is_def = bool(DEFICIENCY_PAT.search(s))
        phase = Phase.preparatory if PREP_PAT.search(s) else Phase.initial if INITIAL_PAT.search(s) else Phase.follow_up
        feature = matches[0][6] if matches else "General"
        if is_def:
            sev = max((m[4] for m in matches), key=lambda x: {"Critical": 3, "Major": 2, "Minor": 1}[x.value], default=Severity.minor)
            owner = next((m[5] for m in matches if m[4] == sev), matches[0][5] if matches else "General contractor")
            seen, cites = set(), []
            for m in matches:
                if (m[1], m[2]) not in seen:
                    seen.add((m[1], m[2]))
                    cites.append(Citation(code=m[1], section=m[2], note=m[3]))
            loc = LOC_PAT.search(s) or LOC_THE_PAT.search(s)
            if not cites:
                uncertainties.append(f"No code section identified for: \"{s}\". Reviewer to assign a citation or mark as workmanship.")
            if not loc:
                uncertainties.append(f"Location not stated for: \"{s}\".")
            deficiencies.append(Deficiency(
                description=s, location=loc.group(1) if loc else "Not stated in notes", severity=sev,
                citations=cites[:2], corrective_action=_corrective_action(s, matches), owner=owner,
                days_to_close=_days_for(sev), photo_refs=_photo_refs(s, photos)))
            inspections.append(PhaseInspection(phase=phase, feature_of_work=feature, findings=s, result="Deficient"))
        elif SAFETY_PAT.search(s):
            safety.append(s)
        elif INSPECT_PAT.search(s):
            inspections.append(PhaseInspection(phase=phase, feature_of_work=feature, findings=s, result="Acceptable"))
        else:
            work.append(s)
    crit = sum(1 for d in deficiencies if d.severity == Severity.critical)
    summary = (f"{len(deficiencies)} deficiencies recorded ({crit} critical). "
               f"{len(inspections)} three-phase inspection entries. Draft generated offline from field notes.")
    return QCExtraction(weather=weather or "Not recorded", work_performed=work, inspections=inspections,
                        deficiencies=deficiencies, safety_observations=safety, summary=summary,
                        uncertainties=uncertainties)


def _corrective_action(s: str, matches) -> str:
    low = s.lower()
    if "label" in low or "placard" in low:
        return "Install the required labels per the approved drawings and code; photograph for closeout."
    if "torque" in low:
        return "Re-torque to manufacturer's specification with a calibrated tool; mark terminations and record values."
    if "fall protection" in low or "guardrail" in low or "harness" in low:
        return "Stop exposed work until compliant fall protection is in place; re-brief crew."
    if matches:
        return "Correct to comply with the cited requirement and approved drawings; notify QC for follow-up inspection."
    return "Correct per approved drawings and specifications; notify QC for follow-up inspection."


# ---------------------------------------------------------------------------
# AI providers
# ---------------------------------------------------------------------------

class LLMError(RuntimeError):
    pass


def _user_prompt(meta: dict, notes: str, photos: list[str]) -> str:
    return (
        f"Project: {meta.get('project_name', '')}\nProject number: {meta.get('project_number', '')}\n"
        f"Location: {meta.get('location', '')}\nReport date: {meta.get('report_date', '')}\n"
        f"Inspector: {meta.get('inspector', '')}\n\nPhoto files: {', '.join(photos) if photos else '(none)'}\n\n"
        f"<field_notes>\n{notes}\n</field_notes>"
    )


def anthropic_extract(meta: dict, notes: str, photos: list[str], settings: Settings) -> QCExtraction:
    import anthropic  # imported lazily so the app runs without the SDK configured

    client = anthropic.Anthropic()
    try:
        response = client.beta.messages.parse(
            model=settings.anthropic_model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": _user_prompt(meta, notes, photos)}],
            output_format=QCExtraction,
            output_config={"effort": settings.anthropic_effort},
            # Server-side refusal fallback: if the model declines, the API reruns the request on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError as e:
        raise LLMError("Anthropic authentication failed; check ANTHROPIC_API_KEY.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Anthropic rate limit reached; try again shortly.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Could not reach the Anthropic API.") from e
    if response.stop_reason == "refusal":
        raise LLMError("The model declined this request.")
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        raise LLMError("The model response was incomplete.")
    return response.parsed_output


def openai_compatible_extract(meta: dict, notes: str, photos: list[str], settings: Settings) -> QCExtraction:
    import httpx

    key = os.environ.get("OPENAI_API_KEY", "")
    if not key or not settings.openai_model:
        raise LLMError("OPENAI_API_KEY and OPENAI_MODEL must be set for the OpenAI-compatible provider.")
    body = {
        "model": settings.openai_model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": _user_prompt(meta, notes, photos)}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "qc_extraction", "schema": QCExtraction.model_json_schema()}},
    }
    try:
        r = httpx.post(settings.openai_base_url.rstrip("/") + "/chat/completions",
                       headers={"Authorization": f"Bearer {key}"}, json=body, timeout=180)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
        return QCExtraction.model_validate_json(content)
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise LLMError(f"OpenAI-compatible endpoint failed: {e}") from e


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def build_report(meta: dict, notes: str, photos: list[str], settings: Settings,
                 provider: str | None = None) -> tuple[DailyQCReport, str]:
    """Return (report, source). Falls back to the offline extractor if an AI call fails."""
    provider = provider or settings.resolved_llm_provider()
    flags: list[str] = []
    source = provider
    try:
        if provider == "anthropic":
            extraction = anthropic_extract(meta, notes, photos, settings)
        elif provider == "openai":
            extraction = openai_compatible_extract(meta, notes, photos, settings)
        else:
            extraction = mock_extract(notes, photos)
            source = "mock"
    except LLMError as e:
        extraction = mock_extract(notes, photos)
        flags.append(f"AI extraction failed ({e}). This draft was produced by the offline rule-based extractor instead.")
        source = "mock"

    report_date = date.fromisoformat(meta["report_date"])
    valid_photos = set(photos)
    defs = []
    for i, d in enumerate(extraction.deficiencies, start=1):
        refs = [p for p in d.photo_refs if p in valid_photos]
        dropped = [p for p in d.photo_refs if p not in valid_photos]
        if dropped:
            flags.append(f"D-{i:03d}: removed photo references not in the upload list ({', '.join(dropped)}).")
        days = max(0, int(d.days_to_close))
        defs.append(DeficiencyOut(**{**d.model_dump(), "photo_refs": refs}, id=f"D-{i:03d}",
                                  target_closeout_date=(report_date + timedelta(days=days)).isoformat()))
    linked = {p for d in defs for p in d.photo_refs}
    photo_list = [{"filename": p, "linked_to": [d.id for d in defs if p in d.photo_refs]} for p in photos]
    unlinked = [p for p in photos if p not in linked]

    flags.insert(0, "Draft only. A qualified reviewer must verify every finding, severity, owner, date and code "
                    "citation before this report is marked Final / Client-Ready.")
    if source == "mock" and not any("AI extraction failed" in f for f in flags):
        flags.append("Generated by the offline rule-based extractor (no AI provider configured). Severities and citations are keyword-based.")
    cited = sorted({f"{c.code.value} {c.section}" for d in defs for c in d.citations})
    if cited:
        flags.append("Verify each citation against the code edition adopted by the authority having jurisdiction "
                     f"(Texas cities adopt different NEC/IBC editions): {', '.join(cited)}.")
    flags.extend(f"Notes unclear: {u}" for u in extraction.uncertainties)
    if unlinked:
        flags.append(f"Photos not linked to any deficiency: {', '.join(unlinked)}.")
    if any(d.severity == Severity.critical for d in defs):
        flags.append("Critical deficiencies present: confirm stop-work or immediate notification was made and record who was notified.")

    report = DailyQCReport(
        project_name=meta.get("project_name", ""), project_number=meta.get("project_number", ""),
        contract_number=meta.get("contract_number", ""), location=meta.get("location", ""),
        report_date=report_date.isoformat(), inspector=meta.get("inspector", ""),
        weather=extraction.weather, work_performed=extraction.work_performed, inspections=extraction.inspections,
        deficiencies=defs, safety_observations=extraction.safety_observations, photos=photo_list,
        summary=extraction.summary, generated_by=source, requires_human_review=True, review_flags=flags,
    )
    return report, source


def report_to_json(report: DailyQCReport) -> dict:
    return json.loads(report.model_dump_json())
