import requests
import pytest
from dataclasses import replace

from bellhaven_sync.daily import classify_proposals, prepare_daily, run_daily
from bellhaven_sync.decisions import evidence_fingerprint, load_decisions, mark_applied, save_decision
from bellhaven_sync.match import ReviewItem
from bellhaven_sync.safety import WriteNotApproved
from bellhaven_sync.settings import Settings
from bellhaven_sync.website import Facility
from bellhaven_sync.writeback import NEW_ACCOUNT_PLACEHOLDER, CrmWriter, UnsupportedCrmWrite


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append(("POST", url, json))
        return FakeResponse({"account_id": "NEW-1", "lifetime_revenue": 0, "outstanding_ar": 0})

    def patch(self, url, json=None, timeout=None):
        self.calls.append(("PATCH", url, json))
        if getattr(self, "fail_next_patch", False):
            self.fail_next_patch = False
            raise requests.HTTPError("patch failed")
        return FakeResponse(json)


def settings(allow_writes=False):
    return Settings(
        website_url="https://example.test",
        api_base_url="https://example.test/api/v1",
        api_token="secret-token",
        allow_writes=allow_writes,
    )


def item(**kwargs):
    base = dict(
        item_id="row-1",
        category="ownership_change",
        action="chow_create",
        confidence=0.8,
        summary="Ownership change",
        evidence=[],
        facility_name="Bellhaven of Tiffin",
        source_url="https://example.test/communities/tiffin",
        account_id="OLD-1",
        account_name="Bellhaven of Tiffin",
        current={
            "parent_id": "P-CED",
            "parent_name": "Cedar Trail Communities (Parent Account)",
            "status": "Active",
            "billing_street": "1 Main St",
            "lifetime_revenue": 84000,
            "outstanding_ar": 12400,
        },
        proposed={"chow_current_account": NEW_ACCOUNT_PLACEHOLDER},
        new_account={
            "name": "Bellhaven of Tiffin",
            "parent_id": "P-BELL",
            "billing_street": "1 Main St",
            "billing_city": "Tiffin",
            "billing_state": "OH",
            "billing_zip": "44883",
            "status": "Active",
            "lifetime_revenue": 84000,
            "outstanding_ar": 12400,
        },
    )
    base.update(kwargs)
    return ReviewItem(**base)


def test_chow_create_keeps_revenue_and_ar_on_the_original_account():
    session = FakeSession()
    result = CrmWriter(settings(True), session).apply(item(), approved=True)
    post = session.calls[0]
    patch = session.calls[1]
    assert post[0] == "POST"
    assert post[2]["lifetime_revenue"] == 0
    assert post[2]["outstanding_ar"] == 0
    assert post[2]["parent_id"] == "P-BELL"
    assert patch[0] == "PATCH"
    assert patch[1].endswith("/accounts/OLD-1")
    assert patch[2] == {"chow_current_account": "NEW-1"}
    assert "lifetime_revenue" not in patch[2]
    assert "outstanding_ar" not in patch[2]
    assert "parent_id" not in patch[2]
    assert result["created_account_id"] == "NEW-1"


def test_duplicate_patch_does_not_include_financial_fields():
    session = FakeSession()
    duplicate = item(
        category="duplicate",
        action="mark_duplicate",
        account_id="LOSER",
        proposed={
            "duplicate_of_account": "SURVIVOR",
            "status": "Inactive",
            "lifetime_revenue": 0,
            "outstanding_ar": 0,
            "billing_street": "should not be sent",
        },
        new_account=None,
    )
    CrmWriter(settings(True), session).apply(duplicate, approved=True)
    assert session.calls == [
        ("PATCH", "https://example.test/api/v1/accounts/LOSER", {"duplicate_of_account": "SURVIVOR", "status": "Inactive"})
    ]


def test_ambiguous_and_unapproved_rows_send_nothing():
    session = FakeSession()
    writer = CrmWriter(settings(True), session)
    ambiguous = item(category="ambiguous", action="needs_review", proposed={}, new_account=None)
    with pytest.raises(UnsupportedCrmWrite):
        writer.apply(ambiguous, approved=True)
    with pytest.raises(WriteNotApproved):
        writer.apply(item(), approved=False)
    writer_off = CrmWriter(settings(False), session)
    with pytest.raises(WriteNotApproved):
        writer_off.apply(item(), approved=True)
    assert session.calls == []


def test_daily_run_sends_an_approved_row_once_and_refuses_an_ambiguous_row(tmp_path):
    sendable = item(item_id="dup-1", category="duplicate", action="mark_duplicate", account_id="LOSER", proposed={
        "duplicate_of_account": "SURVIVOR",
        "status": "Inactive",
    }, new_account=None)
    blocked = item(item_id="amb-1", category="ambiguous", action="needs_review", proposed={}, new_account=None)
    save_decision("dup-1", "approved_for_write", tmp_path)
    save_decision("amb-1", "approved_for_write", tmp_path)
    session = FakeSession()
    first = run_daily(
        settings(True),
        [sendable, blocked],
        load_decisions(tmp_path),
        CrmWriter(settings(True), session),
        tmp_path,
    )
    second = run_daily(
        settings(True),
        [sendable, blocked],
        load_decisions(tmp_path),
        CrmWriter(settings(True), session),
        tmp_path,
    )
    assert [row["status"] for row in first] == ["sent", "refused"]
    assert [row["status"] for row in second] == ["already_applied", "refused"]
    assert len(session.calls) == 1


