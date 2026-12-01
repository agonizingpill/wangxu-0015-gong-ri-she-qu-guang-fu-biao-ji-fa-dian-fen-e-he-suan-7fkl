"""In-memory stand-in for the psycopg connection used by domain modules.

Supports exactly the SQL shapes the backend emits; unknown shapes raise so tests
fail loudly. Tables mirror migrations 010-050.
"""
import re
from datetime import datetime, timedelta

_TOKEN = re.compile(r"%\([A-Za-z_]+\)s|[A-Za-z_][A-Za-z0-9_.]*|<=|>=|<>|!=|=|<|>|\(|\)|,|\*|\+|%s|'[^']*'|\d+")


def _tokenize(text):
    return _TOKEN.findall(text)


def _col(token):
    return token.split(".", 1)[1] if "." in token else token


def _hours(n):
    return timedelta(hours=int(n))


class FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class FakeConn:
    def __init__(self):
        self.tables = {
            "power_branches": [],
            "generation_periods": [],
            "meter_swaps": [],
            "generation_intervals": [],
            "gap_estimates": [],
            "gap_estimate_sources": [],
            "reference_blackouts": [],
            "generation_shares": [],
            "allocation_closures": [],
            "allocation_slips": [],
            "allocation_meter_bridges": [],
            "jobs": [],
            "users": [],
            "audit_events": [],
            "schema_migrations": [],
        }
        self._job_id = 0
        self._blackout_id = 0
        self._user_id = 0
        self._audit_id = 0
        self._last_sql = ""

    def transaction(self):
        class _Ctx:
            def __enter__(inner):
                return self

            def __exit__(inner, *exc):
                return False

        return _Ctx()

    # -- WHERE evaluation --------------------------------------------------
    def _predicate(self, row, tokens, i, params, pidx):
        left = _col(tokens[i])
        op = tokens[i + 1]
        if i + 1 < len(tokens) and tokens[i + 1] == "+":
            # starts_at + slots * interval '1 hour' <op> %s
            assert tokens[i + 2] == "slots" and tokens[i + 3] == "*"
            assert tokens[i + 4].upper() == "INTERVAL"
            cmp_op = tokens[i + 6]
            value = params[pidx]
            pidx += 1
            actual = row.get(left) + _hours(row["slots"])
            ok = {"<": actual < value, ">": actual > value,
                  "<=": actual <= value, ">=": actual >= value}[cmp_op]
            return ok, pidx, i + 8
        if op in ("IS",):
            nullish = tokens[i + 2]
            negate = nullish == "NOT"
            if negate:
                nullish = tokens[i + 3]
            assert nullish == "NULL"
            is_null = row.get(left) is None
            ok = (not is_null) if negate else is_null
            return ok, pidx, i + (4 if negate else 3)
        if op.upper() == "IN":
            assert tokens[i + 2] == "("
            j = i + 3
            values = []
            while tokens[j] != ")":
                if tokens[j] == "%s":
                    values.append(params[pidx])
                    pidx += 1
                elif tokens[j] != ",":
                    values.append(int(tokens[j]))
                j += 1
            return row.get(left) in values, pidx, j + 1
        actual = row.get(left)
        if tokens[i + 2] == "%s":
            value = params[pidx]
            pidx += 1
        else:
            literal = tokens[i + 2]
            value = int(literal) if literal.lstrip("-").isdigit() else literal.strip("'")
        if actual is None:
            cmp = False
        elif op == "=":
            cmp = actual == value
        elif op in ("<>", "!="):
            cmp = actual != value
        elif op == "<":
            cmp = actual < value
        elif op == "<=":
            cmp = actual <= value
        elif op == ">":
            cmp = actual > value
        else:
            cmp = actual >= value
        return cmp, pidx, i + 3

    def _matches(self, row, where, params):
        tokens = _tokenize(where)
        i, pidx = 0, 0
        while i < len(tokens):
            if tokens[i].upper() in {"AND", "OR"}:
                i += 1
                continue
            ok, pidx, i = self._predicate(row, tokens, i, params, pidx)
            if not ok:
                return False
        return True

    # -- ORDER / LIMIT -----------------------------------------------------
    @staticmethod
    def _order(rows, rest_upper, rest):
        if "ORDER BY" not in rest_upper:
            return
        segment = rest.split("ORDER BY", 1)[1].split("LIMIT")[0]
        for key in reversed([k.strip() for k in segment.split(",")]):
            reverse = key.upper().endswith(" DESC")
            name = key.split()[0].split(".")[-1]
            rows.sort(key=lambda r: (r.get(name) is None, r.get(name)), reverse=reverse)

    @staticmethod
    def _limit(rows, rest, params):
        upper = rest.upper()
        if "LIMIT %s" in upper:
            return rows[: int(params[-1])]
        match = re.search(r"LIMIT (\d+)", upper)
        return rows[: int(match.group(1))] if match else rows

    # -- entry point -------------------------------------------------------
    def execute(self, sql, params=None):
        params = tuple(params or ())
        norm = " ".join(sql.split())
        upper = norm.upper()
        self._last_sql = norm

        if upper.startswith("SELECT PG_ADVISORY"):
            return FakeResult([])
        if upper.startswith("SELECT NAME FROM SCHEMA_MIGRATIONS"):
            return FakeResult([dict(r) for r in self.tables["schema_migrations"]])
        if upper.startswith("INSERT INTO"):
            return self._insert(norm, params)
        if upper.startswith("UPDATE"):
            return self._update(norm, params)
        if upper.startswith("DELETE FROM"):
            table = norm.split()[2]
            where = norm.split("WHERE", 1)[1]
            for row in list(self.tables[table]):
                if self._matches(row, where, params):
                    self.tables[table].remove(row)
            return FakeResult([])

        if "FROM GAP_ESTIMATES E JOIN GENERATION_PERIODS P" in upper:
            return self._quarantine_candidates(params)
        if "JOIN GENERATION_PERIODS P" in upper:
            return self._feature_samples(params)
        if "LEFT JOIN GAP_ESTIMATES E" in upper:
            return self._intervals_with_estimates(params, norm)
        if "FROM JOBS WHERE STATUS='QUEUED'" in upper:
            rows = [dict(r) for r in self.tables["jobs"] if r["status"] == "queued"]
            rows.sort(key=lambda r: r["id"])
            return FakeResult(rows[:1])
        if "FROM GAP_ESTIMATE_SOURCES" in upper:
            return self._sources_query(norm, params)
        if "FROM GAP_ESTIMATES WHERE" in upper:
            return self._simple_select(norm, params)
        if "FROM ALLOCATION_CLOSURES" in upper or "FROM ALLOCATION_SLIPS" in upper \
                or "FROM ALLOCATION_METER_BRIDGES" in upper:
            return self._simple_select(norm, params)
        if upper.startswith("SELECT 1 "):
            return self._select_exists(norm, params)
        return self._simple_select(norm, params)

    def _sources_query(self, norm, params):
        where, rest = self._split_where(norm)
        rows = [dict(r) for r in self.tables["gap_estimate_sources"]
                if self._matches(r, where, params)]
        self._order(rows, rest.upper(), rest)
        return FakeResult(self._limit(rows, rest, params))

    def _select_exists(self, norm, params):
        after_from = norm.split("FROM", 1)[1]
        table = after_from.split()[0]
        if "WHERE" in norm:
            where, rest = self._split_where(norm)
            rows = [dict(r) for r in self.tables[table] if self._matches(r, where, params)]
        else:
            where, rest = "", after_from
            rows = [dict(r) for r in self.tables[table]]
        self._order(rows, rest.upper(), rest)
        rows = self._limit(rows, rest, params)
        return FakeResult(rows[:1])

    def _split_where(self, norm):
        tail = norm.split("WHERE", 1)[1]
        for stop in (" ORDER BY", " LIMIT", " FOR UPDATE", " FOR SHARE"):
            tail = tail.replace(stop.upper(), stop)
        where = tail
        rest = ""
        for stop in (" ORDER BY", " LIMIT", " FOR UPDATE", " FOR SHARE"):
            if stop in tail:
                left, right = tail.split(stop, 1)
                where, rest = left, stop + right
                break
        return where, rest

    def _simple_select(self, norm, params):
        after_from = norm.split("FROM", 1)[1]
        table = after_from.split()[0]
        if "WHERE" in norm:
            where, rest = self._split_where(norm)
            rows = [dict(r) for r in self.tables[table] if self._matches(r, where, params)]
        else:
            rest = after_from
            rows = [dict(r) for r in self.tables[table]]
        self._order(rows, rest.upper(), rest)
        rows = self._limit(rows, rest, params)
        return FakeResult(rows)

    # -- inserts -----------------------------------------------------------
    @staticmethod
    def _split_columns(text):
        cols, depth, current = [], 0, []
        for ch in text:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                cols.append("".join(current).strip())
                current = []
            else:
                current.append(ch)
        if current:
            cols.append("".join(current).strip())
        return cols

    def _insert(self, norm, params):
        upper = norm.upper()
        table = norm.split()[2].split("(", 1)[0]
        conflict_none = "ON CONFLICT DO NOTHING" in upper
        conflict_update = "ON CONFLICT" in upper and "DO UPDATE" in upper
        returning = "RETURNING" in upper
        open_paren = norm.index("(")
        depth = 0
        for pos in range(open_paren, len(norm)):
            depth += norm[pos] == "("
            depth -= norm[pos] == ")"
            if depth == 0:
                close_paren = pos
                break
        cols = self._split_columns(norm[open_paren + 1:close_paren])
        values_clause = norm[norm.upper().index(" VALUES ") + 8:]
        value_open = values_clause.index("(")
        depth = 0
        for pos in range(value_open, len(values_clause)):
            depth += values_clause[pos] == "("
            depth -= values_clause[pos] == ")"
            if depth == 0:
                value_close = pos
                break
        raw_values = self._split_columns(values_clause[value_open + 1:value_close])
        row, pidx = {}, 0
        named = isinstance(params, dict)
        for col, token in zip(cols, raw_values):
            token = token.strip()
            if token == "%s":
                row[col] = params[pidx]
                pidx += 1
            elif token.startswith("%(") and token.endswith(")s"):
                key = token[2:-2]
                row[col] = params[key] if named else params[pidx]
                if not named:
                    pidx += 1
            elif token.upper() == "NULL":
                row[col] = None
            elif token == "now()":
                row[col] = datetime.utcnow()
            else:
                row[col] = token.strip("'")
        if not named:
            assert pidx == len(params), (cols, raw_values, params)

        if table == "jobs":
            self._job_id += 1
            payload = row["payload"]
            payload = getattr(payload, "obj", payload)
            row = {"id": self._job_id, "kind": row["kind"], "payload": payload,
                   "status": "queued", "result": None, "error": None,
                   "created_at": datetime.utcnow(), "completed_at": None}
            self.tables[table].append(row)
            return FakeResult([{k: row[k] for k in ("id", "kind", "status")}])
        if table == "reference_blackouts":
            self._blackout_id += 1
            row["id"] = self._blackout_id
            row.setdefault("created_at", datetime.utcnow())
        if table == "users":
            self._user_id += 1
            row["id"] = self._user_id
            row.setdefault("active", True)
        if table == "audit_events":
            self._audit_id += 1
            row["id"] = self._audit_id
        if table == "generation_periods":
            row.setdefault("status", "collecting")
        if table == "gap_estimates":
            row.setdefault("status", "active")
            row.setdefault("feature_set", "irradiation_reference")
            row.setdefault("suspended_reason", None)

        existing = self._conflict_row(table, row, norm)
        if existing is not None and (conflict_none or conflict_update):
            if conflict_update:
                targets = self._conflict_targets(norm)
                for c in cols:
                    if c not in targets:
                        existing[c] = row[c]
            return FakeResult([dict(existing)] if returning else [])
        self.tables[table].append(row)
        return FakeResult([dict(row)] if returning else [])

    def _conflict_targets(self, norm):
        segment = norm[norm.upper().index("ON CONFLICT"):]
        if "(" not in segment:
            return self._primary_keys(segment.split()[2])
        inside = segment[segment.index("(") + 1:segment.index(")")]
        return [c.strip() for c in inside.split(",")]

    def _conflict_row(self, table, row, norm):
        if "ON CONFLICT" not in norm.upper():
            return None
        keys = self._conflict_targets(norm)
        for other in self.tables[table]:
            if all(other.get(k) == row.get(k) for k in keys):
                return other
        return None

    @staticmethod
    def _primary_keys(table):
        return {
            "power_branches": ["code"],
            "generation_periods": ["code"],
            "generation_intervals": ["period_code", "slot"],
            "meter_swaps": ["period_code", "slot"],
            "gap_estimates": ["period_code", "slot"],
        }.get(table, ["code"])

    # -- updates -----------------------------------------------------------
    def _update(self, norm, params):
        upper = norm.upper()
        table = norm.split()[1]
        set_text = norm[upper.index(" SET ") + 5: upper.index(" WHERE ")]
        where = norm[upper.index(" WHERE ") + 7:].split("RETURNING")[0].strip()
        assignments = [a.strip() for a in set_text.split(",")]
        set_values, pidx = [], 0
        for assign in assignments:
            col, _, expr = assign.partition("=")
            expr = expr.strip()
            if expr == "%s":
                set_values.append((col.strip(), params[pidx]))
                pidx += 1
            elif expr.upper() == "NULL":
                set_values.append((col.strip(), None))
            elif expr == "now()":
                set_values.append((col.strip(), datetime.utcnow()))
            else:
                set_values.append((col.strip(), expr.strip("'")))
        rest_params = params[pidx:]
        returning = "RETURNING" in upper
        out = []
        for row in self.tables[table]:
            if not self._matches(row, where, rest_params):
                continue
            for col, value in set_values:
                row[col] = value
            out.append(dict(row))
        return FakeResult(out if returning else [])

    # -- special queries ---------------------------------------------------
    def _feature_samples(self, params):
        branch_code, regime, before = params
        rows = []
        for iv in self.tables["generation_intervals"]:
            period = next(p for p in self.tables["generation_periods"] if p["code"] == iv["period_code"])
            if period["branch_code"] != branch_code or iv["source"] != "normal" or iv["regime"] != regime:
                continue
            observed = period["starts_at"] + _hours(iv["slot"])
            if observed >= before:
                continue
            rows.append({"code": period["code"], "slot": iv["slot"], "observed_at": observed,
                         "irradiation_wm2": iv["irradiation_wm2"], "reference_wh": iv["reference_wh"],
                         "generated_wh": iv["generated_wh"]})
        rows.sort(key=lambda r: (r["observed_at"], r["code"], r["slot"]), reverse=True)
        return FakeResult(rows[:192])

    def _quarantine_candidates(self, params):
        # Mirrors the real SQL: blackout keyed by a reference branch, joined through
        # power_branches.reference_branch to the generation branches that use it.
        reference_branch, feature_set = params
        generation_branches = {
            b["code"] for b in self.tables["power_branches"]
            if b["reference_branch"] == reference_branch
        }
        periods = {p["code"]: p for p in self.tables["generation_periods"]}
        rows = []
        for est in self.tables["gap_estimates"]:
            period = periods[est["period_code"]]
            if (period["branch_code"] in generation_branches and period["status"] == "collecting"
                    and est["status"] == "active" and est["feature_set"] == feature_set):
                rows.append({"period_code": est["period_code"], "slot": est["slot"],
                             "feature_set": est["feature_set"], "status": est["status"]})
        return FakeResult(rows)

    def _intervals_with_estimates(self, params, sql=None):
        period_code = params[0]
        # honor simple "expr AS alias" projections used by settlement and listing
        statement = sql or self._last_sql
        select_part = statement.split("SELECT", 1)[1].split("FROM", 1)[0]
        aliases = {}
        for projection in [p.strip() for p in self._split_columns(select_part)]:
            tokens = projection.split()
            upper_proj = projection.upper()
            if upper_proj.startswith("COALESCE("):
                inner = projection[projection.index("(") + 1:projection.index(")")]
                first = inner.split(",")[0].strip()
                source = ("e_" if first.startswith("e.") else "") + first.split(".")[-1]
                aliases[tokens[-1]] = ("coalesce", source)
            elif len(tokens) >= 3 and tokens[-2].upper() == "AS":
                expr = tokens[-3]
                source = ("e_" if expr.startswith("e.") else "") + expr.split(".")[-1]
                aliases[tokens[-1]] = ("col", source)
            else:
                name = tokens[0]
                if name.startswith("e."):
                    base = name.split(".")[-1]
                    aliases[base] = ("col", "e_" + base)
                else:
                    base = name.split(".")[-1]
                    aliases[base] = ("col", base)
        estimates = {(e["period_code"], e["slot"]): e for e in self.tables["gap_estimates"]}
        out = []
        for iv in self.tables["generation_intervals"]:
            if iv["period_code"] != period_code:
                continue
            row = dict(iv)
            est = estimates.get((iv["period_code"], iv["slot"]))
            if est is None:
                row.update(e_generated_wh=None, e_status="active",
                           e_feature_set=None, e_suspended_reason=None)
            else:
                row.update(e_generated_wh=est["generated_wh"], e_status=est["status"],
                           e_feature_set=est["feature_set"],
                           e_suspended_reason=est["suspended_reason"])
            projected = {}
            for alias, (kind, source) in aliases.items():
                if kind == "coalesce":
                    value = row.get(source)
                    projected[alias] = value if value is not None else "active"
                else:
                    projected[alias] = row.get(source)
            out.append(projected)
        out.sort(key=lambda r: r.get("slot", 0))
        return FakeResult(out)
