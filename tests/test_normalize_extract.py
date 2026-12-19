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
