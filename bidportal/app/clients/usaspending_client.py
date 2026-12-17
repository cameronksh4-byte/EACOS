"""USAspending.gov API v2 client for historical award benchmarks.

No API key is required. The client waits at least ``USASPENDING_MIN_INTERVAL``
seconds (default 1.5s) between requests, retries 429/5xx and network errors
with exponential backoff, and caches responses on disk for 24 hours.

Matching strategy for a new solicitation (stops once enough awards are found):

1. Same NAICS + same PSC, awarded by the VA, in the last N years
2. Same PSC only
3. Same NAICS only

Results are then ranked so awards from the **same VA contracting office** come
first. VA award numbers (PIIDs) start with the issuing office code, e.g.
``36C257...`` is Network Contract Office 17, which matches the office code in
the solicitation number. Awards performed in the same state rank next.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from app import repository as repo
from app.clients.http import ApiError, JsonCache, RateLimiter, make_client, request_with_backoff
from app.config import Settings
from app.db import get_conn
from app.schemas import AwardBenchmark

log = logging.getLogger(__name__)

SERVICE = "usaspending"
CONTRACT_AWARD_TYPES = ["A", "B", "C", "D"]  # BPA call, purchase order, delivery order, definitive contract
FIELDS = [
    "Award ID",
    "Recipient Name",
    "Award Amount",
    "Start Date",
    "Awarding Agency",
    "Awarding Sub Agency",
    "Description",
    "NAICS",
    "PSC",
    "Place of Performance State Code",
    "Place of Performance Zip5",
    "generated_internal_id",
]
AWARD_URL = "https://www.usaspending.gov/award/{}"

_QTY_PATTERNS = [
    re.compile(r"\b(?:QTY|QUANTITY)\s*[:#=]?\s*([\d,]{1,7})\b", re.IGNORECASE),
    re.compile(r"\b([\d,]{1,7})\s*(?:EA|EACH|BX|BOX(?:ES)?|CS|CASES?|PK|PACKS?|UNITS?|RL|ROLLS?)\b", re.IGNORECASE),
]


def parse_quantity(text: str) -> Optional[float]:
    """Pull a quantity out of an award description, if one is stated."""
    for pattern in _QTY_PATTERNS:
        match = pattern.search(text or "")
        if match:
            try:
                qty = float(match.group(1).replace(",", ""))
            except ValueError:
                continue
            if qty > 0:
                return qty
    return None


def _code(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("code") or "")
    return str(value or "")


class UsaSpendingClient:
    is_mock = False

    def __init__(
        self,
        settings: Settings,
        http: Optional[httpx.Client] = None,
        db_path: Optional[Path] = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.settings = settings
        self.http = http or make_client()
        self.db_path = db_path
        self.sleep = sleep
        self.limiter = RateLimiter(settings.usaspending_min_interval, sleep=sleep)
        self.cache = JsonCache(settings.cache_dir, "usaspending")
        self.calls_made = 0

    def _count(self) -> None:
        self.calls_made += 1
        with get_conn(self.db_path) as conn:
            repo.incr_usage(conn, SERVICE)

    def build_payload(
        self, naics: Optional[str], psc: Optional[str], limit: int = 50, today: Optional[date] = None
    ) -> dict[str, Any]:
        today = today or date.today()
        start = max(date(2007, 10, 1), today - timedelta(days=365 * self.settings.usaspending_years))
        filters: dict[str, Any] = {
            "award_type_codes": CONTRACT_AWARD_TYPES,
            "agencies": [{"type": "awarding", "tier": "toptier", "name": self.settings.usaspending_agency}],
            "time_period": [{"start_date": start.isoformat(), "end_date": today.isoformat()}],
        }
        if naics:
            filters["naics_codes"] = [naics]
        if psc:
            filters["psc_codes"] = [psc]
        return {
            "filters": filters,
            "fields": FIELDS,
            "sort": "Start Date",
            "order": "desc",
            "limit": limit,
            "page": 1,
            "subawards": False,
        }

    def search_awards(self, naics: Optional[str], psc: Optional[str], limit: int = 50) -> list[dict[str, Any]]:
        if not naics and not psc:
            return []
        payload = self.build_payload(naics, psc, limit)
        cache_key = JsonCache.make_key("awards", self.settings.usaspending_url, payload)
        cached = self.cache.get(cache_key, self.settings.usaspending_cache_hours)
        if cached is not None:
            return cached
        response = request_with_backoff(
            self.http, "POST", self.settings.usaspending_url, json_body=payload,
            limiter=self.limiter, sleep=self.sleep, on_attempt=self._count, base_delay=1.5,
        )
        if response.status_code != 200:
            raise ApiError(
                f"USAspending search failed: HTTP {response.status_code}: {response.text[:300]}",
                response.status_code,
            )
        results = response.json().get("results") or []
        self.cache.set(cache_key, results)
        return results

    def benchmarks_for(
        self,
        naics: str,
        psc: str,
        office_code: str = "",
        state: str = "",
        max_results: int = 5,
    ) -> list[AwardBenchmark]:
        """Return up to ``max_results`` relevant historical VA awards, best first."""
        collected: dict[str, tuple[dict[str, Any], str]] = {}
        steps = []
        if naics and psc:
            steps.append((naics, psc, "NAICS + PSC"))
        if psc:
            steps.append((None, psc, "PSC"))
        if naics:
            steps.append((naics, None, "NAICS"))

        for step_naics, step_psc, label in steps:
            for record in self.search_awards(step_naics, step_psc):
                key = record.get("generated_internal_id") or record.get("Award ID")
                amount = record.get("Award Amount")
                if not key or key in collected or not amount or float(amount) <= 0:
                    continue
                collected[key] = (record, label)
            if len(collected) >= max_results:
                break

        ranked = sorted(
            collected.items(),
            key=lambda item: (
                -self._rank(item[1][0], naics, psc, office_code, state),
                -(_date_ord(item[1][0].get("Start Date"))),
            ),
        )
        return [self._to_benchmark(key, rec, label, naics, psc, office_code, state) for key, (rec, label) in ranked[:max_results]]

    @staticmethod
    def _rank(record: dict[str, Any], naics: str, psc: str, office_code: str, state: str) -> int:
        score = 0
        if office_code and str(record.get("Award ID", "")).upper().startswith(office_code.upper()):
            score += 4
        if state and (record.get("Place of Performance State Code") or "").upper() == state.upper():
            score += 2
        if naics and _code(record.get("NAICS")) == naics:
            score += 1
        if psc and _code(record.get("PSC")).upper() == psc.upper():
            score += 1
        return score

    @staticmethod
    def _to_benchmark(
        key: str, record: dict[str, Any], label: str, naics: str, psc: str, office_code: str, state: str
    ) -> AwardBenchmark:
        award_id = str(record.get("Award ID") or "")
        basis = [label]
        if office_code and award_id.upper().startswith(office_code.upper()):
            basis.insert(0, f"same VA office {office_code}")
        elif state and (record.get("Place of Performance State Code") or "").upper() == state.upper():
            basis.insert(0, f"performed in {state}")
        description = str(record.get("Description") or "")
        amount = float(record["Award Amount"]) if record.get("Award Amount") is not None else None
        qty = parse_quantity(description)
        return AwardBenchmark(
            award_key=key,
            award_id=award_id,
            recipient_name=str(record.get("Recipient Name") or ""),
            award_amount=amount,
            start_date=record.get("Start Date"),
            awarding_sub_agency=str(record.get("Awarding Sub Agency") or ""),
            office_code=award_id[:6] if award_id.upper().startswith("36C") else "",
            naics=_code(record.get("NAICS")),
            psc=_code(record.get("PSC")),
            description=description[:500],
            pop_state=str(record.get("Place of Performance State Code") or ""),
            pop_zip=str(record.get("Place of Performance Zip5") or ""),
            match_basis=" · ".join(basis),
            est_quantity=qty,
            est_unit_price=round(amount / qty, 2) if (amount and qty) else None,
            url=AWARD_URL.format(record.get("generated_internal_id")) if record.get("generated_internal_id") else "",
        )


def _date_ord(value: Any) -> int:
    try:
        return date.fromisoformat(str(value)[:10]).toordinal()
    except (TypeError, ValueError):
        return 0