def test_daily_run_with_writes_off_does_not_call_the_crm(tmp_path):
    sendable = item(item_id="dup-2", category="field_correction", action="update_fields", proposed={"billing_zip": "45662"}, new_account=None)
    save_decision("dup-2", "approved_for_write", tmp_path)
    session = FakeSession()
    report = run_daily(
        settings(False),
        [sendable],
        load_decisions(tmp_path),
        CrmWriter(settings(False), session),
        tmp_path,
    )
    assert report == [{"item_id": "dup-2", "status": "writes_disabled"}]
    assert session.calls == []


def test_stale_note_sends_only_the_note_and_ambiguous_rows_send_nothing():
    session = FakeSession()
    writer = CrmWriter(settings(True), session)
    note = item(
        category="stale_bellhaven",
        action="record_note",
        proposed={"note": "Needs Review. A new parent was not chosen."},
        new_account=None,
    )
    writer.apply(note, approved=True)
    ambiguous = item(category="ambiguous", action="record_note", proposed={"note": "Do not send."}, new_account=None)
    with pytest.raises(UnsupportedCrmWrite):
        writer.apply(ambiguous, approved=True)
    assert session.calls == [
        (
            "PATCH",
            "https://example.test/api/v1/accounts/OLD-1",
            {"note": "Needs Review. A new parent was not chosen."},
        )
    ]


def test_failed_chow_link_retries_the_saved_successor_without_a_second_create(tmp_path):
    session = FakeSession()
    session.fail_next_patch = True
    row = item(item_id="chow-1")
    save_decision("chow-1", "approved_for_write", tmp_path, evidence_fingerprint(row))
    writer = CrmWriter(settings(True), session)
    first = run_daily(settings(True), [row], load_decisions(tmp_path), writer, tmp_path)
    second = run_daily(settings(True), [row], load_decisions(tmp_path), writer, tmp_path)
    assert [entry["status"] for entry in first] == ["link_pending"]
    assert [entry["status"] for entry in second] == ["sent"]
    methods = [call[0] for call in session.calls]
    assert methods == ["POST", "PATCH", "PATCH"]
    assert session.calls[0][2]["lifetime_revenue"] == 0
    assert session.calls[0][2]["outstanding_ar"] == 0
    assert session.calls[1][2] == {"chow_current_account": "NEW-1"}
    assert session.calls[2][2] == {"chow_current_account": "NEW-1"}
    stored = load_decisions(tmp_path)["chow-1"]
    assert stored["created_account_id"] == "NEW-1"
    assert stored["applied"] is True


def test_changed_evidence_is_not_sent_or_suppressed(tmp_path):
    row = item(
        item_id="zip-1",
        category="field_correction",
        action="update_fields",
        proposed={"billing_zip": "45662"},
        new_account=None,
    )
    save_decision("zip-1", "approved_for_write", tmp_path, evidence_fingerprint(row))
    changed = replace(row, evidence=["The website ZIP evidence changed."])
    fresh, suppressed = classify_proposals([changed], load_decisions(tmp_path))
    assert fresh == [changed]
    assert suppressed == []
    session = FakeSession()
    report = run_daily(
        settings(True),
        [changed],
        load_decisions(tmp_path),
        CrmWriter(settings(True), session),
        tmp_path,
    )
    assert report == [{"item_id": "zip-1", "status": "evidence_changed"}]
    assert session.calls == []
    same, hidden = classify_proposals([row], load_decisions(tmp_path))
    assert same == []
    assert [item.item_id for item in hidden] == ["zip-1"]


def test_daily_refresh_writes_new_records_and_suppresses_an_unchanged_decision(tmp_path):
    place = Facility(
        name="Bellhaven of Batavia",
        street="2000 Hospital Dr",
        city="Batavia",
        state="OH",
        zip_code="45103",
        care_offerings=("Assisted Living",),
        source_url="https://example.test/communities/bellhaven-of-batavia",
        in_directory=True,
    )
    parent = {
        "account_id": "P-BELL",
        "name": "Bellhaven Senior Living (Parent Account)",
        "parent_id": "",
        "parent_name": "",
        "billing_street": "",
        "billing_city": "",
        "billing_state": "",
        "billing_zip": "",
        "status": "Active",
    }
    calls = {"scrapes": 0}

    def scrape(url):
        calls["scrapes"] += 1
        assert url == "https://example.test"
        return [place]

    def list_accounts():
        return [parent]

    fresh, suppressed, _items = prepare_daily(settings(False), tmp_path, scrape, list_accounts)
    assert calls["scrapes"] == 1
    assert suppressed == []
    assert len(fresh) == 1
    assert (tmp_path / "website_facilities.json").is_file()
    assert (tmp_path / "accounts.json").is_file()
    save_decision(fresh[0].item_id, "rejected_locally", tmp_path, evidence_fingerprint(fresh[0]))
    fresh_again, suppressed_again, _items = prepare_daily(settings(False), tmp_path, scrape, list_accounts)
    assert [item.item_id for item in suppressed_again] == [fresh[0].item_id]
    assert fresh_again == []


def test_saving_a_decision_keeps_an_applied_flag(tmp_path):
    save_decision("row-9", "approved_for_write", tmp_path)
    mark_applied("row-9", "NEW-9", tmp_path)
    save_decision("row-9", "approved_for_write", tmp_path)
    stored = load_decisions(tmp_path)["row-9"]
    assert stored["applied"] is True
    assert stored["created_account_id"] == "NEW-9"
