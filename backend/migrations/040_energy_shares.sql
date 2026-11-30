CREATE TABLE generation_shares (
    period_code text NOT NULL REFERENCES generation_periods(code),
    member_code text NOT NULL,
    agreement_ref text NOT NULL,
    basis_points integer NOT NULL CHECK (basis_points BETWEEN 1 AND 10000),
    PRIMARY KEY (period_code, member_code),
    UNIQUE (period_code, agreement_ref)
);

CREATE TABLE allocation_closures (
    period_code text PRIMARY KEY REFERENCES generation_periods(code),
    total_wh bigint NOT NULL CHECK (total_wh >= 0),
    estimated_wh bigint NOT NULL CHECK (estimated_wh >= 0),
    bridged_wh bigint NOT NULL CHECK (bridged_wh >= 0),
    sealed_by text NOT NULL REFERENCES users(username),
    CHECK (estimated_wh + bridged_wh <= total_wh)
);

CREATE TABLE allocation_slips (
    period_code text NOT NULL REFERENCES allocation_closures(period_code),
    member_code text NOT NULL,
    basis_points integer NOT NULL CHECK (basis_points BETWEEN 1 AND 10000),
    allocated_wh bigint NOT NULL CHECK (allocated_wh >= 0),
    PRIMARY KEY (period_code, member_code),
    FOREIGN KEY (period_code, member_code) REFERENCES generation_shares(period_code, member_code)
);

CREATE TABLE allocation_meter_bridges (
    period_code text NOT NULL REFERENCES allocation_closures(period_code),
    first_slot smallint NOT NULL CHECK (first_slot >= 0),
    last_slot smallint NOT NULL CHECK (last_slot >= first_slot),
    meter_serial text NOT NULL,
    generated_wh bigint NOT NULL CHECK (generated_wh >= 0),
    PRIMARY KEY (period_code, first_slot)
);
