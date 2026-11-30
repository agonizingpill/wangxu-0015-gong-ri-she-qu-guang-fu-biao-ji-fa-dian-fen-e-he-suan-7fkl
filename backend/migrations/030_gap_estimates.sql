CREATE TABLE gap_estimates (
    period_code text NOT NULL,
    slot smallint NOT NULL,
    generated_wh integer NOT NULL CHECK (generated_wh >= 0),
    training_samples smallint NOT NULL CHECK (training_samples >= 8),
    training_digest text NOT NULL CHECK (length(training_digest)=64),
    training_medae_wh double precision NOT NULL CHECK (training_medae_wh >= 0),
    FOREIGN KEY (period_code, slot) REFERENCES generation_intervals(period_code, slot),
    PRIMARY KEY (period_code, slot)
);
