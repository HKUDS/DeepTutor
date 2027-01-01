"""Turn reading annotations into durable Notebook and Mastery sources."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Sequence

from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.reading.models import ReadingError
from deeptutor.reading.store import ReadingStore


@dataclass(frozen=True, slots=True)
class OrganizedReadingNotes:
    workspace_id: str
    title: str
    markdown: str
    annotation_count: int
    material_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_id": self.workspace_id,
            "title": self.title,
            "markdown": self.markdown,
            "annotation_count": self.annotation_count,
            "material_ids": list(self.material_ids),
        }


def organize_workspace_notes(
    workspace_id: str,
    *,
    material_ids: Sequence[str] = (),
    catalog: ReadingCatalogStore | None = None,
    reading_store: ReadingStore | None = None,
) -> OrganizedReadingNotes:
    catalog = catalog or ReadingCatalogStore()
    reading_store = reading_store or ReadingStore(catalog.root)
    workspace = catalog.get_workspace(workspace_id)
    if workspace is None:
        raise ReadingError(f"reading workspace {workspace_id!r} not found")
    allowed = {tab.material.material_id for tab in workspace.tabs}
    selected = list(dict.fromkeys(material_ids)) if material_ids else list(allowed)
    if any(material_id not in allowed for material_id in selected):
        raise ReadingError("note source does not belong to this reading workspace")

    tabs_by_id = {tab.material.material_id: tab for tab in workspace.tabs}
    lines = [f"# {workspace.title}", "", "Organized from Immersive Reading."]
    annotation_count = 0
    for material_id in selected:
        tab = tabs_by_id[material_id]
        lines.extend(("", f"## {tab.material.title}"))
        annotations = reading_store.annotations(material_id)
        if not annotations:
            lines.extend(("", "_No highlights or notes captured yet._"))
            continue
        outline = reading_store.outline(material_id)
        headings = {entry.locator: entry.title for entry in outline}
        current_locator = 0
        for annotation in annotations:
            annotation_count += 1
            if annotation.locator != current_locator:
                current_locator = annotation.locator
                label = (
                    headings.get(current_locator)
                    or f"{reading_store.manifest(material_id).unit.title()} {current_locator}"
                )
                lines.extend(("", f"### {label}"))
            if annotation.quote:
                lines.extend(("", f"> {annotation.quote.strip()}"))
            if annotation.note:
                lines.extend(("", annotation.note.strip()))
            lines.append(
                f"_Source: {tab.material.title}, locator {annotation.locator}; "
                f"annotation `{annotation.annotation_id}`_"
            )
    return OrganizedReadingNotes(
        workspace_id=workspace_id,
        title=workspace.title,
        markdown="\n".join(lines).strip() + "\n",
        annotation_count=annotation_count,
        material_ids=tuple(selected),
    )


def send_workspace_to_notebook(
    workspace_id: str,
    notebook_ids: Sequence[str],
    *,
    material_ids: Sequence[str] = (),
    title: str = "",
    summary: str = "",
    catalog: ReadingCatalogStore | None = None,
    reading_store: ReadingStore | None = None,
    notebook_manager=None,
) -> dict[str, Any]:
    notes = organize_workspace_notes(
        workspace_id,
        material_ids=material_ids,
        catalog=catalog,
        reading_store=reading_store,
    )
    if not notebook_ids:
        raise ReadingError("choose at least one notebook")
    if notebook_manager is None:
        from deeptutor.services.notebook import notebook_manager
    result = notebook_manager.add_record(
        notebook_ids=list(notebook_ids),
        record_type="reading",
        title=(title or notes.title).strip(),
        summary=summary.strip(),
        user_query="Organize my Immersive Reading notes",
        output=notes.markdown,
        metadata={
            "reading_workspace_id": workspace_id,
            "reading_material_ids": list(notes.material_ids),
            "annotation_count": notes.annotation_count,
        },
    )
    if not result.get("added_to_notebooks"):
        raise ReadingError("none of the selected notebooks exists")
    return {**result, "notes": notes.to_dict()}


def mastery_source_records(
    workspace_id: str,
    *,
    material_ids: Sequence[str] = (),
    catalog: ReadingCatalogStore | None = None,
    reading_store: ReadingStore | None = None,
    max_chars_per_material: int = 12_000,
    max_total_chars: int | None = None,
) -> list[dict[str, str]]:
    """Build bounded, source-labelled inputs for Mastery Path generation."""
    catalog = catalog or ReadingCatalogStore()
    reading_store = reading_store or ReadingStore(catalog.root)
    workspace = catalog.get_workspace(workspace_id)
    if workspace is None:
        raise ReadingError(f"reading workspace {workspace_id!r} not found")
    allowed = {tab.material.material_id for tab in workspace.tabs}
    selected = (
        list(dict.fromkeys(material_ids))
        if material_ids
        else [tab.material.material_id for tab in workspace.tabs]
    )
    if any(material_id not in allowed for material_id in selected):
        raise ReadingError("Mastery source does not belong to this reading workspace")

    tabs = {tab.material.material_id: tab for tab in workspace.tabs}
    records: list[dict[str, str]] = []
    budget = max_chars_per_material
    if max_total_chars is not None and selected:
        budget = max(1, min(budget, max_total_chars // len(selected)))
    for material_id in selected[:20]:
        records.append(
            {
                "id": material_id,
                "type": "reading",
                "title": tabs[material_id].material.title,
                "output": _planning_excerpt(reading_store, material_id, budget),
            }
        )
    return records


_PLACEHOLDER = re.compile(
    r"\[(?:图片|image)\s+\d+(?:\s*:\s*[^\]\n]+)?\]|（图版或空白页，见原书）|（本页 OCR 未识别出文字）",
    re.I,
)


def _spread(items: Sequence[int], size: int) -> list[int]:
    """``size`` evenly spaced members of ``items``, keeping both ends."""
    if len(items) <= size:
        return list(items)
    if size == 1:
        return [items[0]]
    return [items[round(i * (len(items) - 1) / (size - 1))] for i in range(size)]


def _planning_excerpt(store: ReadingStore, material_id: str, budget: int) -> str:
    """Sample the whole material instead of only its opening units.

    Reading a long book from unit 1 until the budget runs out returns its
    cover and table of contents, never the chapters a route is supposed to
    plan. Sample the document's own top-level outline (or evenly spaced units
    when it has none), skipping OCR/image placeholders, within ``budget``.
    """
    manifest = store.manifest(material_id)
    count = manifest.unit_count
    if count < 1:
        raise ReadingError(f"{manifest.title}: no readable units")

    outline = [
        entry.locator
        for entry in store.outline(material_id)
        if entry.level == 1 and not entry.synthesised and 1 <= entry.locator <= count
    ]
    chapters = sorted(set(outline))
    slots = max(1, min(16, budget // 120, count))
    starts = (
        _spread(chapters, slots)
        if len(chapters) >= 2
        else _spread(list(range(1, count + 1)), slots)
    )
    targets = sorted(set(starts))
    per_slot = max(1, (budget - 2 * (len(targets) - 1)) // len(targets))

    sections: list[str] = []
    for index, start in enumerate(targets):
        stop = targets[index + 1] if index + 1 < len(targets) else count + 1
        for locator in range(start, min(start + 3, stop)):
            text = " ".join(_PLACEHOLDER.sub(" ", store.unit_text(material_id, locator)).split())
            if not text:
                continue
            label = f"[{manifest.unit} {locator}] "
            sections.append((label + text)[:per_slot])
            break
    if not sections:
        raise ReadingError(f"{manifest.title}: no readable text to plan from")
    return "\n\n".join(sections)[:budget]


__all__ = [
    "OrganizedReadingNotes",
    "mastery_source_records",
    "organize_workspace_notes",
    "send_workspace_to_notebook",
]
