-- Resolve schema. One file, plain SQL, safe to run repeatedly.

-- A document as received, plus the identity fields extracted from it.
CREATE TABLE IF NOT EXISTS source_records (
    id            BIGSERIAL PRIMARY KEY,
    source_type   TEXT NOT NULL,      -- application | registry | tax_transcript | bank_statement | directory
    source_system TEXT NOT NULL,      -- which upstream system delivered it (independence unit)
    external_id   TEXT NOT NULL,      -- that system's id for the document
    document_date DATE NOT NULL,      -- when the document says it is from (not when we got it)
    raw_text      TEXT NOT NULL,
    content_hash  TEXT NOT NULL,      -- sha256(raw_text): detects later modification
    ingested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    name_raw      TEXT,
    name_norm     TEXT,
    tax_id        TEXT,
    phone         TEXT,
    address_norm  TEXT,
    street_num    TEXT,
    street        TEXT,
    zip           TEXT,
    state         TEXT,
    UNIQUE (source_system, external_id)          -- re-sending a document is a no-op
);

-- Blocking keys. The primary key IS the lookup index: "which records share this key?"
CREATE TABLE IF NOT EXISTS blocking_keys (
    key       TEXT   NOT NULL,
    record_id BIGINT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
    PRIMARY KEY (key, record_id)
);

