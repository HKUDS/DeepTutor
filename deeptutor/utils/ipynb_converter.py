"""Convert Jupyter Notebook (.ipynb) JSON into readable Markdown for retrieval."""

from __future__ import annotations

import json
from typing import Any

_MAX_OUTPUT_CHARS = 4000


def _join_source(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(str(part) for part in value)
    return ""


def _extract_output_text(output: dict[str, Any]) -> str:
    output_type = str(output.get("output_type") or "")
    if output_type == "stream":
        text = _join_source(output.get("text"))
    elif output_type in {"execute_result", "display_data"}:
        data = output.get("data")
        if not isinstance(data, dict):
            return ""
        # Prefer plain text or markdown; skip embedded base64 images/binary blobs.
        text = _join_source(data.get("text/markdown") or data.get("text/plain"))
    elif output_type == "error":
        ename = str(output.get("ename") or "Error")
        evalue = str(output.get("evalue") or "")
        text = f"{ename}: {evalue}".strip(": ")
    else:
        return ""

    text = text.strip()
    if len(text) > _MAX_OUTPUT_CHARS:
        text = text[:_MAX_OUTPUT_CHARS].rstrip() + "\n... [truncated]"
    return text


def ipynb_to_markdown(raw_text: str, title: str = "") -> str:
    """Convert raw ``.ipynb`` JSON text into Markdown.

    Falls back to ``raw_text`` if the input is not a valid Jupyter notebook
    JSON payload so malformed files still degrade gracefully.
    """
    try:
        notebook = json.loads(raw_text)
    except Exception:
        return raw_text

    if not isinstance(notebook, dict) or not isinstance(notebook.get("cells"), list):
        return raw_text

    metadata = notebook.get("metadata") if isinstance(notebook.get("metadata"), dict) else {}
    lang_info = (
        metadata.get("language_info") if isinstance(metadata.get("language_info"), dict) else {}
    )
    kernelspec = metadata.get("kernelspec") if isinstance(metadata.get("kernelspec"), dict) else {}
    language = (
        str(lang_info.get("name") or kernelspec.get("language") or "python").strip() or "python"
    )

    sections: list[str] = []
    if title:
        sections.append(f"# {title}")

    for cell in notebook["cells"]:
        if not isinstance(cell, dict):
            continue
        cell_type = str(cell.get("cell_type") or "")
        source = _join_source(cell.get("source")).strip()

        if cell_type == "markdown":
            if source:
                sections.append(source)
        elif cell_type == "raw":
            if source:
                sections.append(f"```text\n{source}\n```")
        elif cell_type == "code":
            parts: list[str] = []
            if source:
                parts.append(f"```{language}\n{source}\n```")
            outputs = cell.get("outputs")
            if isinstance(outputs, list):
                rendered_outputs = [
                    text
                    for item in outputs
                    if isinstance(item, dict) and (text := _extract_output_text(item))
                ]
                if rendered_outputs:
                    joined = "\n\n".join(rendered_outputs)
                    parts.append(f"Output:\n```text\n{joined}\n```")
            if parts:
                sections.append("\n\n".join(parts))

    return "\n\n".join(sections) if sections else raw_text
