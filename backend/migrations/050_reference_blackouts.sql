-- Reference feeder readings can be declared untrustworthy for a UTC time window.
-- Gap estimates whose training basis or target hour touches such a window are
-- suspended until they are recomputed from irradiation alone.
CREATE TABLE reference_blackouts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reference_branch text NOT NULL REFERENCES power_branches(code),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    reason text,
    registered_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (ends_at > starts_at)
);
CREATE INDEX reference_blackouts_branch_hours
    ON reference_blackouts(reference_branch, starts_at, ends_at);

ALTER TABLE gap_estimates
    ADD COLUMN status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended')),
    ADD COLUMN feature_set text NOT NULL DEFAULT 'irradiation_reference'
        CHECK (feature_set IN ('irradiation_reference', 'irradiation_only')),
    ADD COLUMN suspended_reason text
        CHECK (suspended_reason IS NULL OR suspended_reason IN
               ('blackout_overlap', 'unverifiable_basis'));

ALTER TABLE gap_estimates
    ADD CHECK (
        (status = 'active' AND suspended_reason IS NULL)
        OR (status = 'suspended' AND suspended_reason IS NOT NULL)
    );

-- Reproducible basis of every stored estimate: the target hour itself and
-- every measured training hour the model actually consumed.
CREATE TABLE gap_estimate_sources (
    period_code text NOT NULL,
    slot smallint NOT NULL,
    source_kind text NOT NULL CHECK (source_kind IN ('target', 'training')),
    observed_at timestamptz NOT NULL,
    irradiation_wm2 integer NOT NULL,
    reference_wh integer,
    generated_wh integer,
    PRIMARY KEY (period_code, slot, source_kind, observed_at),
    FOREIGN KEY (period_code, slot) REFERENCES gap_estimates(period_code, slot) ON DELETE CASCADE
);
CREATE INDEX gap_estimate_sources_hours
    ON gap_estimate_sources(observed_at);
