from conftest import requires_data

from policy_pilot.tools.cases import case_lookup, run_sql


def test_sql_guard_rejects_writes():
    assert "error" in run_sql("DELETE FROM dispute_cases")
    assert "error" in run_sql("SELECT 1; DROP TABLE x")


@requires_data
def test_case_lookup_derives_business_days_and_new_account():
    late = case_lookup("HL-2021-005253")
    assert late["derived"]["business_days_notice_to_provisional_credit"] == 13
    new_acct = case_lookup("HL-2025-000139")
    assert new_acct["derived"]["transaction_within_30_days_of_first_deposit"] is True


@requires_data
def test_sql_select_works():
    r = run_sql("SELECT count(*) AS n FROM dispute_cases")
    assert r["rows"][0][0] > 8000
