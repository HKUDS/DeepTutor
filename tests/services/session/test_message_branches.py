from deeptutor.services.session.message_branches import visible_branch


def row(message_id, parent=None, role="user"):
    return {"id": message_id, "parent_message_id": parent, "role": role, "content": str(message_id)}


def test_saved_choices_and_longest_visible_fallback():
    original = [row(1), row(2, 1, "assistant"), row(3, 2), row(4, 3, "assistant")]
    edited = [row(5), row(6, 5, "assistant")]
    rows = original + edited
    assert visible_branch(rows, {}) == original
    assert visible_branch(rows, {"selected_branches": {"null": "5"}}) == edited
    assert visible_branch(rows, {"selected_branches": {"null": "missing"}}) == original
    rows.extend([row(7, 6), row(8, 7, "assistant")])
    assert visible_branch(rows, {}) == rows[4:]
    assert visible_branch(rows, {"selected_branches": {"null": 1}}) == original


def test_does_not_drop_a_flat_legacy_prefix_when_a_reminder_is_appended():
    legacy = [row(1), row(2, role="assistant"), row(3)]
    assert visible_branch(legacy, {}) == legacy
    extended = legacy + [row(4, 3), row(5, 4, "assistant")]
    assert visible_branch(extended, {}) == extended


def test_nested_saved_choice_keeps_intermediate_rows():
    root = row("old")
    hidden = row("empty", "old", "assistant")
    hidden["content"] = ""
    old = row("old-child", "empty")
    edited = row("edited-child", "empty")
    rows = [root, hidden, old, edited]
    assert visible_branch(rows, {}) == [root, hidden, edited]
    assert visible_branch(rows, {"selected_branches": {"empty": "old-child"}}) == [
        root,
        hidden,
        old,
    ]


def test_blank_failed_reply_cannot_make_an_unselected_edit_win_a_tie():
    original = [row(1), row(2, 1, "assistant")]
    failed_reply = {**row(4, 3, "assistant"), "content": ""}
    assert visible_branch(original + [row(3), failed_reply], {}) == original


def test_partial_edit_is_only_used_when_selected():
    original = [row(1), row(2, 1, "assistant")]
    edit = {**row(3), "metadata": {"request_snapshot": {"selectBranchOnSuccess": True}}}
    partial = row(4, 3, "assistant")
    assert visible_branch(original + [edit, partial], {}) == original
    assert visible_branch(original + [edit, partial], {"selected_branches": {"null": 3}}) == [
        edit,
        partial,
    ]


def test_user_only_legacy_prefix_survives_the_first_transcript_append():
    messages = [row(1), row(2), row(3, 2), row(4, 3, "assistant")]
    assert visible_branch(messages, {}) == messages
