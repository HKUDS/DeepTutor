from __future__ import annotations

from deeptutor.services.memory.document import (
    Document,
    Entry,
    anchor_new_entries,
    parse,
    serialize,
)

_SAMPLE = """\
# Chat memory

## Misconceptions
- Student misreads "for all ε" as "for some ε"[^m_01HZK4ABCDEFGHJKMNPQRSTVWX]
- Forgets to multiply by g'(x) in chain rule[^m_01HZK5ABCDEFGHJKMNPQRSTVWX]

## Mastery
- Has geometric intuition for limits[^m_01HZK6ABCDEFGHJKMNPQRSTVWX]

---

[^m_01HZK4ABCDEFGHJKMNPQRSTVWX]: chat:01HZK4AAAAAAAAAAAAAAAAAAAA, chat:01HZK4BBBBBBBBBBBBBBBBBBBB
[^m_01HZK5ABCDEFGHJKMNPQRSTVWX]: chat:01HZK5CCCCCCCCCCCCCCCCCCCC
[^m_01HZK6ABCDEFGHJKMNPQRSTVWX]: chat:01HZK6DDDDDDDDDDDDDDDDDDDD
"""


def test_parse_extracts_title_sections_entries() -> None:
    doc = parse(_SAMPLE)
    assert doc.title == "Chat memory"
    assert len(doc.sections) == 2
    section_names = [name for name, _ in doc.sections]
    assert section_names == ["Misconceptions", "Mastery"]
    assert len(doc.sections[0][1]) == 2
    assert len(doc.sections[1][1]) == 1


def test_parse_binds_refs_to_entries() -> None:
    doc = parse(_SAMPLE)
    first = doc.sections[0][1][0]
    assert first.id == "m_01HZK4ABCDEFGHJKMNPQRSTVWX"
    assert first.refs == [
        "chat:01HZK4AAAAAAAAAAAAAAAAAAAA",
        "chat:01HZK4BBBBBBBBBBBBBBBBBBBB",
    ]


def test_round_trip_is_idempotent() -> None:
    doc = parse(_SAMPLE)
    rendered = serialize(doc)
    again = serialize(parse(rendered))
    assert rendered == again


def test_serialize_empty_doc() -> None:
    assert serialize(Document()) == "\n"


def test_serialize_skips_empty_sections() -> None:
    doc = Document(title="X")
    doc.sections.append(("Empty", []))
    rendered = serialize(doc)
    assert "Empty" not in rendered
    assert rendered.startswith("# X")


def test_find_and_remove() -> None:
    doc = parse(_SAMPLE)
    target = "m_01HZK5ABCDEFGHJKMNPQRSTVWX"
    assert doc.find(target) is not None
    assert doc.remove(target) is True
    assert doc.find(target) is None
    assert doc.remove(target) is False  # already gone


def test_section_entries_creates_when_missing() -> None:
    doc = Document(title="X")
    entries = doc.section_entries("New section")
    entries.append(Entry(id="m_01HZK7ABCDEFGHJKMNPQRSTVWX", section="New section", text="hi"))
    assert doc.sections == [("New section", entries)]
    # Second call returns the same list, not a new one.
    assert doc.section_entries("New section") is entries


def test_parse_ignores_malformed_lines() -> None:
    md = """\
# T

## S
- text without id
- text with id[^m_01HZK4ABCDEFGHJKMNPQRSTVWX]

random prose

[^m_01HZK4ABCDEFGHJKMNPQRSTVWX]: chat:01HZK4AAAAAAAAAAAAAAAAAAAA
"""
    doc = parse(md)
    assert len(doc.sections[0][1]) == 1
    assert doc.sections[0][1][0].text == "text with id"


_NEW_SAMPLE = """\
# Notebook memory

## Concepts
- Limit definition uses ε-δ pairing [^1] <!--m_01HZK4ABCDEFGHJKMNPQRSTVWX-->
- Continuity implies sequential continuity [^1][^2] <!--m_01HZK5ABCDEFGHJKMNPQRSTVWX-->

## Mastery
- Has geometric intuition [^2] <!--m_01HZK6ABCDEFGHJKMNPQRSTVWX-->

---

[^1]: notebook:01HZK4AAAAAAAAAAAAAAAAAAAA
[^2]: notebook:01HZK4BBBBBBBBBBBBBBBBBBBB
"""


