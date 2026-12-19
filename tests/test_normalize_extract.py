from datetime import date

import pytest

from resolve.evidence import content_hash, verify_claim, verify_span, verify_value
from resolve.extract import extract
from resolve.normalize import (normalize_name, normalize_phone, normalize_tax_id,
                               parse_address, parse_date, parse_money)
from synth.generate import generate


@pytest.mark.parametrize("raw, expected", [
    ("ACME Plumbing & Heating, L.L.C.", "acme plumbing and heating"),
    ("Acme Plumbing and Heating LLC", "acme plumbing and heating"),
    ("The Harbor Ridge Roofing Co.", "harbor ridge roofing"),
    ("Company Store Inc", "company store"),          # only TRAILING suffixes are stripped
])
def test_names_with_different_formatting_normalize_equal(raw, expected):
    assert normalize_name(raw) == expected


def test_identifiers():
    assert normalize_tax_id("12-3456789") == "123456789"
    assert normalize_tax_id("12-345") is None                 # wrong length is rejected
    assert normalize_phone("+1 (217) 555-0134") == "2175550134"
    assert normalize_phone("555-0134") is None


def test_address_variants_normalize_equal_and_unit_is_dropped():
    a = parse_address("4821 Maple Street, Suite 210, Dayton, OH 45402-1234")
    b = parse_address("4821 MAPLE ST STE 210 DAYTON OH 45402")
    c = parse_address("4821 Maple St, #210, Dayton, OH 45402")
    assert a.norm == b.norm == c.norm == "4821 maple st dayton oh 45402"
    assert (a.street_num, a.zip, a.state) == ("4821", "45402", "oh")


@pytest.mark.parametrize("raw, expected", [
    ("$1,250,000", 1_250_000.0), ("$1.25M", 1_250_000.0), ("850K", 850_000.0),
    ("$1,198,400.12", 1_198_400.12),
])
def test_money(raw, expected):
    assert parse_money(raw) == pytest.approx(expected)


def test_money_rejects_text_it_does_not_understand():
    assert parse_money("about a million") is None


def test_dates_in_three_formats_are_the_same_day():
    assert (parse_date("2011-03-15") == parse_date("03/15/2011")
            == parse_date("March 15, 2011") == date(2011, 3, 15))


APPLICATION = """SMALL BUSINESS LOAN APPLICATION
Business Name: Harbor Ridge Plumbing, LLC
EIN: 12-3456789
Phone: (937) 555-0134
Business Address: 4821 Maple Street, Suite 210, Dayton, OH 45402
Annual Revenue (FY2024): $1.25M
Date Established: 2011-03-15
Purpose of Loan: Working capital
"""


def test_extract_identity_fields_and_claims():
    mention, claims = extract("application", APPLICATION)
    assert mention.name_norm == "harbor ridge plumbing"
    assert mention.tax_id == "123456789"
    assert mention.phone == "9375550134"
    assert (mention.street_num, mention.zip) == ("4821", "45402")

    by_attribute = {c.attribute: c for c in claims}
    assert set(by_attribute) == {"legal_name", "address", "annual_revenue", "incorporation_date"}
    assert by_attribute["annual_revenue"].period == "FY2024"
    assert by_attribute["annual_revenue"].value_num == pytest.approx(1_250_000)
    assert by_attribute["incorporation_date"].value_norm == "2011-03-15"


def test_every_claim_points_at_the_exact_text_it_came_from():
    _, claims = extract("application", APPLICATION)
    for c in claims:
        assert APPLICATION[c.span_start:c.span_end] == c.quote
    revenue = next(c for c in claims if c.attribute == "annual_revenue")
    assert revenue.quote == "$1.25M"


def test_unknown_labels_and_unparseable_values_produce_no_claim():
    text = "SMALL BUSINESS LOAN APPLICATION\nBusiness Name: X Y Z\nAnnual Revenue (FY2024): lots\nNotes: we moved last year\n"
    _, claims = extract("application", text)
    assert [c.attribute for c in claims] == ["legal_name"]


