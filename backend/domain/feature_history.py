"""Select only earlier, measured hours from the target branch and illumination regime."""
from datetime import timedelta
from hashlib import sha256
import json


def samples(conn, period, target):
    before = period["starts_at"] + timedelta(hours=target["slot"])
    return conn.execute(
        "SELECT p.code, i.slot, i.irradiation_wm2, i.reference_wh, i.generated_wh "
        "FROM generation_intervals i JOIN generation_periods p ON p.code=i.period_code "
        "WHERE p.branch_code=%s AND i.source='normal' AND i.regime=%s "
        "AND p.starts_at + i.slot * interval '1 hour'<%s "
        "ORDER BY p.starts_at DESC, i.slot DESC LIMIT 192",
        (period["branch_code"], target["regime"], before),
    ).fetchall()


def digest(rows):
    content = json.dumps(rows, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    return sha256(content.encode()).hexdigest()
