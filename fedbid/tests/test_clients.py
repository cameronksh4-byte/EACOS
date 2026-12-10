"""Live-client behaviour against fake transports (no network)."""
from datetime import date

import httpx
import pytest

from app import repository as repo
from app.clients.http import QuotaExceeded, redact
from app.clients.mock_data import mock_notices
from app.clients.sam_client import SamClient, normalize_notice
from app.clients.usaspending_client import UsaSpendingClient
from app.db import get_conn
from app.services.scanner import Scanner


def _sam_handler(log):
    def handler(request: httpx.Request) -> httpx.Response:
        log.append(request)
        if "noticedesc" in request.url.path:
            return httpx.Response(200, json={"description": "<p>CLIN 0001 MERV 8 filter QTY 24 EA</p>"})
        return httpx.Response(200, json={"totalRecords": 2, "opportunitiesData": mock_notices()[:2]})
    return handler


def test_sam_search_is_cached_and_counted(keyed_settings):
    calls = []
    client = SamClient(keyed_settings, http=httpx.Client(transport=httpx.MockTransport(_sam_handler(calls))),
                       sleep=lambda s: None)
    first = list(client.search_recent(date(2026, 1, 1), date(2026, 1, 2)))
    second = list(client.search_recent(date(2026, 1, 1), date(2026, 1, 2)))
    assert len(first) == len(second) == 2
    assert len(calls) == 1                       # second search came from cache/
    assert calls[0].url.params["api_key"] == keyed_settings.sam_api_key
    assert calls[0].url.params["ptype"] == "r,k,o"
    with get_conn() as conn:
        assert repo.get_usage(conn, "sam") == 1
    # The key must never be written to the cache.
    for path in keyed_settings.cache_dir.rglob("*.json"):
        assert keyed_settings.sam_api_key not in path.read_text()


def test_sam_description_fetched_once(keyed_settings):
    calls = []
    client = SamClient(keyed_settings, http=httpx.Client(transport=httpx.MockTransport(_sam_handler(calls))),
                       sleep=lambda s: None)
    url = "https://api.sam.gov/prod/opportunities/v1/noticedesc?noticeid=ABC"
    assert "MERV 8" in client.fetch_description("ABC", url)
    assert "MERV 8" in client.fetch_description("ABC", url)
    assert len(calls) == 1


def test_sam_daily_budget_enforced(keyed_settings):
    calls = []
    client = SamClient(keyed_settings, http=httpx.Client(transport=httpx.MockTransport(_sam_handler(calls))),
                       sleep=lambda s: None)
    for i in range(keyed_settings.sam_daily_call_limit):
        client.fetch_description(f"N{i}", "")
    with pytest.raises(QuotaExceeded):
        client.fetch_description("one-too-many", "")
    assert len(calls) == keyed_settings.sam_daily_call_limit


def test_sam_429_stops_for_the_day(keyed_settings):
    client = SamClient(keyed_settings, http=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(429, text="slow down"))), sleep=lambda s: None)
    with pytest.raises(QuotaExceeded):
        client.fetch_description("X", "")
    assert client.remaining_quota() == 0


def test_live_scan_only_fetches_descriptions_for_filtered_notices(keyed_settings):
    calls = []
    sam = SamClient(keyed_settings.model_copy(update={"sam_daily_call_limit": 50}),
                    http=httpx.Client(transport=httpx.MockTransport(_sam_handler(calls))), sleep=lambda s: None)
    sam_records = mock_notices()

    def handler(request):
        calls.append(request)
        if "noticedesc" in request.url.path:
            return httpx.Response(200, json={"description": "QTY 10 EA"})
        return httpx.Response(200, json={"totalRecords": len(sam_records), "opportunitiesData": sam_records})

    sam.http = httpx.Client(transport=httpx.MockTransport(handler))
    from app.clients.mock_data import MockUsaSpendingClient
    result = Scanner(keyed_settings, mode="live", sam=sam, usa=MockUsaSpendingClient(keyed_settings)).run()
    desc_calls = [c for c in calls if "noticedesc" in c.url.path]
    assert result.new >= 5
    assert len(desc_calls) <= keyed_settings.sam_max_desc_fetch
    fetched_ids = {c.url.params.get("noticeid") for c in desc_calls}
    assert "MOCK-0007" not in fetched_ids and "MOCK-0008" not in fetched_ids  # filtered-out services


def test_redact_hides_keys():
    assert "SECRET" not in redact("GET https://x/y?api_key=SECRET&limit=1")


def test_normalize_notice_reads_office_and_setaside():
    opp = normalize_notice(mock_notices()[0])
    assert opp.office_code == "36C257"
    assert opp.set_aside_code == "SDVOSBC"
    assert opp.pop_state == "TX"


def _usa_record(award_id, amount, state="TX", naics="423730", psc="4130", desc="FILTERS QTY 100 EA"):
    return {"Award ID": award_id, "Recipient Name": f"VENDOR {award_id}", "Award Amount": amount,
            "Start Date": "2025-05-01", "Awarding Sub Agency": "Veterans Affairs", "Description": desc,
            "NAICS": {"code": naics}, "PSC": {"code": psc}, "Place of Performance State Code": state,
            "Place of Performance Zip5": "78550", "generated_internal_id": f"CONT_AWD_{award_id}"}


def test_usaspending_backoff_payload_and_ranking(settings):
    sleeps, requests = [], []
    responses = iter([httpx.Response(503, text="busy")] + [httpx.Response(200, json={"results": [
        _usa_record("36C24225P0001", 9000, state="OK"),
        _usa_record("36C25725P0002", 12000),           # same office as the notice
        _usa_record("36C26325P0003", 0),               # zero-dollar mod: ignored
    ]})] * 5)

    def handler(request):
        requests.append(request)
        return next(responses)

    client = UsaSpendingClient(settings, http=httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleeps.append)
    bench = client.benchmarks_for("423730", "4130", office_code="36C257", state="TX")
    assert sleeps and max(sleeps) >= 1.5            # backed off after the 503
    body = requests[0].read().decode()
    assert '"naics_codes":["423730"]' in body.replace(" ", "")
    assert '"psc_codes":["4130"]' in body.replace(" ", "")
    assert "Department of Veterans Affairs" in body
    assert [b.award_id for b in bench][0] == "36C25725P0002"
    assert all(b.award_amount > 0 for b in bench)
    assert bench[0].est_unit_price == 120.0
    assert bench[0].url.startswith("https://www.usaspending.gov/award/")