def test_evidence_checks_catch_tampering():
    _, claims = extract("application", APPLICATION)
    revenue = next(c for c in claims if c.attribute == "annual_revenue")
    stored_hash = content_hash(APPLICATION)
    args = ("annual_revenue", revenue.value_norm, revenue.span_start, revenue.span_end, revenue.quote)

    assert verify_claim(APPLICATION, stored_hash, *args).verified

    edited = APPLICATION.replace("$1.25M", "$9.99M")          # document changed after ingestion
    check = verify_claim(edited, stored_hash, *args)
    assert not check.span_ok and not check.hash_ok and not check.verified

    # a quote that exists but does not say what the claim says
    assert verify_span(APPLICATION, revenue.span_start, revenue.span_end, "$1.25M")
    assert not verify_value("annual_revenue", "$1.25M", "9990000.00")


def test_span_and_value_invariants_hold_for_generated_documents():
    dataset = generate(150, seed=3, profile="hard")
    checked = 0
    for record in dataset.records:
        _, claims = extract(record["source_type"], record["raw_text"])
        for c in claims:
            assert record["raw_text"][c.span_start:c.span_end] == c.quote
            assert verify_value(c.attribute, c.quote, c.value_norm)
            checked += 1
    assert checked > 1000


# ---------------------------------------------------------------------------
# Layouts the source-specific label tables do not know. The documents below are
# invented for these tests; they follow layouts seen in the DEV fixtures only.
# ---------------------------------------------------------------------------
from resolve.extract import classify_label  # noqa: E402
from resolve.normalize import normalize_status  # noqa: E402


def test_unknown_labels_are_classified_by_their_words():
    assert classify_label("legal business name") == "name"
    assert classify_label("federal tax id ein") == "tax_id"
    assert classify_label("taxpayer identification number") == "tax_id"
    assert classify_label("primary phone") == "phone"
    assert classify_label("principal office address") == "address"
    assert classify_label("date of incorporation registration date") == "incorporation_date"
    assert classify_label("gross receipts or sales") == "annual_revenue"
    assert classify_label("status") == "business_status"


def test_labels_about_someone_else_are_not_the_business():
    for label in ("registered agent", "registered agent address", "mailing address",
                  "owner name", "dba", "former address", "plaintiff name", "fax phone",
                  "annual report status", "dissolution date", "gross rents", "projected revenue",
                  "email address", "bank name"):
        assert classify_label(label) is None, label


def test_a_statement_header_block_gives_name_and_address_without_labels():
    text = ("FIRST PRAIRIE BANK\nBusiness Checking - Statement 05/01/2025 to 05/31/2025\n"
            "ALDER POINT DENTAL LLC\n77 QUARRY RD\nMADISON WI 53703\nAccount ending 1182\n"
            "Ending balance            $12,300.10\n")
    mention, claims = extract("bank_statement", text)
    assert mention.name_norm == "alder point dental"
    assert (mention.street_num, mention.zip) == ("77", "53703")
    address = next(c for c in claims if c.attribute == "address")
    assert text[address.span_start:address.span_end] == address.quote == "77 QUARRY RD\nMADISON WI 53703"
    assert not any(c.attribute == "annual_deposits" for c in claims)     # a monthly figure is not annual


def test_a_transcript_takes_its_period_from_the_document_and_its_tax_id_from_any_label():
    text = ("TAX RETURN TRANSCRIPT\nTax Period Ending: Dec. 31, 2024\n"
            "Taxpayer Identification Number: 39-1234567\nALDER POINT DENTAL LLC\n77 QUARRY RD\n"
            "MADISON, WI 53703\nGross receipts or sales: $812,400.00\nTotal income: $300,000.00\n")
    mention, claims = extract("tax_transcript", text)
    assert (mention.tax_id, mention.name_norm) == ("391234567", "alder point dental")
    revenue = [c for c in claims if c.attribute == "annual_revenue"]
    assert [(c.period, c.value_num, c.quote) for c in revenue] == [("FY2024", 812400.0, "$812,400.00")]


