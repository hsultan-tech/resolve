import random

from resolve import config
from resolve.blocking import blocking_keys, candidate_pairs
from resolve.clustering import cluster
from resolve.extract import Mention
from resolve.matching import MATCH, NON_MATCH, POSSIBLE, is_near_miss, score_pair


def mention(name, tax_id=None, phone=None, street_num=None, street=None, zip=None):
    return Mention(name_raw=name, name_norm=name, tax_id=tax_id, phone=phone,
                   street_num=street_num, street=street, zip=zip)


ACME = dict(street_num="4821", street="maple st dayton", zip="45402")


def test_same_tax_id_and_typo_in_name_is_a_match():
    a = mention("harbor ridge plumbing", tax_id="123456789", **ACME)
    b = mention("harbor ridge plumbng", tax_id="123456789")
    result = score_pair(a, b)
    assert result.decision == MATCH
    assert result.features["tax_id"] == config.W_TAX_ID_EQUAL


def test_same_name_and_address_without_tax_id_is_a_match():
    a = mention("harbor ridge plumbing", **ACME)
    b = mention("harbor ridge plumbing", **ACME)
    assert score_pair(a, b).decision == MATCH


def test_different_businesses_at_one_address_do_not_match():
    a = mention("harbor ridge plumbing", **ACME)
    b = mention("zenith vale analytics", **ACME)
    assert score_pair(a, b).decision == NON_MATCH


def test_same_name_in_another_city_is_only_a_possible_match():
    a = mention("harbor ridge plumbing", **ACME)
    b = mention("harbor ridge plumbing", street_num="77", street="oak ave tulsa", zip="74103")
    assert score_pair(a, b).decision == POSSIBLE


def test_different_tax_ids_outweigh_everything_else():
    a = mention("harbor ridge plumbing", tax_id="123456789", phone="9375550134", **ACME)
    b = mention("harbor ridge plumbing", tax_id="987654321", phone="9375550134", **ACME)
    assert score_pair(a, b).decision != MATCH


def test_missing_fields_contribute_nothing():
    a = mention("harbor ridge plumbing", tax_id="123456789")
    b = mention("harbor ridge plumbing")
    assert set(score_pair(a, b).features) == {"name"}


def test_tax_id_near_miss_is_kept_for_review_not_merged():
    assert is_near_miss("123456789", "123456780")       # one digit
    assert is_near_miss("123456789", "123465789")       # adjacent swap
    assert not is_near_miss("123456789", "923456780")
    a = mention("harbor ridge plumbing", tax_id="123456789", phone="9375550134", **ACME)
    b = mention("harbor ridge plumbing", tax_id="123456780", phone="9375550134", **ACME)
    result = score_pair(a, b)
    assert result.score >= config.MATCH_THRESHOLD and result.decision == POSSIBLE


# ---------------------------------------------------------------- blocking --
def test_blocking_pairs_records_that_share_a_key_and_skips_oversized_blocks():
    a = mention("harbor ridge plumbing", tax_id="123456789", **ACME)
    b = mention("harbor ridge plumbng", tax_id="123456789")          # shares ein
    c = mention("zenith vale analytics", phone="2015550000")         # shares nothing
    keys = [(1, blocking_keys(a)), (2, blocking_keys(b)), (3, blocking_keys(c))]
    pairs, stats = candidate_pairs(keys, max_block_size=50)
    assert pairs == {(1, 2)}

    common = [(i, ["nm:abc services"]) for i in range(10)]
    pairs, stats = candidate_pairs(common, max_block_size=5)
    assert pairs == set() and stats["skipped_oversized_blocks"] == 1


# -------------------------------------------------------------- clustering --
def test_chain_through_a_shared_record_cannot_merge_two_tax_ids():
    # 1 (tax A) -- 2 (no tax id) -- 3 (tax B): naive transitive closure merges all three
    tax = {1: "111111111", 2: None, 3: "222222222"}
    assignment, refused = cluster(tax, [(1, 2, 9.0), (2, 3, 8.0)])
    assert assignment[1] == assignment[2]               # strongest edge wins record 2
    assert assignment[3] != assignment[1]
    assert refused == [(2, 3)]