def test_parse_new_format_resolves_refs_via_label_map() -> None:
    doc = parse(_NEW_SAMPLE)
    assert doc.title == "Notebook memory"
    first = doc.sections[0][1][0]
    assert first.id == "m_01HZK4ABCDEFGHJKMNPQRSTVWX"
    assert first.refs == ["notebook:01HZK4AAAAAAAAAAAAAAAAAAAA"]
    second = doc.sections[0][1][1]
    assert second.refs == [
        "notebook:01HZK4AAAAAAAAAAAAAAAAAAAA",
        "notebook:01HZK4BBBBBBBBBBBBBBBBBBBB",
    ]


def test_serialize_consolidates_duplicate_refs() -> None:
    """Five entries citing the same source render as ONE footnote definition."""
    doc = Document(title="Notebook")
    section: list[Entry] = []
    doc.sections.append(("Concepts", section))
    same_ref = "notebook:3a563e6f"
    for i in range(5):
        section.append(
            Entry(
                id=f"m_01HZK{i}ABCDEFGHJKMNPQRSTVWX",
                section="Concepts",
                text=f"fact {i}",
                refs=[same_ref],
            )
        )
    rendered = serialize(doc)
    # All five bullets share the same [^1] marker.
    assert rendered.count("[^1]") == 6  # 5 bullets + 1 def
    # Only ONE footnote definition.
    assert rendered.count(f"[^1]: {same_ref}") == 1
    assert "[^2]" not in rendered


def test_serialize_assigns_labels_in_first_appearance_order() -> None:
    doc = Document(title="X")
    section: list[Entry] = []
    doc.sections.append(("S", section))
    section.append(
        Entry(
            id="m_01HZK1ABCDEFGHJKMNPQRSTVWX",
            section="S",
            text="a",
            refs=["chat:01", "chat:02"],
        )
    )
    section.append(
        Entry(
            id="m_01HZK2ABCDEFGHJKMNPQRSTVWX",
            section="S",
            text="b",
            refs=["chat:03", "chat:01"],  # ``chat:01`` repeats earlier ref
        )
    )
    rendered = serialize(doc)
    assert "[^1]: chat:01" in rendered
    assert "[^2]: chat:02" in rendered
    assert "[^3]: chat:03" in rendered
    # Second bullet cites refs in entry order — label 3 then label 1.
    # Markers are ``, ``-separated so the rendered superscripts read
    # "³, ¹" rather than the visually-merged "³¹".
    assert "- b [^3], [^1] <!--m_01HZK2ABCDEFGHJKMNPQRSTVWX-->" in rendered


def test_legacy_doc_serialized_then_reparsed_is_lossless() -> None:
    """Migration path: old → new → parse → same entries."""
    old = parse(_SAMPLE)
    migrated = serialize(old)
    reparsed = parse(migrated)
    # Entry ids and refs are preserved across the migration.
    assert [e.id for e in old.all_entries()] == [e.id for e in reparsed.all_entries()]
    assert [e.refs for e in old.all_entries()] == [e.refs for e in reparsed.all_entries()]
    assert [e.text for e in old.all_entries()] == [e.text for e in reparsed.all_entries()]


def test_new_format_round_trip_is_idempotent() -> None:
    doc = parse(_NEW_SAMPLE)
    rendered = serialize(doc)
    again = serialize(parse(rendered))
    assert rendered == again


def test_round_trip_keeps_literal_marker_text_when_another_bullet_is_cited() -> None:
    """A citation label defined on one bullet must not be attached to another
    bullet whose text merely ends in the same numeric token."""
    literal_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    cited_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWY"
    doc = Document(
        title="T",
        sections=[
            (
                "S",
                [
                    Entry(id=literal_id, section="S", text="quoted footnote marker [^1]"),
                    Entry(id=cited_id, section="S", text="cited", refs=["notebook:abc"]),
                ],
            )
        ],
    )

    parsed = parse(serialize(doc)).all_entries()

    assert parsed[0].text == "quoted footnote marker [^1]"
    assert parsed[0].refs == []
    assert parsed[1].text == "cited"
    assert parsed[1].refs == ["notebook:abc"]