-- A resolved business.
CREATE TABLE IF NOT EXISTS entities (
    id             BIGSERIAL PRIMARY KEY,
    canonical_name TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Membership: each record belongs to exactly one entity.
CREATE TABLE IF NOT EXISTS entity_records (
    record_id BIGINT PRIMARY KEY REFERENCES source_records(id) ON DELETE CASCADE,
    entity_id BIGINT NOT NULL REFERENCES entities(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS entity_records_entity_idx ON entity_records (entity_id);

-- Scored record pairs: the evidence for (or against) putting records together.
--   match    : merged
--   possible : plausible but below the merge threshold; never merged automatically
--   conflict : scored as a match but the merge was refused (different tax ids)
CREATE TABLE IF NOT EXISTS match_edges (
    record_a BIGINT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
    record_b BIGINT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
    score    REAL   NOT NULL,
    decision TEXT   NOT NULL CHECK (decision IN ('match', 'possible', 'conflict')),
    features JSONB  NOT NULL,
    PRIMARY KEY (record_a, record_b),
    CHECK (record_a < record_b)
);
CREATE INDEX IF NOT EXISTS match_edges_b_idx ON match_edges (record_b);

-- One assertion made by one record. A claim cannot exist without its evidence span.
CREATE TABLE IF NOT EXISTS claims (
    id         BIGSERIAL PRIMARY KEY,
    record_id  BIGINT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
    attribute  TEXT   NOT NULL,
    period     TEXT   NOT NULL DEFAULT '',   -- 'FY2024' for periodic attributes, else ''
    value_norm TEXT   NOT NULL,
    value_num  DOUBLE PRECISION,
    as_of      DATE   NOT NULL,
    span_start INT    NOT NULL,
    span_end   INT    NOT NULL,
    quote      TEXT   NOT NULL,
    CHECK (span_start >= 0 AND span_end > span_start),
    CHECK (length(quote) = span_end - span_start)
);
CREATE INDEX IF NOT EXISTS claims_record_idx ON claims (record_id);

-- The canonical answer for one attribute of one entity (the "master" view).
CREATE TABLE IF NOT EXISTS reconciliations (
    id                   BIGSERIAL PRIMARY KEY,
    entity_id            BIGINT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    attribute            TEXT   NOT NULL,
    period               TEXT   NOT NULL DEFAULT '',
    status               TEXT   NOT NULL CHECK (status IN ('RESOLVED', 'UNRESOLVED', 'INSUFFICIENT_EVIDENCE')),
    contradiction_type   TEXT   NOT NULL,
    resolved_value       TEXT,
    rule                 TEXT   NOT NULL,
    rationale            TEXT   NOT NULL,
    supporting_claim_ids BIGINT[] NOT NULL,
    conflicting_claim_ids BIGINT[] NOT NULL,
    candidates           JSONB  NOT NULL,
    computed_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (entity_id, attribute, period),
    -- a value is published if and only if the status is RESOLVED
    CHECK ((status = 'RESOLVED') = (resolved_value IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS reconciliations_status_idx ON reconciliations (status, contradiction_type);

-- ---------------------------------------------------------------------------
-- Phase 2: investigations. The AI never writes to the tables above. It files a
-- proposal here; the deterministic verifier decides; pipeline.py applies it.
-- ---------------------------------------------------------------------------
ALTER TABLE reconciliations ADD COLUMN IF NOT EXISTS investigation_id BIGINT;

CREATE TABLE IF NOT EXISTS investigations (
    id            BIGSERIAL PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('identity', 'claim')),
    subject       JSONB NOT NULL,     -- entity ids / reconciliation id at the time of the run
    subject_key   TEXT NOT NULL,      -- stable key built from record ids (entity ids change on rebuild)
    fingerprint   TEXT NOT NULL,      -- hash of the evidence in scope: same key + fingerprint = nothing new to read
    adapter       TEXT NOT NULL,      -- which model adapter ran
    model         TEXT,
    scripted      BOOLEAN NOT NULL,   -- TRUE = scripted test adapter, NOT a real model
    status        TEXT NOT NULL CHECK (status IN ('running', 'completed')),
    termination   TEXT,               -- why the loop stopped
    outcome       TEXT,               -- applied | rejected | abstained | failed
    proposal      JSONB,
    validation    JSONB,
    steps         INT NOT NULL DEFAULT 0,
    tool_calls    INT NOT NULL DEFAULT 0,
    input_tokens  INT NOT NULL DEFAULT 0,
    output_tokens INT NOT NULL DEFAULT 0,
    cost_usd      NUMERIC(12, 6),     -- estimated from list prices; NULL for scripted runs
    latency_ms    INT,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS investigations_subject_idx ON investigations (subject_key, fingerprint);

-- Execution trace, one row per event, written as the run proceeds.
CREATE TABLE IF NOT EXISTS investigation_events (
    investigation_id BIGINT NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    seq     INT   NOT NULL,
    type    TEXT  NOT NULL,
    payload JSONB NOT NULL,
    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (investigation_id, seq)
);

-- Relationships between records that a verified investigation established.
-- Stored per RECORD so they survive a full re-resolution (entity ids do not).
CREATE TABLE IF NOT EXISTS record_links (
    record_a         BIGINT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
    record_b         BIGINT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
    relationship     TEXT   NOT NULL CHECK (relationship IN ('same_entity', 'distinct', 'successor')),
    basis            TEXT   NOT NULL,     -- third_party | self_reported (who wrote the deciding evidence)
    investigation_id BIGINT NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (record_a, record_b),
    CHECK (record_a < record_b)
);

-- Token accounting: how much of the input was served from / written to the prompt cache.
ALTER TABLE investigations ADD COLUMN IF NOT EXISTS cache_read_tokens  INT NOT NULL DEFAULT 0;
ALTER TABLE investigations ADD COLUMN IF NOT EXISTS cache_write_tokens INT NOT NULL DEFAULT 0;

-- "Which legal entities use this phone / these premises?" (merge guard, incremental path)
CREATE INDEX IF NOT EXISTS source_records_tax_id_idx ON source_records (tax_id) WHERE tax_id IS NOT NULL;

-- What a registry says identifies the legal entity (merge guard: one entity, one registration)
ALTER TABLE source_records ADD COLUMN IF NOT EXISTS registry_id     TEXT;
ALTER TABLE source_records ADD COLUMN IF NOT EXISTS registered_year INT;

-- "Which other phones / premises does this legal entity use?" (merge guard, incremental path)
CREATE INDEX IF NOT EXISTS blocking_keys_record_idx ON blocking_keys (record_id);