def test_the_registered_agents_address_is_never_taken_as_the_business_address():
    text = ("BUSINESS DETAILS\nBusiness Name: ALDER POINT DENTAL LLC\nStatus: Active\n"
            "Agent / Registrant: CAPITOL FILING SERVICES\n  500 STATEHOUSE SQ\n  MADISON WI 53701\n")
    mention, claims = extract("registry", text)
    assert mention.name_norm == "alder point dental" and mention.address_norm is None
    assert not any(c.attribute == "address" for c in claims)

    labelled = text + "Registered Agent: CAPITOL FILING, 500 STATEHOUSE SQ, MADISON, WI 53701\n" \
                      "Principal Office Address: 77 QUARRY RD, MADISON, WI, 53703, USA\n"
    assert extract("registry", labelled)[0].zip == "53703"


def test_an_address_split_over_form_fields_is_read_as_one():
    text = ("Section 1. Business\n  Business legal name: Alder Point Dental LLC\n"
            "  Tax ID number: 39-1234567\n  Street address: 77 Quarry Rd\n"
            "  City: Madison   State: WI   ZIP: 53703\n"
            "  Mailing address: 500 Statehouse Sq, Madison, WI 53701\n")
    mention, claims = extract("application", text)
    assert (mention.street_num, mention.street, mention.zip) == ("77", "quarry rd madison", "53703")
    address = next(c for c in claims if c.attribute == "address")
    assert text[address.span_start:address.span_end] == address.quote      # span invariant holds


def test_an_address_inside_a_sentence_is_left_for_investigation():
    text = ("Alder Point Dental LLC\n\nTo whom it may concern,\n"
            "We moved from 77 Quarry Rd, Madison, WI 53703 last spring and the old line is gone.\n"
            "Regards,\nOwner, Alder Point Dental LLC\n")
    mention, _claims = extract("correspondence", text)
    assert mention.name_norm == "alder point dental" and mention.address_norm is None


def test_a_letterhead_line_gives_address_and_phone():
    text = ("ALDER POINT DENTAL, LLC\n910 Lakeview Ave, Madison, WI 53704 - (608) 555-0190\n\n"
            "Please update our file.\n")
    mention, _ = extract("correspondence", text)
    assert (mention.street_num, mention.phone) == ("910", "6085550190")


def test_two_different_tax_ids_in_one_unlabelled_document_are_not_guessed_between():
    text = "ALDER POINT DENTAL LLC\nAffiliates: 39-1234567 and 39-7654321\n"
    assert extract("correspondence", text)[0].tax_id is None


def test_a_court_caption_over_several_lines_names_the_defendant():
    text = ("IN THE CIRCUIT COURT\nCase No. 25 CV 100\nNORTH SUPPLY CO., Plaintiff\nv.\n"
            "ALDER POINT DENTAL, Defendant\n\nSUMMONS ISSUED TO DEFENDANT AT 77 QUARRY RD, MADISON WI 53703\n")
    mention, _ = extract("court_record", text)
    assert mention.name_norm == "alder point dental"
    assert mention.address_norm is None          # the docket sentence is not parsed for an address


def test_a_directory_listing_is_named_by_its_first_line():
    text = "Alder Point Dental\nDentists - Cosmetic\n910 Lakeview Ave, Madison, WI 53704\n(608) 555-0190\n"
    mention, _ = extract("directory", text)
    assert (mention.name_norm, mention.zip, mention.phone) == ("alder point dental", "53704", "6085550190")


def test_registry_status_wording_maps_to_three_states():
    assert normalize_status("In Existence") == "active"
    assert normalize_status("Current-Active") == "active"
    assert normalize_status("Active - Good Standing") == "active"
    assert normalize_status("Voluntarily Dissolved") == "dissolved"
    assert normalize_status("Inactive") == "dissolved"
    assert normalize_status("Not in Good Standing") == "suspended"
    assert normalize_status("Pending review") is None
