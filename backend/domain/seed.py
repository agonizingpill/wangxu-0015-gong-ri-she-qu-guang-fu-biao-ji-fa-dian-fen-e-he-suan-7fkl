"""Synthetic east-array observations including one spurious historical production pulse."""
def seed(conn):
    conn.execute(
        "INSERT INTO power_branches(code,label,rated_hour_wh) "
        "VALUES ('ROOF-REF','Community center stable reference feeder',30000) ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO power_branches(code,label,reference_branch,rated_hour_wh) "
        "VALUES ('ROOF-EAST','Two-block east photovoltaic branch','ROOF-REF',12000) ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO generation_periods(code,branch_code,first_meter_serial,starts_at,slots) "
        "VALUES ('HIST-AUG-EAST','ROOF-EAST','EM-100','2025-08-01 00:00:00+00',16) ON CONFLICT DO NOTHING"
    )
    counter = 20_000
    for i in range(16):
        sun = 100 + 23 * i
        feeder = 300 + (83 * i) % 470
        generated = 20 + 2 * sun + 3 * feeder + (3000 if i == 7 else 0) + (i % 3 - 1)
        conn.execute(
            "INSERT INTO generation_intervals(period_code,slot,irradiation_wm2,reference_wh,regime,source,"
            "first_meter,last_meter,opening_wh,closing_wh,generated_wh) "
            "VALUES ('HIST-AUG-EAST',%s,%s,%s,'direct','normal','EM-100','EM-100',%s,%s,%s) ON CONFLICT DO NOTHING",
            (i, sun, feeder, counter, counter + generated, generated),
        )
        counter += generated