def test_round_trip_keeps_literal_marker_text_beside_a_real_citation() -> None:
    entry_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    doc = Document(
        title="T",
        sections=[
            (
                "S",
                [Entry(id=entry_id, section="S", text="see [^1]", refs=["notebook:abc"])],
            )
        ],
    )

    parsed = parse(serialize(doc)).all_entries()[0]

    assert parsed.text == "see [^1]"
    assert parsed.refs == ["notebook:abc"]


def test_round_trip_keeps_literal_marker_separators() -> None:
    entry_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    doc = Document(
        title="T",
        sections=[("S", [Entry(id=entry_id, section="S", text="quoted markers [^7], [^8]")])],
    )

    parsed = parse(serialize(doc)).all_entries()[0]

    assert parsed.text == "quoted markers [^7], [^8]"
    assert parsed.refs == []


def test_parse_keeps_separators_of_unresolved_markers_in_a_legacy_bullet() -> None:
    """Documents saved before the escape existed still parse losslessly."""
    md = """# T

## S

- quoted markers [^7], [^8] <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->"""

    parsed = parse(md).all_entries()[0]

    assert parsed.text == "quoted markers [^7], [^8]"
    assert parsed.refs == []


def test_round_trip_preserves_integer_footnote_like_token_without_a_definition() -> None:
    """A numeric ``[^1]`` in the entry text is not a citation when no footnote
    definition exists, so it must survive serialize -> parse. Before the fix the
    parser treated any numeric marker as a citation and silently dropped it."""
    entry_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    doc = Document(
        title="T",
        sections=[("S", [Entry(id=entry_id, section="S", text="quoted footnote marker [^1]")])],
    )

    reparsed = parse(serialize(doc)).all_entries()[0]

    assert reparsed.text == "quoted footnote marker [^1]"
    assert reparsed.refs == []


def test_round_trip_preserves_footnote_like_token_in_text() -> None:
    """A ``[^token]`` that is part of the entry text (not a real citation
    marker) must survive serialize → parse. ``serialize`` only emits integer
    labels, so a non-integer footnote-like token belongs to the text."""
    entry_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    # No refs: the whole bullet is text, ending in a footnote-like token.
    doc = Document(
        title="T",
        sections=[("S", [Entry(id=entry_id, section="S", text="footnote syntax is [^note]")])],
    )
    reparsed = parse(serialize(doc)).all_entries()[0]
    assert reparsed.text == "footnote syntax is [^note]"
    assert reparsed.refs == []

    # With a real citation: the token stays in text, the ref still binds.
    entry_id2 = "m_01HZK1ABCDEFGHJKMNPQRSTVWY"
    doc2 = Document(
        title="T",
        sections=[
            ("S", [Entry(id=entry_id2, section="S", text="note syntax [^note]", refs=["chat:x"])])
        ],
    )
    reparsed2 = parse(serialize(doc2)).all_entries()[0]
    assert reparsed2.text == "note syntax [^note]"
    assert reparsed2.refs == ["chat:x"]


def test_parse_tolerates_both_separator_styles_between_markers() -> None:
    """Bullets emitted before the separator change had ``[^1][^2]`` —
    the comma-tolerant parser still binds refs correctly on legacy
    in-flight docs."""
    md_compact = """\
# X

## S
- a [^1][^2] <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->

---

[^1]: chat:01
[^2]: chat:02
"""
    md_spaced = """\
# X

## S
- a [^1], [^2] <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->

---

[^1]: chat:01
[^2]: chat:02
"""
    a = parse(md_compact).all_entries()[0]
    b = parse(md_spaced).all_entries()[0]
    assert a.refs == b.refs == ["chat:01", "chat:02"]


def test_serialize_omits_marker_when_entry_has_no_refs() -> None:
    doc = Document(title="X")
    section: list[Entry] = []
    doc.sections.append(("S", section))
    section.append(Entry(id="m_01HZK1ABCDEFGHJKMNPQRSTVWX", section="S", text="t", refs=[]))
    rendered = serialize(doc)
    assert "- t <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->" in rendered
    # No footnote definitions block at all when nothing has refs.
    assert "---" not in rendered


