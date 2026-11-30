CREATE TABLE meter_swaps (
    period_code text NOT NULL REFERENCES generation_periods(code),
    slot smallint NOT NULL CHECK (slot >= 0),
    old_meter text NOT NULL,
    new_meter text NOT NULL,
    old_final_wh bigint,
    new_opening_wh bigint,
    work_order text UNIQUE,
    verified_by text REFERENCES users(username),
    PRIMARY KEY (period_code, slot),
    UNIQUE (period_code, new_meter),
    CHECK (old_meter <> new_meter),
    CHECK (
        (old_final_wh IS NULL AND new_opening_wh IS NULL AND work_order IS NULL AND verified_by IS NULL)
        OR
        (old_final_wh IS NOT NULL AND new_opening_wh IS NOT NULL
            AND old_final_wh >= 0 AND new_opening_wh >= 0 AND work_order IS NOT NULL AND verified_by IS NOT NULL)
    )
);

CREATE TABLE generation_intervals (
    period_code text NOT NULL REFERENCES generation_periods(code),
    slot smallint NOT NULL CHECK (slot >= 0),
    irradiation_wm2 integer NOT NULL CHECK (irradiation_wm2 BETWEEN 0 AND 2000),
    reference_wh integer NOT NULL CHECK (reference_wh >= 0),
    regime text NOT NULL CHECK (regime IN ('diffuse', 'direct')),
    source text NOT NULL CHECK (source IN ('normal', 'swap', 'missing')),
    first_meter text NOT NULL,
    last_meter text NOT NULL,
    opening_wh bigint,
    closing_wh bigint,
    generated_wh integer,
    PRIMARY KEY (period_code, slot),
    CHECK (
        (source = 'missing' AND opening_wh IS NULL AND closing_wh IS NULL AND generated_wh IS NULL AND first_meter=last_meter)
        OR
        (source IN ('normal', 'swap') AND opening_wh IS NOT NULL AND closing_wh IS NOT NULL
            AND generated_wh IS NOT NULL AND opening_wh >= 0 AND closing_wh >= 0 AND generated_wh >= 0)
    ),
    CHECK (source <> 'swap' OR first_meter <> last_meter),
    CHECK (source <> 'normal' OR (first_meter = last_meter AND closing_wh - opening_wh = generated_wh))
);
