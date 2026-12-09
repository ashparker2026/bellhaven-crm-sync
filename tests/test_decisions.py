from bellhaven_sync.decisions import (
    evidence_fingerprint,
    load_decisions,
    rejection_still_current,
    save_decision,
)
from bellhaven_sync.match import ReviewItem


def test_local_decision_is_stored_without_a_crm_payload(tmp_path):
    saved = save_decision("abc", "approved_locally", tmp_path)
    assert saved["abc"]["choice"] == "approved_locally"
    assert "account_id" not in saved["abc"]
    again = load_decisions(tmp_path)
    assert again["abc"]["choice"] == "approved_locally"
    text = (tmp_path / "review_decisions.json").read_text(encoding="utf-8")
    assert "Authorization" not in text


def _ambiguous(evidence):
    return ReviewItem(
        item_id="kettering",
        category="ambiguous",
        action="needs_review",
        confidence=0.42,
        summary="Ambiguous building for Bellhaven of Kettering",
        evidence=evidence,
        facility_name="Bellhaven of Kettering",
        source_url="https://example.test/communities/bellhaven-of-kettering",
        proposed={},
        new_account=None,
    )


def test_unchanged_ambiguous_rejection_is_not_repeated(tmp_path):
    row = _ambiguous(["No parent change is proposed."])
    save_decision(row.item_id, "rejected_locally", tmp_path, evidence_fingerprint(row))
    decisions = load_decisions(tmp_path)
    assert rejection_still_current(row, decisions) is True
    changed = _ambiguous(["The building evidence changed."])
    assert rejection_still_current(changed, decisions) is False
