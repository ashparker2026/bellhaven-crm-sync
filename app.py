"""Review screen for proposed CRM changes.

Approving a row stores that decision. Sending it requires the write switch
as well, and only for a row the matcher can support.
"""

from collections import Counter

import pandas as pd
import requests
import streamlit as st

from bellhaven_sync.decisions import (
    evidence_fingerprint,
    load_decisions,
    mark_applied,
    rejection_still_current,
    remember_created_account,
    save_decision,
)
from bellhaven_sync.match import WATCHED_FIELDS, build_review_items
from bellhaven_sync.records import load_saved_records
from bellhaven_sync.safety import WriteNotApproved
from bellhaven_sync.settings import load_settings
from bellhaven_sync.writeback import CrmWriter, UnsupportedCrmWrite, is_sendable

st.set_page_config(page_title="Bellhaven CRM Sync", layout="wide")
st.title("Bellhaven CRM Sync")
st.warning(
    "Approve for CRM write only saves your decision. A row is sent only after that approval, "
    "with BELLHAVEN_ALLOW_WRITES=yes, and only when you click Send this approved change."
)

settings = load_settings()
if settings.allow_writes:
    st.error("BELLHAVEN_ALLOW_WRITES is yes. Nothing is sent until you click Send on a row you already approved.")
else:
    st.caption("BELLHAVEN_ALLOW_WRITES is no. Send stays disabled.")

try:
    facilities, accounts = load_saved_records()
except FileNotFoundError as exc:
    st.error(str(exc))
    st.stop()

items = build_review_items(facilities, accounts)
decisions = load_decisions()
counts = Counter(item.category for item in items)

st.caption(
    f"{len(facilities)} website facilities and {len(accounts)} CRM accounts. "
    f"{len(items)} review rows. {len(decisions)} local decisions saved."
)

labels = {
    "confident_match": "Confident matches",
    "field_correction": "Field corrections",
    "missing_account": "Missing accounts",
    "duplicate": "Duplicates",
    "ownership_change": "Ownership changes",
    "stale_bellhaven": "Stale Bellhaven relationships",
    "ambiguous": "Ambiguous matches",
    "needs_review": "Needs review",
}
order = list(labels)
summary_rows = [{"Category": labels[key], "Rows": counts.get(key, 0)} for key in order]
st.dataframe(pd.DataFrame(summary_rows), hide_index=True, width="stretch")

with st.sidebar:
    st.header("Filter")
    selected_labels = st.multiselect(
        "Categories",
        [labels[key] for key in order],
        default=[labels[key] for key in order if key != "confident_match"],
    )
    query = st.text_input("Search name or id")
    st.caption("Confident matches are hidden until you add that category. They need no CRM edit.")

chosen = {key for key, label in labels.items() if label in selected_labels}
visible = []
hidden_rejections = 0
for item in items:
    if rejection_still_current(item, decisions):
        hidden_rejections += 1
        continue
    if item.category not in chosen:
        continue
    haystack = " ".join(
        [item.summary, item.facility_name, item.account_name, item.account_id, item.source_url]
    ).lower()
    if query and query.lower() not in haystack:
        continue
    visible.append(item)

if hidden_rejections:
    noun = "row" if hidden_rejections == 1 else "rows"
    st.caption(
        f"{hidden_rejections} rejected {noun} hidden. "
        "A rejected row stays off later runs while the evidence is unchanged."
    )

if not visible:
    st.info("No open rows match this filter. A saved rejection is not shown again until its evidence changes.")
    st.stop()

options = {f"{labels[item.category]} · {item.summary}": item for item in visible}
option_labels = list(options)
if st.session_state.get("review_row") not in option_labels:
    st.session_state["review_row"] = option_labels[0]
pick = st.selectbox("Review row", option_labels, key="review_row")
item = options[pick]
stored = decisions.get(item.item_id, {})
choice = stored.get("choice", "undecided")
fingerprint = evidence_fingerprint(item)
evidence_changed = bool(stored.get("evidence_fingerprint")) and stored.get("evidence_fingerprint") != fingerprint

left, right = st.columns(2)
with left:
    st.subheader("Website facility")
    st.write(item.facility_name or "No website facility")
    if item.source_url:
        st.write(f"Source: {item.source_url}")
        st.link_button("Open website source", item.source_url)
with right:
    st.subheader("CRM account")
    if item.account_id:
        st.write(item.account_name)
        st.write(f"Account id: `{item.account_id}`")
    else:
        st.write("No CRM account is tied to this row.")
    st.write(f"Category: {labels[item.category]}")
    st.write(f"Proposed action: `{item.action}`")
    st.write(f"Confidence: {item.confidence:.0%}")
    st.write(f"Local decision: {choice}")
    if evidence_changed:
        st.warning("Evidence changed since the saved decision. Approve again before this row can be sent.")

if item.related:
    st.subheader("Related CRM accounts")
    st.dataframe(pd.DataFrame(item.related), hide_index=True, width="stretch")

st.subheader("Current values versus proposed values")
rows = []
for field_name in WATCHED_FIELDS:
    if field_name not in item.current and field_name not in item.proposed:
        continue
    rows.append(
        {
            "Field": field_name,
            "Current": "" if field_name not in item.current else str(item.current.get(field_name, "")),
            "Proposed": "(unchanged)" if field_name not in item.proposed else str(item.proposed.get(field_name, "")),
        }
    )
if rows:
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
else:
    st.write("No field change is proposed.")

if item.new_account:
    st.subheader("New account that would be created after approval")
    st.dataframe(
        pd.DataFrame([{"Field": key, "Value": value} for key, value in item.new_account.items()]),
        hide_index=True,
        width="stretch",
    )
    st.caption("A new CRM id is assigned only if you later send this approved row.")

st.subheader("Evidence")
for line in item.evidence:
    st.write(f"- {line}")

applied = stored.get("applied") is True
sendable = is_sendable(item)
if item.action == "record_note" and sendable:
    st.info(
        "Approving this row records the explanatory note only. "
        "Parent, status, billing, lifetime revenue, and outstanding AR stay unchanged."
    )
elif not sendable:
    st.info(
        "Approve for CRM write and Send stay off for this row. "
        "Reject saves that choice on this computer and does not change the CRM."
    )

approve, reject = st.columns(2)
with approve:
    if st.button("Approve for CRM write", type="primary", disabled=not sendable or applied):
        save_decision(item.item_id, "approved_for_write", evidence_fingerprint=fingerprint)
        st.rerun()
with reject:
    if st.button("Reject", disabled=applied):
        save_decision(item.item_id, "rejected_locally", evidence_fingerprint=fingerprint)
        st.rerun()

current_choice = "undecided" if evidence_changed else choice
can_send = sendable and current_choice == "approved_for_write" and settings.allow_writes and not applied
if st.button("Send this approved change", disabled=not can_send):
    successor_id = "" if evidence_changed else str(stored.get("created_account_id") or "")

    def remember(created_id: str) -> None:
        remember_created_account(item.item_id, created_id)

    try:
        result = CrmWriter(settings).apply(
            item,
            approved=True,
            existing_successor_id=successor_id,
            on_created=remember,
        )
    except (WriteNotApproved, UnsupportedCrmWrite, requests.HTTPError) as exc:
        st.error(str(exc))
    else:
        mark_applied(item.item_id, result.get("created_account_id", ""))
        st.rerun()
