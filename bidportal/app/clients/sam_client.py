"""SAM.gov Get Opportunities Public API (v2) client.

Quota protection (personal keys are limited to roughly 10 calls/day without a
SAM role, 1,000/day with one):

* Every real network attempt is counted in the ``api_usage`` table and the
  client refuses to call once ``SAM_DAILY_CALL_LIMIT`` is reached for the UTC day.
* Search pages are cached on disk for ``SAM_SEARCH_CACHE_HOURS``; description
  and attachment downloads are cached forever (they never change per notice).
* An HTTP 429 marks the day's quota as exhausted instead of retrying.
* The caller (scanner) dedupes by ``noticeId`` / ``solicitationNumber`` and only
  asks for descriptions/attachments of notices that pass the local filter.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date
from email.message import Message
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlparse

import httpx

from app import repository as repo
from app.clients.http import (
    ApiError,
    JsonCache,
    QuotaExceeded,
    make_client,
    redact,
    request_with_backoff,
)
from app.config import Settings
from app.db import get_conn
from app.schemas import Contact, OpportunityIn
from app.textutil import extract_text_from_bytes, html_to_text

log = logging.getLogger(__name__)

SERVICE = "sam"

PTYPE_BY_TYPE = {
    "justification": "u",
    "presolicitation": "p",
    "award notice": "a",
    "sources sought": "r",
    "special notice": "s",
    "solicitation": "o",
    "sale of surplus property": "g",
    "combined synopsis/solicitation": "k",
    "intent to bundle requirements (dod-funded)": "i",
}

OFFICE_CODE_RE = re.compile(r"\(([0-9A-Z]{6})\)\s*$")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return str(value.get("name") or value.get("code") or "")
    return str(value).strip()


def _code(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("code") or "")
    return _text(value)


def normalize_notice(record: dict[str, Any], is_mock: bool = False) -> OpportunityIn:
    """Convert one ``opportunitiesData`` record into an ``OpportunityIn``."""
    path_names = [p.strip() for p in (record.get("fullParentPathName") or "").split(".") if p.strip()]
    path_codes = [p.strip() for p in (record.get("fullParentPathCode") or "").split(".") if p.strip()]
    agency = record.get("department") or (path_names[0] if path_names else "")
    sub_agency = record.get("subTier") or record.get("subtier") or (path_names[1] if len(path_names) > 1 else "")
    office = record.get("office") or (path_names[-1] if len(path_names) > 2 else "")

    office_code = ""
    match = OFFICE_CODE_RE.search(office or "")
    if match:
        office_code = match.group(1)
    elif len(path_codes) > 2:
        office_code = path_codes[-1]

    notice_type = _text(record.get("type") or record.get("baseType"))
    ptype = PTYPE_BY_TYPE.get(notice_type.lower(), "")

    naics = _text(record.get("naicsCode"))
    if not naics and record.get("naicsCodes"):
        naics = _text(record["naicsCodes"][0])

    pop = record.get("placeOfPerformance") or {}
    office_addr = record.get("officeAddress") or {}

    description = record.get("description") or ""
    desc_url = description if str(description).startswith("http") else ""
    desc_text = "" if desc_url else html_to_text(str(description))

    contacts = [
        Contact(
            name=_text(c.get("fullName")),
            email=_text(c.get("email")),
            phone=_text(c.get("phone")),
            type=_text(c.get("type")),
        )
        for c in (record.get("pointOfContact") or [])
        if isinstance(c, dict)
    ]

    posted = _text(record.get("postedDate"))[:10] or None
    deadline = _text(record.get("responseDeadLine")) or None

    return OpportunityIn(
        notice_id=str(record["noticeId"]),
        solicitation_number=_text(record.get("solicitationNumber")) or None,
        title=_text(record.get("title")) or "(untitled notice)",
        agency=_text(agency),
        sub_agency=_text(sub_agency),
        office=_text(office),
        office_code=office_code,
        naics=naics,
        psc=_text(record.get("classificationCode")),
        set_aside_code=_text(record.get("typeOfSetAside")),
        set_aside_desc=_text(record.get("typeOfSetAsideDescription")),
        notice_type=notice_type,
        ptype=ptype,
        posted_date=posted,
        response_deadline=deadline,
        pop_city=_text((pop.get("city") if isinstance(pop, dict) else "") or office_addr.get("city")),
        pop_state=_code((pop.get("state") if isinstance(pop, dict) else "") or office_addr.get("state")),
        pop_zip=_text((pop.get("zip") if isinstance(pop, dict) else "") or office_addr.get("zipcode"))[:5],
        description_url=desc_url,
        description_text=desc_text,
        resource_links=[str(u) for u in (record.get("resourceLinks") or []) if u],
        contacts=contacts,
        ui_link=_text(record.get("uiLink")),
        is_mock=is_mock,
        raw=record,
    )


class SamClient:
    """Live SAM.gov client with quota accounting and caching."""

    is_mock = False

    def __init__(
        self,
        settings: Settings,
        http: Optional[httpx.Client] = None,
        db_path: Optional[Path] = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not settings.has_sam_key:
            raise ApiError(
                "SAM_API_KEY is not set. Add it to .env, or run the scanner with --mock "
                "while your key activates."
            )
        self.settings = settings
        self.http = http or make_client()
        self.db_path = db_path
        self.sleep = sleep
        self.search_cache = JsonCache(settings.cache_dir, "sam_search")
        self.desc_cache = JsonCache(settings.cache_dir, "sam_desc")
        self.attach_dir = settings.cache_dir / "attachments"
        self.calls_made = 0

    # ---- quota -----------------------------------------------------------
    def remaining_quota(self) -> int:
        with get_conn(self.db_path) as conn:
            used = repo.get_usage(conn, SERVICE)
        return max(0, self.settings.sam_daily_call_limit - used)

    def _count_call(self) -> None:
        with get_conn(self.db_path) as conn:
            used = repo.get_usage(conn, SERVICE)
            if used >= self.settings.sam_daily_call_limit:
                raise QuotaExceeded(
                    f"SAM.gov daily budget reached ({used}/{self.settings.sam_daily_call_limit} calls today, UTC). "
                    "Raise SAM_DAILY_CALL_LIMIT only if your key allows more."
                )
            repo.incr_usage(conn, SERVICE)
        self.calls_made += 1

    def _get(self, url: str, params: dict[str, Any]) -> httpx.Response:
        params = {**params, "api_key": self.settings.sam_api_key}
        response = request_with_backoff(
            self.http, "GET", url, params=params, retry_on_429=False,
            max_retries=2, sleep=self.sleep, on_attempt=self._count_call,
        )
        if response.status_code == 429:
            with get_conn(self.db_path) as conn:
                repo.exhaust_usage(conn, SERVICE, self.settings.sam_daily_call_limit)
            raise QuotaExceeded("SAM.gov returned HTTP 429 (rate limit). No more SAM calls today.", 429)
        return response

    # ---- search ----------------------------------------------------------
    def search_page(
        self,
        posted_from: date,
        posted_to: date,
        ptypes: list[str],
        agency: Optional[str],
        set_aside: Optional[str],
        offset: int,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "postedFrom": posted_from.strftime("%m/%d/%Y"),
            "postedTo": posted_to.strftime("%m/%d/%Y"),
            "limit": self.settings.sam_page_limit,
            "offset": offset,
        }
        if ptypes:
            params["ptype"] = ",".join(ptypes)
        if agency:
            params[self.settings.sam_agency_param] = agency
        if set_aside:
            params["typeOfSetAside"] = set_aside

        key = JsonCache.make_key("search", self.settings.sam_base_url, params)
        cached = self.search_cache.get(key, self.settings.sam_search_cache_hours)
        if cached is not None:
            log.info("SAM search served from cache (%s)", params)
            return cached

        response = self._get(self.settings.sam_base_url, params)
        if response.status_code != 200:
            raise ApiError(
                f"SAM.gov search failed: HTTP {response.status_code}: {response.text[:400]}",
                response.status_code,
            )
        data = response.json()
        self.search_cache.set(key, data)
        return data

    def query_plan(self) -> list[dict[str, Any]]:
        """Build the list of searches for one scan (fewest calls possible)."""
        ptype_groups = [[p] for p in self.settings.sam_ptypes] if self.settings.sam_split_ptypes else [self.settings.sam_ptypes]
        agencies: list[Optional[str]] = list(self.settings.sam_agencies) or [None]
        plans: list[dict[str, Any]] = []
        for agency in agencies:
            if self.settings.sam_set_asides:
                for set_aside in self.settings.sam_set_asides:
                    for group in ptype_groups:
                        plans.append({"agency": agency, "set_aside": set_aside, "ptypes": group})
                # Open-market sources sought are still worth seeing.
                if "r" in self.settings.sam_ptypes:
                    plans.append({"agency": agency, "set_aside": None, "ptypes": ["r"]})
            else:
                for group in ptype_groups:
                    plans.append({"agency": agency, "set_aside": None, "ptypes": group})
        return plans

    def search_recent(self, posted_from: date, posted_to: date) -> Iterable[dict[str, Any]]:
        """Yield raw notice records for the configured query plan, paging as needed."""
        for plan in self.query_plan():
            offset = 0
            for _page in range(self.settings.sam_max_pages):
                data = self.search_page(posted_from, posted_to, plan["ptypes"], plan["agency"], plan["set_aside"], offset)
                records = data.get("opportunitiesData") or []
                yield from records
                total = int(data.get("totalRecords") or 0)
                offset += self.settings.sam_page_limit
                if not records or offset >= total:
                    break

    # ---- description & attachments ----------------------------------------
    def fetch_description(self, notice_id: str, description_url: str) -> str:
        key = JsonCache.make_key("desc", notice_id)
        cached = self.desc_cache.get(key, None)
        if cached is not None:
            return cached.get("text", "")
        url = description_url or f"{self.settings.sam_desc_url}?noticeid={notice_id}"
        response = self._get(url, {})
        if response.status_code == 404:
            text = ""
        elif response.status_code != 200:
            raise ApiError(
                f"Description fetch for {notice_id} failed: HTTP {response.status_code}: {response.text[:200]}",
                response.status_code,
            )
        else:
            text = self._parse_description(response)
        self.desc_cache.set(key, {"text": text})
        return text

    @staticmethod
    def _parse_description(response: httpx.Response) -> str:
        body = response.text
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError):
            return html_to_text(body)
        if isinstance(data, dict):
            raw = data.get("description") or data.get("Description") or ""
            if isinstance(raw, str) and raw.lower().startswith("description not found"):
                return ""
            return html_to_text(str(raw))
        return html_to_text(str(data))

    def download_attachments(self, notice_id: str, links: list[str]) -> list[dict[str, Any]]:
        """Download up to N attachments for a notice; returns metadata + extracted text."""
        results: list[dict[str, Any]] = []
        folder = self.attach_dir / re.sub(r"[^A-Za-z0-9_-]", "_", notice_id)
        folder.mkdir(parents=True, exist_ok=True)
        max_bytes = int(self.settings.sam_max_attachment_mb * 1024 * 1024)
        for index, link in enumerate(links[: self.settings.sam_max_attachments_per_notice]):
            marker = folder / f"{index}.meta.json"
            if marker.exists():
                results.append(json.loads(marker.read_text(encoding="utf-8")))
                continue
            host = urlparse(link).netloc.lower()
            try:
                if host == "api.sam.gov":
                    self._count_call()
                    params = {"api_key": self.settings.sam_api_key}
                else:
                    params = {}
                with self.http.stream("GET", link, params=params) as response:
                    if response.status_code != 200:
                        raise ApiError(f"HTTP {response.status_code}", response.status_code)
                    name = _filename_from_headers(response.headers, f"attachment_{index}")
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise ApiError(f"{name} is larger than {self.settings.sam_max_attachment_mb} MB; skipped")
                        chunks.append(chunk)
                data = b"".join(chunks)
                safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120]
                (folder / safe_name).write_bytes(data)
                meta = {
                    "name": safe_name,
                    "url": redact(link),
                    "bytes": len(data),
                    "path": str(folder / safe_name),
                    "text": extract_text_from_bytes(safe_name, data),
                }
            except QuotaExceeded:
                raise
            except (ApiError, httpx.HTTPError, OSError) as exc:
                meta = {"name": f"attachment_{index}", "url": redact(link), "error": redact(str(exc)), "text": ""}
            marker.write_text(json.dumps(meta), encoding="utf-8")
            results.append(meta)
        return results


def _filename_from_headers(headers: httpx.Headers, fallback: str) -> str:
    disposition = headers.get("content-disposition", "")
    if disposition:
        msg = Message()
        msg["content-disposition"] = disposition
        name = msg.get_filename()
        if name:
            return name
    return fallback
