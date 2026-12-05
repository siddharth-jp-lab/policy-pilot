from datetime import date

from policy_pilot.ingest.corpus import family_of, find_expiry
from policy_pilot.ingest.metadata import (
    doc_id_from_filename,
    doc_type_for,
    extract_meta,
    parse_date,
    version_from_filename,
)

DOC_CONTROL = """CPS-SOP-211 — Provisional Credit
Document Control
| Field | Value |
| Document ID | CPS-SOP-211 |
| Version | 2.0 |
| Status | Active |
| Effective Date | 2025-01-15 |
| Replaces | DOP-211 |
| Supersedes | CPS-SOP-211 v1.0 dated 2023-06-05 |
1 Purpose
"""

WIKI = """Posting provisional credit - OpsWiki - Harborline
WI-014 — Posting provisional credit
Type: Work instruction System(s): ClaimTrack Owner: Darnell Price Version: 1 Effective/issued date: 2017-04-01 Status at issue: Active
"""


def test_doc_control_table():
    m = extract_meta(DOC_CONTROL)
    assert (m.doc_id, m.version, m.effective) == ("CPS-SOP-211", 2, date(2025, 1, 15))
    assert m.replaces == "DOP-211"


def test_wiki_inline_meta_and_title_line_id():
    m = extract_meta(WIKI)
    assert m.doc_id == "WI-014"
    assert m.version == 1
    assert m.effective == date(2017, 4, 1)


def test_version_effective_line():
    m = extract_meta(
        "TERMS-DAA\nDeposit Account Agreement\nVersion 2 — Effective January 1, 2019\n"
    )
    assert m.version == 2 and m.effective == date(2019, 1, 1)


def test_parse_date_formats():
    assert parse_date("April 1, 2019") == date(2019, 4, 1)
    assert parse_date("Fri, 03 Sep 2021 09:14:00 -0500") == date(2021, 9, 3)
    assert parse_date("2026-11-25") == date(2026, 11, 25)


def test_filename_helpers():
    assert doc_id_from_filename("DOP-211 Provisional Credit v2.docx") == "DOP-211"
    assert version_from_filename("DOP-211 Provisional Credit v2.docx") == 2
    assert doc_id_from_filename("EML-006 New 7-day target.eml") == "EML-006"


def test_renumbered_procedures_share_a_lineage():
    assert family_of("DOP-211") == family_of("CPS-SOP-211") == "SOP-211"
    assert family_of("XLS-ESC-v4") == family_of("XLS-ESC")
    assert doc_type_for("OB-2026-21") == "ops_bulletin"


def test_find_expiry_takes_latest_window():
    text = "The exception applies until September 30, 2020 and was extended through 2021-06-30."
    assert find_expiry(text) == date(2021, 6, 30)
