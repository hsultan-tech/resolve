"""Synthetic data generator with ground truth.

ALL DATA PRODUCED HERE IS FICTIONAL. Names, tax ids, phone numbers and
addresses are random combinations; any resemblance to a real business is
coincidence.

How it works:
  1. Build a TRUE WORLD: businesses with a true name, tax id, address history,
     revenue and so on.
  2. For each business, write several noisy DOCUMENTS about it, the way
     different sources would: a self-reported application, a registry entry,
     a tax transcript, a bank statement, a web directory listing.
  3. Return the documents (what Resolve sees) and, separately, the TRUTH
     (what only the evaluator sees).

The truth records the TRUE VALUE of each fact, never "what Resolve should
output". Otherwise the evaluation would just re-implement the system.
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Optional

# ------------------------------------------------------------ vocabulary ---
WORDS_A = ("Harbor Summit Cedar Iron Blue Golden Silver Granite Maple Pioneer Liberty Eagle "
           "Redwood Prairie Coastal Northern Southern Mountain River Lake Desert Canyon "
           "Evergreen Sunrise Sunset Keystone Anchor Beacon Compass Frontier Heritage Legacy "
           "Meridian Pinnacle Sterling Titan Vanguard Atlas Aspen Birch Cobalt Copper Crimson "
           "Diamond Emerald Falcon Glacier Hawthorne Ivory Juniper Kestrel Lantern Magnolia "
           "Noble Oak Onyx Orchard Pacific Quarry Raven Sable Sierra Timber Union Valor "
           "Willow Yukon Zenith Amber Bay Bridge Capitol Delta Echo Fox Garnet Hudson").split()
WORDS_B = ("Ridge Valley Creek Point Grove Hill Field Stone Gate Crest Haven Bend Hollow "
           "Springs Meadow Forge Landing Crossing Summit Harbor Plains Bluff Shore Trail "
           "Peak Glen Brook Falls Heights Park View Woods Fork Mesa Cove Dale Isle Marsh "
           "Moor Pass Reach Rock Run Vale Way Wharf Yard Arbor Basin Bayou Cape Dune Edge "
           "Ford Garden Junction Knoll Ledge Mill Notch Oasis Prairie Quay Rapids Strand "
           "Terrace Upland Vista Water Acre Barrow Chase Down Fen").split()
TRADES = ("Plumbing Roofing Logistics Electric Landscaping Catering Consulting Construction "
          "Trucking Dental Bakery Printing Cleaning Staffing Fabrication Painting Flooring "
          "Heating Cabinetry Welding Excavating Paving Masonry Glass Auto Marine Textiles "
          "Coffee Brewing Farms Foods Imports Freight Machining Pharmacy Veterinary "
          "Pediatrics Robotics Software Analytics Security Insurance Realty Travel Media "
          "Design Fitness Supply Tooling Packaging").split()
TAILS = ("", "", "", "", "Group", "Services", "Solutions", "Partners", "Works", "Associates")
SUFFIXES = ("LLC", "LLC", "Inc", "Corp", "Co", "Ltd")
STREETS = ("Maple Oak Pine Cedar Elm Walnut Chestnut Washington Lincoln Jefferson Madison "
           "Franklin Jackson Monroe Adams Highland Lakeview Riverside Sunset Park Church "
           "Mill Spring Center Main Market Union Liberty Commerce Industrial Railroad "
           "Bridge Canal Dock Mission Orchard Meadow Forest Prospect Summit Valley").split()
STREET_TYPES = (("Street", "St"), ("Avenue", "Ave"), ("Boulevard", "Blvd"), ("Road", "Rd"),
                ("Drive", "Dr"), ("Lane", "Ln"))
CITIES = (("Dayton", "OH", 45400), ("Columbus", "OH", 43200), ("Akron", "OH", 44300),
          ("Tulsa", "OK", 74100), ("Norman", "OK", 73000), ("Boise", "ID", 83700),
          ("Reno", "NV", 89500), ("Tucson", "AZ", 85700), ("Mesa", "AZ", 85200),
          ("Fresno", "CA", 93700), ("Stockton", "CA", 95200), ("Spokane", "WA", 99200),
          ("Tacoma", "WA", 98400), ("Eugene", "OR", 97400), ("Salem", "OR", 97300),
          ("Wichita", "KS", 67200), ("Topeka", "KS", 66600), ("Omaha", "NE", 68100),
          ("Lincoln", "NE", 68500), ("Madison", "WI", 53700), ("Peoria", "IL", 61600),
          ("Rockford", "IL", 61100), ("Lansing", "MI", 48900), ("Toledo", "OH", 43600),
          ("Erie", "PA", 16500), ("Scranton", "PA", 18500), ("Albany", "NY", 12200),
          ("Syracuse", "NY", 13200), ("Durham", "NC", 27700), ("Macon", "GA", 31200),
          ("Mobile", "AL", 36600), ("Waco", "TX", 76700), ("Lubbock", "TX", 79400),
          ("Laredo", "TX", 78040), ("Pueblo", "CO", 81000), ("Provo", "UT", 84600))

TODAY = date(2025, 6, 30)          # the generator's fixed "now"
FISCAL_YEAR = 2024


# -------------------------------------------------------------- settings ---
@dataclass(frozen=True)
class NoiseProfile:
    """Probabilities controlling how messy the generated documents are."""
    name_typo: float = 0.05            # per document: one character error in the name
    directory_name_typo: float = 0.12
    drop_suffix: float = 0.35          # document omits 'LLC' etc.
    missing_ein: float = 0.05          # application/transcript lacks the tax id
    ein_typo: float = 0.01             # application has one wrong digit
    missing_phone: float = 0.15
    relocation: float = 0.15           # business moved during the observed window
    stale_directory: float = 0.50      # given a move: directory still shows the old address
    stale_registry: float = 0.40       # given a move: registry never updated
    inflated_revenue: float = 0.15     # application overstates revenue by 25-80 %
    rounded_revenue: float = 0.30      # application writes '$1.2M' style
    date_typo: float = 0.08            # application has the wrong year established
    symmetric_conflict: float = 0.03   # two equally-weak sources disagree, no tie-breaker
    twin: float = 0.03                 # another business, same name, different city
    cotenant: float = 0.03             # another business at the same street address
    sibling: float = 0.02              # 'X & Sons ...' in the same zip
    p_registry: float = 0.85
    p_tax_transcript: float = 0.70
    p_bank_statement: float = 0.60
    p_directory: float = 0.60


PROFILES = {
    "dev": NoiseProfile(),
    # Held-out profile: noisier everywhere. Never used to choose thresholds.
    "hard": NoiseProfile(name_typo=0.12, directory_name_typo=0.25, drop_suffix=0.5,
                         missing_ein=0.15, ein_typo=0.03, missing_phone=0.30,
                         relocation=0.25, stale_directory=0.7, stale_registry=0.6,
                         inflated_revenue=0.25, date_typo=0.15, symmetric_conflict=0.06,
                         twin=0.06, cotenant=0.06, sibling=0.04,
                         p_registry=0.75, p_tax_transcript=0.55),
}


# ------------------------------------------------------------ true world ---
@dataclass
class TrueAddress:
    number: int
    street: str
    street_type: int                   # index into STREET_TYPES
    unit: Optional[int]
    city: str
    state: str
    zip: str


@dataclass
class TrueBusiness:
    truth_id: int
    name_words: list[str]              # e.g. ['Harbor', 'Ridge', 'Plumbing']
    suffix: str
    tax_id: str
    phone: str
    incorporated: date
    addresses: list[tuple[date, TrueAddress]]   # (valid from, address), oldest first
    revenue: float                     # true FY revenue
    deposits: float
    status: str

    def address_on(self, day: date) -> TrueAddress:
        current = self.addresses[0][1]
        for valid_from, address in self.addresses:
            if valid_from <= day:
                current = address
        return current


def _random_address(rng: random.Random, city=None) -> TrueAddress:
    name, state, zip_base = city or rng.choice(CITIES)
    return TrueAddress(
        number=rng.randrange(100, 9900), street=rng.choice(STREETS),
        street_type=rng.randrange(len(STREET_TYPES)),
        unit=rng.randrange(100, 900) if rng.random() < 0.3 else None,
        city=name, state=state, zip=f"{zip_base + rng.randrange(0, 60):05d}")


def _random_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randrange((end - start).days + 1))


def _new_business(rng: random.Random, truth_id: int, profile: NoiseProfile,
                  used_tax_ids: set[str]) -> TrueBusiness:
    words = [rng.choice(WORDS_A), rng.choice(WORDS_B), rng.choice(TRADES)]
    tail = rng.choice(TAILS)
    if tail:
        words.append(tail)
    while True:
        tax_id = f"{rng.randrange(10, 99)}{rng.randrange(1_000_000, 9_999_999)}"
        if tax_id not in used_tax_ids:
            used_tax_ids.add(tax_id)
            break
    addresses = [(date(2000, 1, 1), _random_address(rng))]
    if rng.random() < profile.relocation:
        moved_on = _random_date(rng, date(2023, 1, 1), date(2025, 3, 1))
        addresses.append((moved_on, _random_address(rng)))
    revenue = float(round(rng.lognormvariate(13.5, 0.9), -2)) + 50_000
    return TrueBusiness(
        truth_id=truth_id, name_words=words, suffix=rng.choice(SUFFIXES), tax_id=tax_id,
        phone=f"{rng.randrange(201, 989)}555{rng.randrange(0, 10000):04d}",
        incorporated=_random_date(rng, date(1985, 1, 1), date(2021, 12, 31)),
        addresses=addresses, revenue=revenue,
        deposits=round(revenue * rng.uniform(0.9, 1.1), 2),
        status="dissolved" if rng.random() < 0.03 else "active")


# ------------------------------------------------------------ rendering ----
def _typo(rng: random.Random, text: str) -> str:
    """One character-level error: swap, drop or replace."""
    positions = [i for i, ch in enumerate(text) if ch.isalpha()]
    if len(positions) < 4:
        return text
    i = rng.choice(positions[1:-1])
    kind = rng.randrange(3)
    if kind == 0 and i + 1 < len(text) and text[i + 1].isalpha():
        return text[:i] + text[i + 1] + text[i] + text[i + 2:]
    if kind == 1:
        return text[:i] + text[i + 1:]
    return text[:i] + rng.choice("aeiorstn") + text[i + 1:]


def _render_name(rng: random.Random, b: TrueBusiness, profile: NoiseProfile, *,
                 upper: bool = False, typo_rate: Optional[float] = None) -> tuple[str, bool]:
    """Returns (name as written, whether a typo was introduced)."""
    core = " ".join(b.name_words)
    if "and" in b.name_words and rng.random() < 0.5:
        core = core.replace(" and ", " & ")
    has_typo = rng.random() < (profile.name_typo if typo_rate is None else typo_rate)
    if has_typo:
        mutated = _typo(rng, core)
        has_typo = mutated != core
        core = mutated
    if rng.random() >= profile.drop_suffix:
        style = rng.randrange(3)
        suffix = b.suffix
        if suffix == "LLC" and style == 0:
            suffix = "L.L.C."
        core = f"{core}, {suffix}" if style == 1 else f"{core} {suffix}"
        if suffix in ("Inc", "Corp", "Co", "Ltd") and style == 2:
            core += "."
    return (core.upper() if upper else core), has_typo


def _render_address(rng: random.Random, a: TrueAddress, style: str) -> str:
    long_type, short_type = STREET_TYPES[a.street_type]
    if style == "registry":            # upper-case, abbreviated, no commas
        unit = f" STE {a.unit}" if a.unit else ""
        return f"{a.number} {a.street} {short_type}{unit} {a.city} {a.state} {a.zip}".upper()
    street_type = long_type if rng.random() < 0.6 else short_type
    unit = ""
    if a.unit and rng.random() < 0.7:  # sources often omit the unit
        unit = f", {rng.choice(('Suite', 'Ste', '#'))} {a.unit}".replace("# ", "#")
    return f"{a.number} {a.street} {street_type}{unit}, {a.city}, {a.state} {a.zip}"


def _render_phone(rng: random.Random, phone: str) -> str:
    a, b, c = phone[:3], phone[3:6], phone[6:]
    return rng.choice((f"({a}) {b}-{c}", f"{a}-{b}-{c}", f"{a}.{b}.{c}", f"+1 {a} {b} {c}"))


def _render_ein(tax_id: str) -> str:
    return f"{tax_id[:2]}-{tax_id[2:]}"


def _money(amount: float) -> str:
    return f"${amount:,.0f}" if amount == int(amount) else f"${amount:,.2f}"


def _money_rounded(amount: float) -> str:
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:.2f}M"
    return f"${amount / 1_000:.0f}K"


# --------------------------------------------------------------- output ----
@dataclass
class Dataset:
    records: list[dict]                       # what the pipeline is allowed to see
    record_truth: dict[str, int]              # 'source_system|external_id' -> truth_id
    facts: list[dict]                         # true values, with a scenario label
    summary: dict = field(default_factory=dict)


RECORD_FIELDS = {"source_type", "source_system", "external_id", "document_date", "raw_text"}


class _Builder:
    def __init__(self, rng: random.Random, profile: NoiseProfile):
        self.rng, self.profile = rng, profile
        self.records: list[dict] = []
        self.record_truth: dict[str, int] = {}
        self.facts: list[dict] = []

    def emit(self, b: TrueBusiness, source_type: str, source_system: str, day: date,
             title: str, lines: list[tuple[str, str]]) -> None:
        # external ids are random: they must not reveal which business a record belongs to
        external_id = f"{self.rng.getrandbits(48):012x}"
        raw_text = title + "\n" + "\n".join(f"{label}: {value}" for label, value in lines) + "\n"
        self.records.append({"source_type": source_type, "source_system": source_system,
                             "external_id": external_id, "document_date": day.isoformat(),
                             "raw_text": raw_text})
        self.record_truth[f"{source_system}|{external_id}"] = b.truth_id

    def fact(self, b: TrueBusiness, attribute: str, period: str, true_value, scenario: str):
        self.facts.append({"truth_id": b.truth_id, "attribute": attribute, "period": period,
                           "true_value": true_value, "scenario": scenario})

    # One business -> its documents + its true facts.
    def write_documents(self, b: TrueBusiness) -> None:
        rng, p = self.rng, self.profile
        period = f"FY{FISCAL_YEAR}"
        relocated = len(b.addresses) > 1
        moved_on = b.addresses[1][0] if relocated else None
        name_typo_seen = False
        stale_seen = False
        phone_ok = lambda: rng.random() >= p.missing_phone

        has_registry = rng.random() < p.p_registry
        has_transcript = rng.random() < p.p_tax_transcript
        has_bank = rng.random() < p.p_bank_statement
        has_directory = rng.random() < p.p_directory
        symmetric = (not has_transcript) and rng.random() < p.symmetric_conflict / (1 - p.p_tax_transcript)

        # ---- loan application(s): self-reported --------------------------
        inflated = rng.random() < p.inflated_revenue
        date_typo = rng.random() < p.date_typo
        ein_typo = rng.random() < p.ein_typo
        portals = ["loan_portal_a", "loan_portal_b"] if symmetric else ["loan_portal_a"]
        for index, portal in enumerate(portals):
            day = _random_date(rng, date(2025, 4, 1), TODAY)
            name, typo = _render_name(rng, b, p)
            name_typo_seen |= typo
            lines = [("Business Name", name)]
            if rng.random() >= p.missing_ein:
                tax_id = b.tax_id
                if ein_typo and index == 0:
                    i = rng.randrange(9)
                    tax_id = tax_id[:i] + str((int(tax_id[i]) + rng.randrange(1, 9)) % 10) + tax_id[i + 1:]
                lines.append(("EIN", _render_ein(tax_id)))
            if phone_ok():
                lines.append(("Phone", _render_phone(rng, b.phone)))
            lines.append(("Business Address", _render_address(rng, b.address_on(day), "plain")))
            if symmetric:
                # the two portals state different revenue; one is true, nothing says which
                stated = b.revenue if index == 0 else round(b.revenue * rng.uniform(1.3, 1.8), -2)
            elif inflated:
                stated = round(b.revenue * rng.uniform(1.25, 1.8), -2)
            else:
                stated = b.revenue
            rounded = (not symmetric) and rng.random() < p.rounded_revenue
            lines.append((f"Annual Revenue ({period})",
                          _money_rounded(stated) if rounded else _money(stated)))
            established = b.incorporated
            if date_typo:
                established = established.replace(year=established.year + rng.choice((-3, -2, -1, 1, 2)),
                                                  day=min(established.day, 28))
            lines.append(("Date Established", established.isoformat()))
            lines.append(("Purpose of Loan", rng.choice(("Working capital", "Equipment purchase",
                                                         "Expansion", "Refinancing"))))
            self.emit(b, "application", portal, day, "SMALL BUSINESS LOAN APPLICATION", lines)

        # ---- state registry: authoritative, no tax id, no phone ----------
        if has_registry:
            stale = relocated and rng.random() < p.stale_registry
            if stale:
                day = _random_date(rng, date(2022, 1, 1), moved_on - timedelta(days=1))
            else:
                day = _random_date(rng, date(2025, 3, 2), TODAY)
            name, _ = _render_name(rng, b, NoiseProfile(drop_suffix=0.0), upper=True, typo_rate=0.0)
            self.emit(b, "registry", "state_registry", day, "SECRETARY OF STATE - BUSINESS ENTITY RECORD", [
                ("Entity Name", name),
                ("Entity Status", "Active" if b.status == "active" else "Dissolved"),
                ("Formation Date", b.incorporated.strftime("%m/%d/%Y")),
                ("Principal Office", _render_address(rng, b.address_on(day), "registry")),
            ])

        # ---- tax transcript: authoritative for revenue --------------------
        if has_transcript:
            day = _random_date(rng, date(2025, 3, 2), date(2025, 5, 31))
            name, typo = _render_name(rng, b, p, upper=True, typo_rate=0.0)
            lines = [("Taxpayer Name", name)]
            if rng.random() >= p.missing_ein:
                lines.append(("EIN", _render_ein(b.tax_id)))
            lines.append(("Address", _render_address(rng, b.address_on(day), "plain")))
            lines.append((f"Gross Receipts ({FISCAL_YEAR})", _money(b.revenue)))
            self.emit(b, "tax_transcript", "irs_transcripts", day, "TAX RETURN TRANSCRIPT", lines)

        # ---- bank statement ----------------------------------------------
        if has_bank:
            day = _random_date(rng, date(2025, 1, 5), date(2025, 2, 15))
            name, typo = _render_name(rng, b, p, upper=True)
            name_typo_seen |= typo
            lines = [("Account Holder", name),
                     ("Mailing Address", _render_address(rng, b.address_on(day), "plain"))]
            if phone_ok():
                lines.append(("Phone", _render_phone(rng, b.phone)))
            lines.append((f"Total Deposits ({period})", _money(b.deposits)))
            self.emit(b, "bank_statement", "core_banking", day, "BUSINESS ACCOUNT ANNUAL SUMMARY", lines)

        # ---- web directory: low authority, often stale ---------------------
        if has_directory:
            day = _random_date(rng, date(2025, 3, 2), TODAY)
            stale = relocated and rng.random() < p.stale_directory
            stale_seen |= stale
            name, typo = _render_name(rng, b, p, typo_rate=p.directory_name_typo)
            name_typo_seen |= typo
            address = b.addresses[0][1] if stale else b.address_on(day)
            lines = [("Listing Name", name), ("Location", _render_address(rng, address, "plain"))]
            if phone_ok():
                lines.append(("Phone", _render_phone(rng, b.phone)))
            lines.append(("Category", b.name_words[2]))
            self.emit(b, "directory", "web_directory", day, "BUSINESS DIRECTORY LISTING", lines)

        # ---- truth: the true value of each fact, plus a scenario label -----
        current = b.addresses[-1][1]
        address_scenario = ("clean" if not relocated
                            else "relocation_stale_source" if stale_seen else "relocation")
        self.fact(b, "address", "", {"street_num": str(current.number), "zip": current.zip},
                  address_scenario)
        self.fact(b, "legal_name", "", " ".join(b.name_words).lower(),
                  "name_typo" if name_typo_seen else "consistent")
        if symmetric:
            revenue_scenario = "symmetric_conflict"
        elif not has_transcript:
            revenue_scenario = "uncorroborated_inflated" if inflated else "uncorroborated"
        else:
            revenue_scenario = "inflated_self_report" if inflated else "consistent"
        self.fact(b, "annual_revenue", period, b.revenue, revenue_scenario)
        if has_registry:
            date_scenario = "date_typo" if date_typo else "consistent"
        else:
            date_scenario = "uncorroborated_typo" if date_typo else "uncorroborated"
        self.fact(b, "incorporation_date", "", b.incorporated.isoformat(), date_scenario)
        if has_registry:
            self.fact(b, "business_status", "", b.status, "single_authoritative")
        if has_bank:
            self.fact(b, "annual_deposits", period, b.deposits, "single_authoritative")


def generate(n_businesses: int, seed: int = 7, profile: str = "dev") -> Dataset:
    """Generate documents about roughly n_businesses businesses (plus look-alikes)."""
    rng = random.Random(seed)
    p = PROFILES[profile]
    used_tax_ids: set[str] = set()
    businesses: list[TrueBusiness] = []
    counts = {"twins": 0, "cotenants": 0, "siblings": 0}

    def add() -> TrueBusiness:
        b = _new_business(rng, len(businesses), p, used_tax_ids)
        businesses.append(b)
        return b

    for _ in range(n_businesses):
        b = add()
        # Hard negatives: DIFFERENT businesses that look like b.
        if rng.random() < p.twin:              # same name, another city
            other = add()
            other.name_words, other.suffix = list(b.name_words), b.suffix
            counts["twins"] += 1
        if rng.random() < p.cotenant:          # same building, different name
            other = add()
            base = b.addresses[-1][1]
            other.addresses = [(date(2000, 1, 1), TrueAddress(**{**asdict(base), "unit": rng.randrange(100, 900)}))]
            counts["cotenants"] += 1
        if rng.random() < p.sibling:           # 'X and Sons ...' in the same zip
            other = add()
            base = b.addresses[-1][1]
            other.name_words = [b.name_words[0], "and", "Sons"] + b.name_words[1:]
            sibling_address = _random_address(rng, (base.city, base.state, 0))
            sibling_address.zip = base.zip
            other.addresses = [(date(2000, 1, 1), sibling_address)]
            counts["siblings"] += 1

    builder = _Builder(rng, p)
    for b in businesses:
        builder.write_documents(b)
    rng.shuffle(builder.records)               # order must not reveal grouping

    by_type: dict[str, int] = {}
    for record in builder.records:
        by_type[record["source_type"]] = by_type.get(record["source_type"], 0) + 1
    return Dataset(
        records=builder.records, record_truth=builder.record_truth, facts=builder.facts,
        summary={"seed": seed, "profile": profile, "businesses": len(businesses),
                 "records": len(builder.records), "records_by_type": by_type,
                 "relocated": sum(1 for b in businesses if len(b.addresses) > 1), **counts,
                 "disclosure": "Synthetic data. Not derived from any real business."})
