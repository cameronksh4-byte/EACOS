import pytest

from backend.app.services.reconciliation import (ReconciliationError, normalize_invoice_number, parse_field_csv,
                                                 parse_sov_csv, reconcile, reconcile_csv, result_to_csv)

from .conftest import SAMPLES

SOV = """item_no,description,scheduled_value,work_completed_previous,work_completed_this_period,materials_presently_stored,retainage_pct
1,Mobilization,10000,5000,0,0,10
2,Modules,100000,40000,40000,0,10
3,Inverters,50000,0,10000,20000,5
4,Closeout,5000,0,0,0,10
"""
FIELD = """item_no,field_verified_pct,vendor,invoice_number,invoice_date,invoice_amount
1,50,,,,
2,60,SunSource,SS-1,2026-10-01,30000
3,30,Delta,D-9,2026-10-05,12000
"""


def by_item(res):
    return {ln["item_no"]: ln for ln in res["lines"]}


def test_variance_math_and_front_loading():
    res = reconcile_csv(SOV, FIELD, threshold_pct=10)
    lines = by_item(res)
    # item 1: billed 50% vs verified 50% -> no flag
    assert lines["1"]["billed_pct"] == 50.0 and lines["1"]["variance_pct_points"] == 0.0
    assert lines["1"]["flags"] == []
    # item 2: billed 80,000 = 80% vs 60% verified -> 20 points, $20,000 ahead
    assert lines["2"]["billed_to_date"] == 80000.0
    assert lines["2"]["variance_pct_points"] == 20.0
    assert lines["2"]["variance_amount"] == 20000.0
    assert "FRONT_LOADED" in lines["2"]["flags"]
    # item 3: billed 30,000 (incl. 20,000 stored) = 60% vs 30%; stored 20,000 > invoiced 12,000
    assert lines["3"]["billed_pct"] == 60.0
    assert {"FRONT_LOADED", "STORED_EXCEEDS_INVOICES"} <= set(lines["3"]["flags"])
    assert lines["3"]["retainage"] == 1500.0  # 5% of 30,000
    # item 4: nothing billed, no field data -> no NOT_VERIFIED flag
    assert lines["4"]["flags"] == []


def test_summary_totals():
    s = reconcile_csv(SOV, FIELD)["summary"]
    assert s["contract_sum"] == 165000.0
    assert s["billed_to_date"] == 115000.0
    assert s["field_verified_value"] == 5000.0 + 60000.0 + 15000.0
    assert s["net_variance"] == 115000.0 - 80000.0
    assert s["front_loaded_amount"] == 20000.0 + 15000.0
    # withholding = front-loaded 35,000 + unsupported stored materials 8,000
    assert s["recommended_withholding"] == 43000.0


def test_threshold_boundary_is_strictly_greater():
    sov = "item_no,description,scheduled_value,work_completed_previous,work_completed_this_period\n1,A,1000,0,600\n"
    field = "item_no,field_verified_pct\n1,50\n"
    assert reconcile_csv(sov, field, threshold_pct=10)["lines"][0]["flags"] == []  # exactly 10 points
    assert "FRONT_LOADED" in reconcile_csv(sov, field, threshold_pct=9.99)["lines"][0]["flags"]


def test_duplicate_invoices_detected():
    field = """item_no,field_verified_pct,vendor,invoice_number,invoice_date,invoice_amount
2,80,RGV Electrical Wholesale LLC,INV-000873,2026-10-28,14250
2,,RGV Electrical Wholesale,873,2026-10-30,14250
3,60,Delta,D-1,2026-10-01,5000
3,,Delta,D-2,2026-10-03,5000
"""
    res = reconcile_csv(SOV, field)
    codes = [f["code"] for f in res["flags"]]
    assert "DUPLICATE_INVOICE" in codes            # same vendor + normalized number
    assert "POSSIBLE_DUPLICATE_AMOUNT" in codes    # same vendor + amount, different numbers
    assert "DUPLICATE_INVOICE" in by_item(res)["2"]["flags"]


def test_same_amount_far_apart_is_not_flagged():
    field = """item_no,field_verified_pct,vendor,invoice_number,invoice_date,invoice_amount
3,60,Delta,D-1,2026-01-01,5000
3,,Delta,D-2,2026-06-01,5000
"""
    codes = [f["code"] for f in reconcile_csv(SOV, field)["flags"]]
    assert "POSSIBLE_DUPLICATE_AMOUNT" not in codes


def test_unverified_and_unknown_items():
    field = "item_no,field_verified_pct\n9,40\n"
    res = reconcile_csv(SOV, field)
    codes = [f["code"] for f in res["flags"]]
    assert "NOT_VERIFIED" in codes and "UNKNOWN_ITEM" in codes


def test_invoice_number_normalization():
    assert normalize_invoice_number("INV-000873") == normalize_invoice_number("873") == "873"
    assert normalize_invoice_number("GCR-2291") == "GCR2291"


def test_header_aliases_and_money_formats():
    sov = 'Item,Description of Work,Scheduled Value,From Previous Application,This Period,Materials Stored\n1,A,"$1,000.00",$500,0,0\n'
    rows = parse_sov_csv(sov)
    res = reconcile(rows, parse_field_csv("item,field verified %\n1,50%\n"))
    assert res["lines"][0]["billed_pct"] == 50.0


def test_missing_columns_raise():
    with pytest.raises(ReconciliationError):
        parse_sov_csv("item_no,description\n1,A\n")


def test_sample_dataset_flags_expected_problems():
    res = reconcile_csv((SAMPLES / "sample_pay_app_g703.csv").read_text(), (SAMPLES / "sample_field_verification_invoices.csv").read_text())
    lines = by_item(res)
    assert "FRONT_LOADED" in lines["4"]["flags"]            # modules billed 80% vs 55%
    assert "POSSIBLE_DUPLICATE" in lines["4"]["flags"] and "DUPLICATE_INVOICE" not in lines["4"]["flags"]
    assert {"FRONT_LOADED", "STORED_EXCEEDS_INVOICES"} <= set(lines["5"]["flags"])
    assert "DUPLICATE_INVOICE" in lines["3"]["flags"]       # GCR-2291 billed twice
    assert "DUPLICATE_INVOICE" in lines["6"]["flags"]       # INV-000873 vs 873
    assert lines["2"]["flags"] == []
    csv_text = result_to_csv(res)
    assert "FRONT_LOADED" in csv_text and "Summary" in csv_text