def test_round_trip_preserves_mid_text_escaped_footnote_tokens() -> None:
    """Mid-text ``\\[^N]`` is never escaped by serialize so parse must leave it intact."""
    entry_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    samples = [
        r"shown as \[^7] in source",
        r"shown as \[^7] and ends with [^8]",
        r"shown as \[^7] and ends with \[^8]",
    ]
    for sample in samples:
        for refs in ([], ["notebook:abc"]):
            doc = Document(
                title="T",
                sections=[("S", [Entry(id=entry_id, section="S", text=sample, refs=refs)])],
            )
            rendered = serialize(doc)
            reparsed = parse(rendered)
            assert reparsed.all_entries()[0].text == sample
            assert reparsed.all_entries()[0].refs == refs
            assert serialize(reparsed) == rendered

    legacy_md = f"# T\n\n## S\n\n- {samples[0]} <!--{entry_id}-->\n"
    assert parse(legacy_md).all_entries()[0].text == samples[0]


def test_round_trip_is_invertible_for_trailing_backslashed_tokens() -> None:
    """Trailing escaped tokens get +1/-1 backslashes so existing escapes survive."""
    entry_id = "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    samples = [
        r"already escaped \[^7]",
        r"double escaped \\[^7]",
        r"mixed \[^7], [^8]",
        r"mixed [^7], \[^8]",
    ]
    for sample in samples:
        for refs in ([], ["notebook:abc"]):
            doc = Document(
                title="T",
                sections=[("S", [Entry(id=entry_id, section="S", text=sample, refs=refs)])],
            )
            rendered = serialize(doc)
            reparsed = parse(rendered)
            assert reparsed.all_entries()[0].text == sample
            assert reparsed.all_entries()[0].refs == refs
            assert serialize(reparsed) == rendered


def test_parse_does_not_copy_a_repeated_citation_between_unresolved_markers() -> None:
    """A dropped duplicate citation must not reappear as entry text.

    ``[^9][^1][^1][^9]``: ``[^1]`` resolves and is cited once (the second
    occurrence is a duplicate that is dropped), while ``[^9]`` has no definition
    and stays in the text. The dropped duplicate used to remain in the gap
    before the next literal token, so the parser pulled ``[^1]`` back into the
    entry text (#2756).
    """
    md = """# T

## S

- alpha [^9][^1][^1][^9] <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->

---

[^1]: notebook:abc"""

    parsed = parse(md).all_entries()[0]

    assert parsed.text == "alpha [^9][^9]"
    assert parsed.refs == ["notebook:abc"]


def test_parse_keeps_the_separator_of_a_repeated_citation_between_literal_tokens() -> None:
    """The comma written between markers survives only where a literal token follows it."""
    md = """# T

## S

- alpha [^9], [^1], [^1], [^9] <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->

---

[^1]: notebook:abc"""

    parsed = parse(md).all_entries()[0]

    assert parsed.text == "alpha [^9], [^9]"
    assert parsed.refs == ["notebook:abc"]


def test_anchor_new_entries_keeps_hand_written_bullets() -> None:
    md = """# X

- before any section

## S
- typed by hand [^1]
- kept <!--m_01HZK1ABCDEFGHJKMNPQRSTVWX-->

some prose

---

[^1]: chat:01
"""
    anchored = anchor_new_entries(md)
    entries = parse(anchored).all_entries()
    assert [(e.text, e.refs) for e in entries] == [
        ("typed by hand", ["chat:01"]),
        ("kept", []),
    ]
    assert entries[1].id == "m_01HZK1ABCDEFGHJKMNPQRSTVWX"
    # Only the unanchored bullet inside a section changes.
    changed = [line for line in anchored.splitlines() if line not in md.splitlines()]
    assert len(changed) == 1 and changed[0].startswith("- typed by hand [^1] <!--m_")


def test_anchor_new_entries_leaves_serialized_docs_unchanged() -> None:
    assert anchor_new_entries(_SAMPLE) == _SAMPLE
    assert anchor_new_entries(_NEW_SAMPLE) == _NEW_SAMPLE
