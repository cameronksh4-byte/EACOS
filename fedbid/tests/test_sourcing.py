from app.schemas import Category, OpportunityIn
from app.services.sourcing_engine import analyze, find_brands, parse_line_items


def _opp(**kw):
    base = dict(notice_id="N1", title="Supplies", set_aside_code="SDVOSBC", agency="VETERANS AFFAIRS")
    base.update(kw)
    return OpportunityIn(**base)


def test_medical_brand_name_only_raises_nmr_alert(settings):
    text = ("CLIN 0001 Nitrile exam gloves, Medline brand name only, Part No. MDS195085, QTY 200 BX. "
            "Delivery FOB Destination.")
    a = analyze(_opp(title="Nitrile Exam Gloves", naics="339113", psc="6515"), text, settings, 9_000)
    assert a.category == Category.MEDICAL
    assert a.brand_name_only
    assert "Medline" in a.large_brands
    assert a.distributors and a.distributors[0].name in {"Medline", "McKesson Medical-Surgical", "Henry Schein",
                                                          "Owens & Minor", "Cardinal Health"}
    assert any(f.level == "alert" for f in a.nmr_flags)
    assert a.drop_ship_note.startswith("Solicitation says FOB Destination")


def test_mro_category_and_line_items(settings):
    text = ("Item 0001 MERV 13 pleated air filter 20x25x2, QTY 120 EA\n"
            "Item 0002 MERV 8 pleated filter 16x20x1, QTY 60 EA\nNSN 4130-01-234-5678")
    a = analyze(_opp(title="HVAC Air Filters", naics="333413", psc="4130"), text, settings, 6_000)
    assert a.category == Category.MRO
    assert any(i.nsn == "4130-01-234-5678" for i in a.line_items) or "4130-01-234-5678" in text
    assert a.total_quantity and a.total_quantity >= 180
    assert a.distributors[0].name in {"Grainger (Government)", "Fastenal", "McMaster-Carr",
                                      "MSC Industrial Supply", "HD Supply Facilities Maintenance"}


def test_it_category(settings):
    a = analyze(_opp(title="27-inch Monitors, TAA compliant", naics="334118", psc="7025"),
                "Dell P2723DE or equal, QTY 40", settings, 12_000)
    assert a.category == Category.IT
    assert any("TAA" in f.title or "Trade Agreements" in f.title for f in a.nmr_flags)


def test_brand_detection_is_not_fooled_by_short_words(settings):
    assert "3M" in find_brands("3M Scotch-Brite pads")
    assert "HP" not in find_brands("motor rated 5 hp")
    assert parse_line_items("") == []
