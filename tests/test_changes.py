import asyncio
import hashlib
import json
from datetime import date

import pytest
from test_store_lifecycle import _row

from policy_pilot import config

V3 = (
    "<html><body><h1>CPS-SOP-211 — Provisional Credit</h1>"
    "<p>Document ID: CPS-SOP-211</p><p>Version: 3</p><p>Effective Date: 2026-12-01</p>"
    "<p>Debit card and ATM claims of $500 or less are automatically provisionally credited.</p>"
    "</body></html>"
)


@pytest.fixture()
def feed(tmp_path, monkeypatch):
    challenge = tmp_path / "challenge"
    rel = challenge / "changes" / "release-01_2026-11-25"
    (rel / "files").mkdir(parents=True)
    f = rel / "files" / "CPS-SOP-211 Provisional Credit.html"
    f.write_text(V3, encoding="utf-8")
    (rel / "files" / "x.html").write_text("<p>tampered</p>", encoding="utf-8")
    events = [
        {
            "event_id": "e1",
            "emitted_at": "2026-11-25T09:00:00-05:00",
            "action": "UPSERT",
            "doc_id": "CPS-SOP-211",
            "version": 3,
            "title": "Provisional Credit",
            "effective_from": "2026-12-01",
            "file": "files/CPS-SOP-211 Provisional Credit.html",
            "target_path": "sharepoint/CPS-SOP-211 Provisional Credit.html",
            "sha256": hashlib.sha256(V3.encode()).hexdigest(),
            "supersedes": {"doc_id": "CPS-SOP-211", "version": 2},
        },
        {
            "event_id": "e2",
            "emitted_at": "2026-11-27T09:00:00-05:00",
            "action": "RETIRE",
            "doc_id": "WI-031",
            "version": 1,
            "effective_from": "2026-11-27",
        },
        {
            "event_id": "e3",
            "emitted_at": "2026-11-27T09:00:00-05:00",
            "action": "DELETE",
            "doc_id": None,
            "version": None,
            "effective_from": "2026-11-27",
            "target_path": "shared-drive/FINAL.docx",
        },
        {
            "event_id": "e4",
            "emitted_at": "2026-11-27T09:00:00-05:00",
            "action": "UPSERT",
            "doc_id": "X-1",
            "version": 1,
            "effective_from": "2026-11-27",
            "file": "files/x.html",
            "target_path": "x.html",
            "sha256": "0" * 64,
        },
    ]
    (rel / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    monkeypatch.setenv("CHALLENGE_DIR", str(challenge))
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "var"))
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    config.get_settings.cache_clear()
    from policy_pilot.store import Store

    st = Store(tmp_path / "s.sqlite")
    st.upsert_version(_row("CPS-SOP-211@2", "CPS-SOP-211", 2, "2025-01-15", family="SOP-211"))
    st.upsert_version(_row("WI-031@1", "WI-031", 1, "2020-05-01"))
    st.upsert_version(
        _row(
            "DOP-211@2#copy1",
            "DOP-211",
            2,
            "2021-09-01",
            path="shared-drive/FINAL.docx",
            copy_of="DOP-211@2",
        )
    )
    yield st
    config.get_settings.cache_clear()


def test_release_is_applied_and_idempotent(feed):
    from policy_pilot.changes import apply_all

    res = {r["event_id"]: r for r in asyncio.run(apply_all(feed, None))}
    assert res["e1"]["outcome"] == "applied"
    assert res["e4"]["outcome"] == "failed" and "sha256" in res["e4"]["detail"]

    v3, v2 = feed.get("CPS-SOP-211@3"), feed.get("CPS-SOP-211@2")
    assert v3.published_on == "2026-11-25" and v3.effective_from == "2026-12-01"
    assert v2.status_at(date(2026, 11, 26)) == "in_force"  # v3 published but pending
    assert v3.status_at(date(2026, 11, 26)) == "pending"
    assert v2.status_at(date(2026, 12, 2)) == "superseded"
    assert v3.status_at(date(2026, 12, 2)) == "in_force"

    assert feed.get("WI-031@1").status_at(date(2026, 11, 26)) == "in_force"
    assert feed.get("WI-031@1").status_at(date(2026, 11, 28)) == "retired"
    copy = feed.get("DOP-211@2#copy1")
    assert copy.status_at(date(2026, 11, 28)) == "deleted" and copy.text is None

    # re-running skips applied events and retries only the failed one
    again = {r["event_id"]: r["outcome"] for r in asyncio.run(apply_all(feed, None))}
    assert again == {
        "e1": "skipped (already applied)",
        "e2": "skipped (already applied)",
        "e3": "skipped (already applied)",
        "e4": "failed",
    }
