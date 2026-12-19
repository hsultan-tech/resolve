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
