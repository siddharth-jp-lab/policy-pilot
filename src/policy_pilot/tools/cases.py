"""Read-only access to the disputes case database (SQLite)."""

from __future__ import annotations

import re
import sqlite3
from datetime import date

from policy_pilot.config import get_settings
from policy_pilot.tools.calendar import business_days_between

MAX_ROWS = 50


def _connect() -> sqlite3.Connection:
    path = get_settings().case_db
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum)\b", re.I
)


def run_sql(sql: str, limit: int = MAX_ROWS) -> dict:
    """Run one read-only SELECT. Returns columns, rows (capped) and a row count."""
    stripped = sql.strip().rstrip(";")
    if ";" in stripped:
        return {"error": "only one statement is allowed"}
    if not re.match(r"^\s*(select|with)\b", stripped, re.I) or _FORBIDDEN.search(stripped):
        return {"error": "only read-only SELECT queries are allowed"}
    try:
        with _connect() as conn:
            cur = conn.execute(stripped)
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(limit + 1)
    except sqlite3.Error as exc:
        return {"error": f"sqlite error: {exc}"}
    truncated = len(rows) > limit
    return {
        "columns": cols,
        "rows": [list(r) for r in rows[:limit]],
        "truncated": truncated,
    }


def schema() -> str:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL"
        ).fetchall()
    return "\n".join(r[0] for r in rows)


def _d(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def case_lookup(case_id: str) -> dict:
    """Everything about one case plus derived timing facts."""
    case_id = case_id.strip().upper()
    with _connect() as conn:
        case = conn.execute("SELECT * FROM dispute_cases WHERE case_id=?", (case_id,)).fetchone()
        if not case:
            return {"error": f"case {case_id} not found"}
        case = dict(case)
        acct = conn.execute(
            "SELECT * FROM accounts WHERE account_id=?", (case["account_id"],)
        ).fetchone()
        txn = conn.execute(
            "SELECT * FROM transactions WHERE txn_id=?", (case["txn_id"],)
        ).fetchone()
        events = conn.execute(
            "SELECT event_date, event_type, actor, detail FROM case_events WHERE case_id=? "
            "ORDER BY event_date, event_id",
            (case_id,),
        ).fetchall()
        letters = conn.execute(
            "SELECT template_id, template_version, sent_date, channel FROM letters WHERE case_id=? "
            "ORDER BY sent_date",
            (case_id,),
        ).fetchall()
        chargebacks = conn.execute(
            "SELECT * FROM chargebacks WHERE case_id=?", (case_id,)
        ).fetchall()
        customer = conn.execute(
            "SELECT customer_id, digital_banking_enrolled, digital_enrolled_date, customer_since "
            "FROM customers WHERE customer_id=?",
            (case["customer_id"],),
        ).fetchone()
        stmt = None
        if txn:
            stmt = conn.execute(
                "SELECT period_end, sent_date FROM statements WHERE account_id=? AND period_end>=? "
                "ORDER BY period_end LIMIT 1",
                (case["account_id"], txn["txn_date"]),
            ).fetchone()

    notice = _d(case.get("notice_date"))
    derived: dict = {}
    pc = _d(case.get("provisional_credit_date"))
    det = _d(case.get("determination_date"))
    if notice and pc:
        derived["business_days_notice_to_provisional_credit"] = business_days_between(notice, pc)
        derived["calendar_days_notice_to_provisional_credit"] = (pc - notice).days
    if notice and det:
        derived["business_days_notice_to_determination"] = business_days_between(notice, det)
        derived["calendar_days_notice_to_determination"] = (det - notice).days
    sent = _d(case.get("statement_sent_date"))
    if notice and sent:
        derived["calendar_days_statement_sent_to_notice"] = (notice - sent).days
    if txn and acct:
        t = _d(txn["txn_date"])
        first = _d(acct["first_deposit_date"])
        if t and first:
            derived["days_first_deposit_to_transaction"] = (t - first).days
            derived["transaction_within_30_days_of_first_deposit"] = 0 <= (t - first).days <= 30
    if stmt:
        derived["first_statement_after_transaction"] = dict(stmt)
    return {
        "case": case,
        "account": dict(acct) if acct else None,
        "transaction": dict(txn) if txn else None,
        "customer": dict(customer) if customer else None,
        "events": [dict(e) for e in events],
        "letters": [dict(x) for x in letters],
        "chargebacks": [dict(x) for x in chargebacks],
        "derived": derived,
        "note": (
            "Derived business-day counts exclude weekends and Federal Reserve holidays and "
            "count days after the start date. The case row's own flags (new_account, "
            "timely_notice, initial_period_business_days) are system values; check them "
            "against the transaction, account and statement data."
        ),
    }
