from policy_pilot.ingest.parsers import _reflow_plain, clean_paged_text


def test_rows_split_across_pages_are_rejoined():
    text = "\n".join(
        [
            "| ID | Response | Owner | Due |",
            "| F-2 | Management agrees. We will implement a daily | Luis Carvajal | 2018-07-31 |",
            "CT-2018-01 v1 · Uncontrolled when printed",
            "Harborline Bank, N.A. — Internal Use Only",
            "|  | aging and deadline review huddle. |  |  |",
            "| F-3 | Next finding | Ifeoma Adeyemi | 2018-09-30 |",
            "CT-2018-01 v1 · Uncontrolled when printed",
            "Harborline Bank, N.A. — Internal Use Only",
            "x",
            "CT-2018-01 v1 · Uncontrolled when printed",
            "Harborline Bank, N.A. — Internal Use Only",
        ]
    )
    out = clean_paged_text(text)
    assert (
        "| F-2 | Management agrees. We will implement a daily aging and deadline review huddle. |"
        in out
    )
    assert "Uncontrolled when printed" not in out


def test_markdown_separator_rows_are_dropped():
    out = clean_paged_text("| a | b |\n|---|---|\n| 1 | 2 |")
    assert out.splitlines() == ["| a | b |", "| 1 | 2 |"]


def test_email_reflow_joins_wrapped_lines():
    body = "Harborline's internal target is to decide and post provisional credit by the\n7th business day after the notice of error.\n\n1. log the notice\n2. decide"
    out = _reflow_plain(body).splitlines()
    assert out[0].endswith("by the 7th business day after the notice of error.")
    assert out[1] == "1. log the notice"
