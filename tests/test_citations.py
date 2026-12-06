from datetime import date

from test_store_lifecycle import _row

from policy_pilot.citations import CitationChecker, normalize
from policy_pilot.store import Store

POLICY = (
    "4.2 Timely notice\nA customer's notice of error is timely if Harborline receives it no later "
    "than 60 days after we sent the periodic statement on which the error first appeared.\n"
    "| F-2 | Management agrees. | Luis Carvajal | 2018-07-31 |"
)


def _store(tmp_state):
    st = Store(tmp_state / "c.sqlite")
    st.upsert_version(_row("POL-001@4", "POL-001", 4, "2025-01-15", text=POLICY))
    st.upsert_version(
        _row(
            "POL-001@3",
            "POL-001",
            3,
            "2022-03-01",
            effective_to="2025-01-15",
            text="Old text about 45 days.",
        )
    )
    st.upsert_version(_row("CPS-SOP-201@1", "CPS-SOP-201", 1, "2023-06-05", text=POLICY))
    return st


def test_exact_quote_is_returned_verbatim(tmp_state):
    cc = CitationChecker(_store(tmp_state))
    got, problems = cc.verify(
        [
            {
                "doc_id": "POL-001",
                "version": 4,
                "quote": "a customer’s notice of error is timely if Harborline receives it",
            }
        ],
        date(2026, 11, 23),
    )
    assert not problems
    assert got[0].quote == "A customer's notice of error is timely if Harborline receives it"


def test_wrong_version_is_corrected(tmp_state):
    cc = CitationChecker(_store(tmp_state))
    got, problems = cc.verify(
        [
            {
                "doc_id": "POL-001",
                "version": 3,
                "quote": "no later than 60 days after we sent the periodic statement",
            }
        ],
        date(2026, 11, 23),
    )
    assert got[0].version == 4 and got[0].status == "version_corrected"
    assert problems


def test_unknown_quote_is_dropped(tmp_state):
    cc = CitationChecker(_store(tmp_state))
    got, problems = cc.verify(
        [
            {
                "doc_id": "POL-001",
                "version": 4,
                "quote": "Customers have 90 days to dispute any charge whatsoever.",
            }
        ],
        date(2026, 11, 23),
    )
    assert got == [] and problems


def test_expansion_adds_documents_with_the_same_sentence(tmp_state):
    st = _store(tmp_state)
    cc = CitationChecker(st)
    got, _ = cc.verify(
        [
            {
                "doc_id": "POL-001",
                "version": 4,
                "quote": "A customer's notice of error is timely if Harborline receives it "
                "no later than 60 days after we sent the periodic statement",
            }
        ],
        date(2026, 11, 23),
    )
    expanded = cc.expand(got, date(2026, 11, 23))
    assert {(c.doc_id, c.version) for c in expanded} == {("POL-001", 4), ("CPS-SOP-201", 1)}


def test_markdown_marks_are_ignored():
    assert normalize("Submit to queue **FRAUD-ELDER-INTAKE**.") == normalize(
        "Submit to queue FRAUD-ELDER-INTAKE."
    )


def test_shorten_quote_keeps_a_verbatim_prefix():
    from policy_pilot.citations import MAX_QUOTE, shorten_quote

    table = "\n".join(f"| Field {i} | Value {i} |" for i in range(60))
    short = shorten_quote(table)
    assert len(short) <= MAX_QUOTE
    assert table.startswith(short)
    assert short.endswith("|")
    assert shorten_quote("A short sentence.") == "A short sentence."