def test_clustering_does_not_depend_on_edge_order():
    rng = random.Random(1)
    tax = {i: (None if i % 3 else f"{i // 9:09d}") for i in range(60)}
    edges = [(a, b, float(rng.randrange(7, 15))) for a in range(60) for b in range(a + 1, 60)
             if rng.random() < 0.05]
    expected = cluster(tax, edges)
    for _ in range(5):
        rng.shuffle(edges)
        assert cluster(tax, edges) == expected
    assignment, _ = expected
    for root in set(assignment.values()):
        ids = {tax[r] for r, c in assignment.items() if c == root and tax[r]}
        assert len(ids) <= 1                            # invariant: one tax id per entity


# ------------------------------------------ guards on an automatic merge ---
def test_a_shared_phone_and_address_without_a_comparable_name_is_not_a_merge():
    """Two tenants of one suite with one front desk. Before the guard this pair
    scored phone + address = 8 and merged; now it is queued, not merged."""
    from resolve.extract import Mention
    from resolve.matching import MATCH, POSSIBLE, score_pair
    desk = dict(phone="5555550142", street_num="400", street="main st", zip="54153")
    with_name = score_pair(Mention(name_raw="Lakeshore Dental LLC", name_norm="lakeshore dental", **desk),
                           Mention(name_raw="Northwoods Title Inc", name_norm="northwoods title", **desk))
    assert with_name.decision != MATCH                       # different names: -5, never a merge
    nameless = score_pair(Mention(**desk), Mention(name_norm="northwoods title", **desk))
    assert nameless.score >= 7 and nameless.decision == POSSIBLE
    assert nameless.notes["guard"] == "no_tax_id_and_no_comparable_name"


def test_the_same_name_with_two_legal_forms_is_queued_not_merged():
    from resolve.extract import Mention
    from resolve.matching import MATCH, POSSIBLE, score_pair
    place = dict(street_num="12", street="harbor rd", zip="04101", phone="5555550111")
    llc = Mention(name_raw="Harbor Marine, L.L.C.", name_norm="harbor marine", **place)
    inc = Mention(name_raw="HARBOR MARINE INC.", name_norm="harbor marine", **place)
    listing = Mention(name_raw="Harbor Marine", name_norm="harbor marine", **place)

    conflict = score_pair(llc, inc)
    assert conflict.decision == POSSIBLE and conflict.notes["guard"] == "legal_form_conflict:llc/corporation"
    assert score_pair(llc, listing).decision == MATCH        # a listing states no legal form
    same_tax = score_pair(Mention(name_raw="Harbor Marine LLC", name_norm="harbor marine", tax_id="123456789"),
                          Mention(name_raw="Harbor Marine Inc", name_norm="harbor marine", tax_id="123456789"))
    assert same_tax.decision == MATCH                        # a tax id outranks a sloppy suffix


def test_an_identifier_used_by_two_tax_ids_proves_nothing():
    from resolve.extract import Mention
    from resolve.matching import MATCH, POSSIBLE, score_pair
    a = Mention(name_raw="Harbor Marine", name_norm="harbor marine", phone="5555550111",
                street_num="12", street="harbor rd", zip="04101")
    b = Mention(name_raw="Harbor Marine Supply", name_norm="harbor marine supply", phone="5555550111",
                street_num="12", street="harbor rd", zip="04101")
    assert score_pair(a, b).decision == MATCH                # nothing known against these identifiers

    # a co-tenant with an unrelated name does not make the address ambiguous for THIS name
    cotenant = {"az:12|04101": {"111111111": "harbor marine", "999999999": "zenith analytics"}}
    assert score_pair(a, b, cotenant).decision == MATCH

    # two tax ids whose names both fit: the phone and the premises cannot tell them apart
    family = {"ph:5555550111": {"111111111": "harbor marine", "222222222": "harbor marine supply"},
              "az:12|04101": {"111111111": "harbor marine", "222222222": "harbor marine supply"}}
    guarded = score_pair(a, b, family)
    assert guarded.decision != MATCH
    assert guarded.notes["phone"] == guarded.notes["address"] == "equal_but_used_by_two_tax_ids"

    # ...unless the name says which one: two records both named exactly like one of the two
    c = Mention(name_raw="HARBOR MARINE SUPPLY", name_norm="harbor marine supply",
                phone="5555550111", street_num="12", street="harbor rd", zip="04101")
    assert score_pair(b, c, family).decision == MATCH
    # ...and not when both entities carry that very name
    twins = {key: {"111111111": "harbor marine supply", "222222222": "harbor marine supply"}
             for key in family}
    assert score_pair(b, c, twins).decision != MATCH


