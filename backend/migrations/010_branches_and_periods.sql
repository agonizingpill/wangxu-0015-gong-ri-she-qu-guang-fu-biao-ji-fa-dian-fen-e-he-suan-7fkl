CREATE TABLE power_branches (
    code text PRIMARY KEY,
    label text NOT NULL,
    reference_branch text REFERENCES power_branches(code),
    rated_hour_wh integer NOT NULL CHECK (rated_hour_wh BETWEEN 1 AND 100000000),
    CHECK (code <> reference_branch)
);

CREATE TABLE generation_periods (
    code text PRIMARY KEY,
    branch_code text NOT NULL REFERENCES power_branches(code),
    first_meter_serial text NOT NULL,
    starts_at timestamptz NOT NULL,
    slots smallint NOT NULL CHECK (slots BETWEEN 1 AND 744),
    status text NOT NULL DEFAULT 'collecting' CHECK (status IN ('collecting', 'closed')),
    UNIQUE (branch_code, starts_at)
);
