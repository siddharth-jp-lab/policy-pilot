from datetime import date

from policy_pilot.ingest.corpus import compute_windows
from policy_pilot.store import Store


def _row(vid, doc_id, version, eff, **kw):
    row = dict(
        vid=vid,
        doc_id=doc_id,
        version=version,
        family=kw.pop("family", doc_id),
        title="t",
        doc_type="procedure",
        source_system="SharePoint",
        path=f"{vid}.docx",
        sha256="x",
        effective_from=eff,
        effective_to=None,
        published_on=kw.pop("published_on", eff),
        expires_on=None,
        retired_on=None,
        deleted_on=None,
        registry_status=None,
        text_status=None,
        location_flag=kw.pop("location_flag", ""),
        copy_of=None,
        is_record=0,
        owner=None,
        supersedes=None,
        replaces=None,
        origin="corpus",
        meta_json="{}",
        text="body",
    )
    row.update(kw)
    return row


def test_windows_follow_lineage_including_renumbering(tmp_state):
    st = Store(tmp_state / "s.sqlite")
    st.upsert_version(_row("DOP-211@1", "DOP-211", 1, "2017-03-01", family="SOP-211"))
    st.upsert_version(_row("DOP-211@2", "DOP-211", 2, "2021-09-01", family="SOP-211"))
    st.upsert_version(_row("CPS-SOP-211@1", "CPS-SOP-211", 1, "2023-06-05", family="SOP-211"))
    st.upsert_version(
        _row(
            "CPS-SOP-211@3",
            "CPS-SOP-211",
            3,
            "2026-12-01",
            family="SOP-211",
            published_on="2026-11-25",
        )
    )
    compute_windows(st)
    assert st.get("DOP-211@1").status_at(date(2019, 6, 15)) == "in_force"
    assert st.get("DOP-211@2").effective_to == "2023-06-05"
    v3 = st.get("CPS-SOP-211@3")
    assert v3.status_at(date(2026, 11, 23)) == "unknown"  # not yet published
    assert v3.status_at(date(2026, 11, 26)) == "pending"  # published, not effective
    assert v3.status_at(date(2026, 12, 2)) == "in_force"
    assert st.get("CPS-SOP-211@1").status_at(date(2026, 11, 26)) == "in_force"
    assert st.get("CPS-SOP-211@1").status_at(date(2026, 12, 2)) == "superseded"


def test_retired_and_deleted_states(tmp_state):
    st = Store(tmp_state / "s.sqlite")
    st.upsert_version(_row("WI-031@1", "WI-031", 1, "2020-05-01", retired_on="2026-11-27"))
    st.upsert_version(_row("X@1", "X", 1, "2021-09-01", deleted_on="2026-11-27"))
    assert st.get("WI-031@1").status_at(date(2026, 11, 26)) == "in_force"
    assert st.get("WI-031@1").status_at(date(2026, 11, 27)) == "retired"
    assert st.get("X@1").status_at(date(2026, 12, 1)) == "deleted"


def test_shared_drive_copy_never_ends_official_window(tmp_state):
    st = Store(tmp_state / "s.sqlite")
    st.upsert_version(_row("XLS-ESC@3", "XLS-ESC", 3, "2021-09-01", location_flag="shared-drive"))
    st.upsert_version(_row("XLS-ESC@4", "XLS-ESC", 4, "2023-06-05"))
    compute_windows(st)
    assert st.get("XLS-ESC@3").status_at(date(2026, 11, 23)) == "superseded"
    assert st.get("XLS-ESC@4").status_at(date(2026, 11, 23)) == "in_force"


def test_fts_search(tmp_state):
    st = Store(tmp_state / "s.sqlite")
    st.upsert_version(_row("A@1", "A", 1, "2020-01-01"))
    st.replace_chunks("A@1", [("Queues", "Submit to queue FRAUD-ELDER-INTAKE.")])
    hits = st.fts('"fraud-elder-intake"')
    assert hits and hits[0]["vid"] == "A@1"
    st.replace_chunks("A@1", [])
    assert not st.fts('"fraud-elder-intake"')