def test_a_listing_that_fits_two_related_companies_is_not_given_to_either(conn):
    """Father's corporation and son's LLC at one address. Only the LLC's
    application shows the phone, so the phone is not PROVABLY shared - but the
    two companies share premises and a name, and a listing called just
    'Calloway Mechanical' fits both. It must be queued, not merged."""
    from resolve import db, pipeline
    from resolve.models import RecordIn

    def doc(kind, ext, text):
        return RecordIn(source_type=kind, source_system="s", external_id=ext,
                        document_date="2024-01-01", raw_text=text)
    records = [
        doc("tax_transcript", "inc", "Taxpayer Name: Calloway Mechanical Services Inc\nEIN: 82-0417733\n"
                                     "Address: 4417 W Chinden Blvd, Garden City, ID 83714\n"),
        doc("application", "llc", "Business Name: Calloway Mechanical LLC\nEIN: 84-3159027\n"
                                  "Phone: (208) 555-0163\n"
                                  "Business Address: 4417 W Chinden Blvd, Garden City, ID 83714\n"),
        doc("directory", "listing", "Listing Name: Calloway Mechanical\nPhone: 208-555-0163\n"),
    ]

    def entity(ext):
        return conn.execute("SELECT er.entity_id FROM source_records s JOIN entity_records er "
                            "ON er.record_id = s.id WHERE s.external_id = %s", (ext,)).fetchone()[0]

    pipeline.run_batch(conn, records)
    assert len({entity("inc"), entity("llc"), entity("listing")}) == 3
    decision, features = conn.execute(
        "SELECT decision, features FROM match_edges m JOIN source_records a ON a.id = m.record_a "
        "JOIN source_records b ON b.id = m.record_b "
        "WHERE a.external_id = 'llc' AND b.external_id = 'listing'").fetchone()
    assert decision == "possible"                            # still a candidate for investigation
    assert features["notes"]["phone"] == "equal_but_used_by_two_tax_ids"

    db.reset(conn)                                           # the same, one record at a time
    pipeline.run_batch(conn, records[:1])
    pipeline.ingest_incremental(conn, records[1])
    pipeline.ingest_incremental(conn, records[2])
    assert len({entity("inc"), entity("llc"), entity("listing")}) == 3

    db.reset(conn)                                           # without the corporation the phone decides
    pipeline.run_batch(conn, records[1:])
    assert entity("llc") == entity("listing")


def test_two_registrations_are_never_merged_by_the_rules_not_even_through_a_chain(conn):
    """Same name, same premises, same phone, no tax id anywhere - but the
    registry gave them two file numbers and two years of formation. A listing
    that matches both must not glue them together either."""
    from resolve import db, pipeline
    from resolve.models import RecordIn

    def doc(kind, ext, text):
        return RecordIn(source_type=kind, source_system="s", external_id=ext,
                        document_date="2024-01-01", raw_text=text)
    place = "Principal Office: 12 Harbor Road, Portland, ME 04101\n"
    records = [
        doc("registry", "old", "Entity Name: Harbor Marine Supply\nFile Number: C128845\n"
                               "Formation Date: 11/17/1998\n" + place),
        doc("registry", "new", "Entity Name: Harbor Marine Supply\nFile Number: 3471926\n"
                               "Formation Date: 05/06/2019\n" + place),
        doc("directory", "listing", "Listing Name: Harbor Marine Supply\n"
                                    "Location: 12 Harbor Rd, Portland, ME 04101\n"),
    ]

    def entity(ext):
        return conn.execute("SELECT er.entity_id FROM source_records s JOIN entity_records er "
                            "ON er.record_id = s.id WHERE s.external_id = %s", (ext,)).fetchone()[0]

    pipeline.run_batch(conn, records)
    assert entity("old") != entity("new")                    # the listing joined one of them at most
    guard = conn.execute(
        "SELECT features->'notes'->>'guard' FROM match_edges m JOIN source_records a ON a.id = m.record_a "
        "JOIN source_records b ON b.id = m.record_b "
        "WHERE a.external_id = 'old' AND b.external_id = 'new'").fetchone()[0]
    assert guard == "registration_conflict:file_number"

    db.reset(conn)                                           # one at a time, listing in the middle
    pipeline.run_batch(conn, records[:1])
    pipeline.ingest_incremental(conn, records[2])
    pipeline.ingest_incremental(conn, records[1])
    assert entity("old") != entity("new")

    db.reset(conn)                                           # the same file number is no obstacle
    same = doc("registry", "again", "Entity Name: Harbor Marine Supply\nFile No.: C-128845\n" + place)
    pipeline.run_batch(conn, [records[0], same])
    assert entity("old") == entity("again")


