"""The scan pipeline: SAM.gov search -> dedup -> filter -> description -> sourcing
analysis -> USAspending price history.

Modes
-----
live     Real SAM.gov (needs SAM_API_KEY) and real USAspending.
mock     Built-in sample SAM.gov notices; real USAspending, falling back to
         sample award history if USAspending can't be reached.
offline  Sample SAM.gov notices and sample award history. No network at all.

Quota rules
-----------
* Every notice id is stored in ``seen_notices`` the first time it is seen,
  whether it passed the filter or not, so it is never processed twice.
* An amendment (new notice id, same solicitation number) only updates the
  title and deadline of the existing record; no description is re-fetched.
* Descriptions and attachments are only fetched for notices that passed the
  filter, best score first, up to ``SAM_MAX_DESC_FETCH`` per scan and never
  past the daily call budget.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

import httpx

from app import repository as repo
from app.clients.http import ApiError, QuotaExceeded, redact
from app.clients.mock_data import MockSamClient, MockUsaSpendingClient
from app.clients.sam_client import SamClient, normalize_notice
from app.clients.usaspending_client import UsaSpendingClient
from app.config import Settings, get_settings
from app.db import get_conn
from app.schemas import AwardBenchmark, Contact, OpportunityIn, ScanResult
from app.services import filters, sourcing_engine

log = logging.getLogger("bidportal.scanner")

MODES = ("live", "mock", "offline")
MAX_ENRICH_PER_SCAN = 25


class SamLike(Protocol):
    is_mock: bool
    calls_made: int

    def search_recent(self, posted_from: date, posted_to: date): ...
    def fetch_description(self, notice_id: str, description_url: str) -> str: ...
    def download_attachments(self, notice_id: str, links: list[str]) -> list[dict[str, Any]]: ...


class UsaLike(Protocol):
    is_mock: bool
    calls_made: int

    def benchmarks_for(self, naics: str, psc: str, office_code: str = "", state: str = "",
                       max_results: int = 5) -> list[AwardBenchmark]: ...


def row_to_opportunity(row: sqlite3.Row) -> OpportunityIn:
    """Rebuild the validated input model from a stored row."""
    return OpportunityIn(
        notice_id=row["notice_id"],
        solicitation_number=row["solicitation_number"],
        title=row["title"],
        agency=row["agency"],
        sub_agency=row["sub_agency"],
        office=row["office"],
        office_code=row["office_code"],
        naics=row["naics"],
        psc=row["psc"],
        set_aside_code=row["set_aside_code"],
        set_aside_desc=row["set_aside_desc"],
        notice_type=row["notice_type"],
        ptype=row["ptype"],
        posted_date=row["posted_date"],
        response_deadline=row["response_deadline"],
        pop_city=row["pop_city"],
        pop_state=row["pop_state"],
        pop_zip=row["pop_zip"],
        description_url=row["description_url"],
        description_text=row["description_text"],
        resource_links=json.loads(row["resource_links_json"] or "[]"),
        contacts=[Contact(**c) for c in json.loads(row["contacts_json"] or "[]")],
        ui_link=row["ui_link"],
        is_mock=bool(row["is_mock"]),
    )


def full_text(row: sqlite3.Row) -> str:
    return "\n".join(t for t in (row["description_text"], row["attachment_text"]) if t)


class Scanner:
    def __init__(
        self,
        settings: Optional[Settings] = None,
        mode: str = "live",
        db_path: Optional[Path] = None,
        sam: Optional[SamLike] = None,
        usa: Optional[UsaLike] = None,
        enrich: bool = True,
    ):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.settings = settings or get_settings()
        self.mode = mode
        self.db_path = db_path
        self.enrich = enrich
        if sam is not None:
            self.sam = sam
        elif mode == "live":
            self.sam = SamClient(self.settings, db_path=db_path)
        else:
            self.sam = MockSamClient(self.settings)
        if usa is not None:
            self.usa = usa
        elif mode == "offline":
            self.usa = MockUsaSpendingClient(self.settings)
        else:
            self.usa = UsaSpendingClient(self.settings, db_path=db_path)
        self._usa_fallback = MockUsaSpendingClient(self.settings)

    # ------------------------------------------------------------------
    def run(self, days: Optional[int] = None) -> ScanResult:
        result = ScanResult(mode=self.mode, started_at=datetime.now(timezone.utc))
        lookback = days or self.settings.sam_lookback_days
        posted_to = date.today()
        posted_from = posted_to - timedelta(days=lookback)
        try:
            with get_conn(self.db_path) as conn:
                self._ingest(conn, posted_from, posted_to, result)
                self._fetch_descriptions(conn, result)
                self._analyze_and_enrich(conn, result)
        finally:
            result.sam_calls = getattr(self.sam, "calls_made", 0)
            result.usaspending_calls = getattr(self.usa, "calls_made", 0)
            result.finished_at = datetime.now(timezone.utc)
            with get_conn(self.db_path) as conn:
                repo.save_scan_run(conn, result)
        log.info("scan finished: %s", result.model_dump(exclude={"errors"}))
        return result

    # ---- 1. search + dedup + filter -----------------------------------
    def _ingest(self, conn: sqlite3.Connection, posted_from: date, posted_to: date, result: ScanResult) -> None:
        try:
            for record in self.sam.search_recent(posted_from, posted_to):
                result.fetched += 1
                try:
                    self._ingest_one(conn, record, result)
                except (ValueError, KeyError) as exc:
                    result.errors.append(f"Skipped malformed notice: {redact(str(exc))[:200]}")
        except QuotaExceeded as exc:
            result.errors.append(str(exc))
        except (ApiError, httpx.HTTPError) as exc:
            result.errors.append(f"SAM.gov search failed: {redact(str(exc))[:300]}")

    def _ingest_one(self, conn: sqlite3.Connection, record: dict[str, Any], result: ScanResult) -> None:
        opp = normalize_notice(record, is_mock=self.sam.is_mock)
        if repo.notice_seen(conn, opp.notice_id):
            result.duplicates += 1
            return
        if not filters.agency_matches(opp, self.settings):
            repo.mark_seen(conn, opp.notice_id, opp.solicitation_number, passed=False)
            return
        existing = repo.find_by_solicitation(conn, opp.solicitation_number)
        if existing is not None:
            repo.apply_amendment(conn, existing["id"], opp)
            repo.mark_seen(conn, opp.notice_id, opp.solicitation_number, passed=True)
            result.amendments += 1
            return
        if repo.solicitation_filtered_out(conn, opp.solicitation_number):
            repo.mark_seen(conn, opp.notice_id, opp.solicitation_number, passed=False)
            return
        verdict = filters.evaluate(opp, self.settings, extra_text=opp.description_text)
        repo.mark_seen(conn, opp.notice_id, opp.solicitation_number, passed=verdict.passed)
        if verdict.passed:
            repo.insert_opportunity(conn, opp, verdict.score, verdict.terms)
            result.new += 1
            result.filtered_in += 1

    # ---- 2. descriptions (quota-limited) --------------------------------
    def _fetch_descriptions(self, conn: sqlite3.Connection, result: ScanResult) -> None:
        budget = self.settings.sam_max_desc_fetch
        if budget <= 0:
            return
        rows = [r for r in repo.opportunities_needing_description(conn, budget * 4)
                if bool(r["is_mock"]) == self.sam.is_mock][:budget]
        for row in rows:
            try:
                text = self.sam.fetch_description(row["notice_id"], row["description_url"])
                attachments: list[dict[str, Any]] = []
                if self.settings.sam_download_attachments:
                    links = json.loads(row["resource_links_json"] or "[]")
                    attachments = self.sam.download_attachments(row["notice_id"], links)
                attach_text = "\n\n".join(a.get("text", "") for a in attachments if a.get("text"))
                stored = [{k: v for k, v in a.items() if k != "text"} for a in attachments]
                repo.save_description(conn, row["id"], text, stored, attach_text[:200_000])
                result.descriptions_fetched += 1
            except QuotaExceeded as exc:
                result.errors.append(str(exc))
                break
            except (ApiError, httpx.HTTPError) as exc:
                result.errors.append(f"Description for {row['notice_id']} failed: {redact(str(exc))[:200]}")

    # ---- 3. sourcing analysis + USAspending -----------------------------
    def _analyze_and_enrich(self, conn: sqlite3.Connection, result: ScanResult) -> None:
        rows = conn.execute(
            """
            SELECT * FROM opportunities
            WHERE (analysis_json IS NULL OR enriched_at IS NULL OR updated_at > enriched_at)
              AND status NOT IN ('Won', 'Lost')
            ORDER BY relevance_score DESC
            """
        ).fetchall()
        enriched = 0
        for row in rows:
            opp = row_to_opportunity(row)
            text = full_text(row)
            verdict = filters.evaluate(opp, self.settings, extra_text=text)
            score, terms = (verdict.score, verdict.terms) if verdict.score else (row["relevance_score"],
                                                                                 row["matched_terms"].split(", "))

            benchmarks = repo.get_benchmarks(conn, row["id"])
            if self.enrich and row["enriched_at"] is None and enriched < MAX_ENRICH_PER_SCAN:
                fetched = self._benchmarks(opp, result)
                if fetched is not None:
                    benchmarks = fetched
                    repo.replace_benchmarks(conn, row["id"], benchmarks)
                    enriched += 1
                    result.enriched += 1

            estimate = repo.quotes_total(conn, row["id"])
            if estimate is None:
                estimate = repo.summarize_benchmarks(benchmarks).median_amount
            analysis = sourcing_engine.analyze(opp, text, self.settings, estimated_value=estimate)
            repo.save_analysis(conn, row["id"], analysis, score, [t for t in terms if t], estimate)
            # save_analysis bumps updated_at; keep enriched_at in step so the row is
            # not picked up again until something actually changes.
            conn.execute(
                "UPDATE opportunities SET enriched_at = updated_at WHERE id = ? AND enriched_at IS NOT NULL",
                (row["id"],),
            )

    def _benchmarks(self, opp: OpportunityIn, result: ScanResult) -> Optional[list[AwardBenchmark]]:
        if not (opp.naics or opp.psc):
            return []
        try:
            return self.usa.benchmarks_for(opp.naics, opp.psc, opp.office_code, opp.pop_state)
        except (ApiError, httpx.HTTPError, ValueError) as exc:
            message = f"USAspending lookup for {opp.notice_id} failed: {redact(str(exc))[:200]}"
            if self.mode == "mock":
                result.errors.append(message + " (used sample award history instead)")
                return self._usa_fallback.benchmarks_for(opp.naics, opp.psc, opp.office_code, opp.pop_state)
            result.errors.append(message)
            return None


def run_scan(
    mode: str = "live",
    days: Optional[int] = None,
    enrich: bool = True,
    settings: Optional[Settings] = None,
    db_path: Optional[Path] = None,
) -> ScanResult:
    return Scanner(settings=settings, mode=mode, db_path=db_path, enrich=enrich).run(days=days)