def test_two_companies_behind_one_front_desk_stay_two_entities(conn):
    """The whole path: same suite, same phone, same trade name, two legal
    entities with their own tax ids, plus registry records and a listing that
    carry no tax id. Nothing may merge across the two, in batch or incrementally."""
    from resolve import pipeline
    from resolve.models import RecordIn

    def doc(kind, ext, text):
        return RecordIn(source_type=kind, source_system="s", external_id=ext,
                        document_date="2024-01-01", raw_text=text)
    place = "Business Address: 12 Harbor Road, Portland, ME 04101\nPhone: (555) 555-0111\n"
    records = [
        doc("tax_transcript", "llc-tax", "Taxpayer Name: Harbor Marine LLC\nEIN: 11-1111111\n" + place),
        doc("tax_transcript", "inc-tax", "Taxpayer Name: Harbor Marine Inc\nEIN: 22-2222222\n" + place),
        doc("registry", "llc-reg", "Entity Name: Harbor Marine LLC\nEntity Status: Active\n"
                                   "Principal Office: 12 Harbor Road, Portland, ME 04101\n"),
        doc("registry", "inc-reg", "Entity Name: Harbor Marine Inc\nEntity Status: Active\n"
                                   "Principal Office: 12 Harbor Road, Portland, ME 04101\n"),
        doc("directory", "listing", "Listing Name: Harbor Marine\nLocation: 12 Harbor Rd, Portland, ME 04101\n"
                                    "Phone: 555-555-0111\n"),
    ]

    def entity(ext):
        return conn.execute("SELECT er.entity_id FROM source_records s JOIN entity_records er "
                            "ON er.record_id = s.id WHERE s.external_id = %s", (ext,)).fetchone()[0]

    def check():
        llc, inc = {entity("llc-tax"), entity("llc-reg")}, {entity("inc-tax"), entity("inc-reg")}
        assert not (llc & inc)                               # never one entity
        assert entity("listing") not in llc | inc            # the listing fits both: queued, not guessed

    pipeline.run_batch(conn, records)
    check()
    from resolve import db
    db.reset(conn)
    pipeline.run_batch(conn, records[:2])                    # tax records first, the rest one by one
    for record in records[2:]:
        pipeline.ingest_incremental(conn, record)
    check()


def test_a_borrower_is_not_merged_into_the_affiliate_listed_in_its_own_application(conn):
    """End to end: the affiliate's tax transcript and the borrower's application,
    which lists the affiliate in a schedule. Same yard, same phone, same family
    name - two tax ids, two entities."""
    from resolve import pipeline
    from resolve.models import RecordIn
    from tests.test_normalize_extract import AFFILIATE_SCHEDULE

    def doc(kind, ext, text):
        return RecordIn(source_type=kind, source_system="s", external_id=ext,
                        document_date="2024-01-01", raw_text=text)
    pipeline.run_batch(conn, [
        doc("application", "borrower", AFFILIATE_SCHEDULE),
        doc("tax_transcript", "affiliate", "Taxpayer Name: HALLOWAY PAPER SUPPLY LLC\nEIN: 82-7654321\n"
                                           "Address: 88 W Orchard Ln, Boise, ID 83702\n"),
    ])
    tax_ids = dict(conn.execute("SELECT external_id, tax_id FROM source_records"))
    assert tax_ids == {"borrower": "471234567", "affiliate": "827654321"}
    assert conn.execute("SELECT count(DISTINCT entity_id) FROM entity_records").fetchone()[0] == 2
