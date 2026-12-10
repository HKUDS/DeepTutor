"""
Agent Skills specification (https://agentskills.io/specification)
=================================================================

The single source of the skill format rules shared by DeepTutor's runtime
(:mod:`deeptutor.services.skill.service`), the hub importer/publisher, and the
EduHub catalog validator (``scripts/validate_eduhub.py`` loads this file by
path, so it must import only the standard library and PyYAML).

A skill is a directory whose name equals the ``name`` field of its
``SKILL.md``. The frontmatter may hold only the six spec fields::

    ---
    name: my-skill                 # required, 1-64 chars, a-z 0-9 and single hyphens
    description: What + when.      # required, 1-1024 chars
    license: MIT                   # optional
    compatibility: Needs git.      # optional, 1-500 chars
    allowed-tools: Bash(git:*)     # optional, space-separated (experimental)
    metadata:                      # optional, string -> string
      tags: study, recall
    ---

DeepTutor's own extensions live in ``metadata`` as strings, so every skill
DeepTutor writes is readable by any other Agent Skills client and vice versa:

* ``tags`` — comma-separated organisation tags;
* ``deeptutor-always`` — ``"true"`` eager-injects the body into every turn;
* ``deeptutor-requires-bins`` / ``deeptutor-requires-env`` — comma-separated
  availability gates; ``deeptutor-requires-sandbox`` — sandbox kind.

The legacy top-level spellings (``tags: [...]``, ``always: true``,
``requires: {...}``) are still read, and are rewritten into ``metadata`` the
next time DeepTutor saves the skill.
"""

from __future__ import annotations

import json
import re
from typing import Any

import yaml

SKILL_FILE = "SKILL.md"
SPEC_FIELDS: tuple[str, ...] = (
    "name",
    "description",
    "license",
    "compatibility",
    "allowed-tools",
    "metadata",
)
NAME_MAX = 64
DESCRIPTION_MAX = 1024
COMPATIBILITY_MAX = 500

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONTMATTER_RE = re.compile(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.DOTALL)

TAGS_KEY = "tags"
ALWAYS_KEY = "deeptutor-always"
REQUIRES_BINS_KEY = "deeptutor-requires-bins"
REQUIRES_ENV_KEY = "deeptutor-requires-env"
REQUIRES_SANDBOX_KEY = "deeptutor-requires-sandbox"

# Support files DeepTutor installs from a skill package (lowercase suffixes).
# Text playbooks, references and scripts only — never binaries or archives.
# Suffix-less files (LICENSE, Makefile) are allowed.
SUPPORT_FILE_SUFFIXES = frozenset(
    {
        "",
        ".md", ".markdown", ".txt", ".rst",
        ".py", ".js", ".mjs", ".ts", ".sh", ".rb", ".lua", ".r",
        ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg",
        ".csv", ".tsv", ".html", ".htm", ".css", ".xml", ".sql",
        ".jinja", ".j2", ".tmpl", ".template",
    }
)  # fmt: skip
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 20_000_000
MAX_FILES = 500


class FrontmatterError(ValueError):
    """``SKILL.md`` has no parseable YAML frontmatter mapping."""


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Return ``(frontmatter, body)``; raise :class:`FrontmatterError` if absent/invalid."""
    text = text.lstrip("﻿")
    match = FRONTMATTER_RE.match(text)
    if not match:
        raise FrontmatterError("SKILL.md must start with a `---` YAML frontmatter block.")
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise FrontmatterError(f"SKILL.md frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise FrontmatterError("SKILL.md frontmatter must be a YAML mapping.")
    return data, text[match.end() :]


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Lenient :func:`split_frontmatter`.

    No frontmatter block → ``({}, text)``; a block that is not a YAML mapping
    → ``({}, body)`` so the broken header never leaks into the playbook.
    """
    text = text.lstrip("﻿")
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    try:
        return split_frontmatter(text)
    except FrontmatterError:
        return {}, text[match.end() :]


def is_valid_name(name: object) -> bool:
    return isinstance(name, str) and len(name) <= NAME_MAX and bool(NAME_RE.match(name))


def to_name(raw: str) -> str:
    """Best-effort conversion of any label into a spec-valid name ("" if impossible)."""
    candidate = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return candidate[:NAME_MAX].rstrip("-")


def validate_frontmatter(meta: dict[str, Any], *, dir_name: str | None = None) -> list[str]:
    """Every way ``meta`` breaks the specification (empty when it complies)."""
    errors: list[str] = []
    unknown = [key for key in meta if key not in SPEC_FIELDS]
    if unknown:
        errors.append(
            "unexpected frontmatter field(s) "
            + ", ".join(repr(str(key)) for key in unknown)
            + "; only "
            + ", ".join(SPEC_FIELDS)
            + " are allowed (put anything else under `metadata`)"
        )
    name = meta.get("name")
    if not isinstance(name, str) or not name:
        errors.append("`name` is required")
    elif not is_valid_name(name):
        errors.append(
            f"`name` {name!r} must be 1-{NAME_MAX} characters of a-z, 0-9 and single hyphens, "
            "not starting or ending with a hyphen"
        )
    elif dir_name is not None and name != dir_name:
        errors.append(f"`name` {name!r} must match the skill directory name {dir_name!r}")
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append("`description` is required")
    elif len(description) > DESCRIPTION_MAX:
        errors.append(f"`description` must be at most {DESCRIPTION_MAX} characters")
    if "license" in meta and (not isinstance(meta["license"], str) or not meta["license"].strip()):
        errors.append("`license` must be a non-empty string")
    if "compatibility" in meta:
        value = meta["compatibility"]
        if not isinstance(value, str) or not value.strip() or len(value) > COMPATIBILITY_MAX:
            errors.append(f"`compatibility` must be a string of 1-{COMPATIBILITY_MAX} characters")
    if "allowed-tools" in meta and not isinstance(meta["allowed-tools"], str):
        errors.append("`allowed-tools` must be a space-separated string")
    if "metadata" in meta:
        value = meta["metadata"]
        if not isinstance(value, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in value.items()
        ):
            errors.append("`metadata` must map string keys to string values")
    return errors


# ── reading DeepTutor extensions ────────────────────────────────────────────


def _metadata(meta: dict[str, Any]) -> dict[str, Any]:
    raw = meta.get("metadata")
    return raw if isinstance(raw, dict) else {}


def split_list(value: Any) -> list[str]:
    """A list from a YAML list or a comma-separated string."""
    if isinstance(value, list):
        items = [str(item) for item in value]
    elif isinstance(value, str):
        items = value.split(",")
    else:
        return []
    out: list[str] = []
    for item in items:
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "on"}
    return bool(value)


def read_tags(meta: dict[str, Any]) -> list[str]:
    return split_list(_metadata(meta).get(TAGS_KEY)) or split_list(meta.get(TAGS_KEY))


def read_always(meta: dict[str, Any]) -> bool:
    md = _metadata(meta)
    if ALWAYS_KEY in md:
        return _truthy(md[ALWAYS_KEY])
    return _truthy(meta.get("always"))


def read_requires(meta: dict[str, Any]) -> dict[str, Any]:
    """Availability gates as ``{"bins": [...], "env": [...], "sandbox": str}``."""
    md = _metadata(meta)
    legacy = meta.get("requires") if isinstance(meta.get("requires"), dict) else {}
    out: dict[str, Any] = {}
    bins = split_list(md.get(REQUIRES_BINS_KEY)) + split_list(legacy.get("bins"))
    bins += split_list(meta.get("bins"))
    env = split_list(md.get(REQUIRES_ENV_KEY)) + split_list(legacy.get("env"))
    env += split_list(meta.get("env"))
    if bins:
        out["bins"] = list(dict.fromkeys(bins))
    if env:
        out["env"] = list(dict.fromkeys(env))
    sandbox = md.get(REQUIRES_SANDBOX_KEY) or legacy.get("sandbox")
    if sandbox:
        out["sandbox"] = "shell" if sandbox is True else str(sandbox).strip()
    return out


def read_value(meta: dict[str, Any], key: str) -> Any:
    """A top-level value, falling back to the same key under ``metadata``."""
    value = meta.get(key)
    return value if value is not None else _metadata(meta).get(key)


# ── writing spec-compliant frontmatter ──────────────────────────────────────


def _as_string(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)) and all(
        isinstance(item, (str, int, float, bool)) for item in value
    ):
        return ", ".join(_as_string(item) for item in value)
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return "" if value is None else str(value)


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def normalize_frontmatter(
    meta: dict[str, Any],
    *,
    name: str,
    description: str | None = None,
    tags: list[str] | None = None,
    always: bool | None = None,
) -> dict[str, Any]:
    """Rewrite ``meta`` into a spec-compliant mapping.

    ``name`` (and ``description``/``tags``/``always`` when given) override the
    source values. Non-spec keys — DeepTutor's legacy ``tags``/``always``/
    ``requires`` and any third-party extras — move into ``metadata`` as
    strings; nothing is silently dropped except ``always`` when the caller
    passes ``always=False`` (the import policy).
    """
    md: dict[str, str] = {
        str(k): _as_string(v) for k, v in _metadata(meta).items() if v is not None
    }
    requires = read_requires(meta)
    final_tags = tags if tags is not None else read_tags(meta)
    final_always = read_always(meta) if always is None else always

    for key, value in meta.items():
        if key in SPEC_FIELDS or key in {"tags", "always", "requires", "bins", "env"}:
            continue
        if value is None:
            continue
        md.setdefault(str(key), _as_string(value))

    for key in (TAGS_KEY, ALWAYS_KEY, REQUIRES_BINS_KEY, REQUIRES_ENV_KEY, REQUIRES_SANDBOX_KEY):
        md.pop(key, None)
    if final_tags:
        md[TAGS_KEY] = ", ".join(final_tags)
    if final_always:
        md[ALWAYS_KEY] = "true"
    if requires.get("bins"):
        md[REQUIRES_BINS_KEY] = ", ".join(requires["bins"])
    if requires.get("env"):
        md[REQUIRES_ENV_KEY] = ", ".join(requires["env"])
    if requires.get("sandbox"):
        md[REQUIRES_SANDBOX_KEY] = requires["sandbox"]

    out: dict[str, Any] = {"name": name}
    desc = description if description is not None else meta.get("description")
    out["description"] = _clip(_as_string(desc), DESCRIPTION_MAX)
    license_value = meta.get("license")
    if license_value is not None and _as_string(license_value).strip():
        out["license"] = _as_string(license_value).strip()
    compatibility = meta.get("compatibility")
    if compatibility is not None and _as_string(compatibility).strip():
        out["compatibility"] = _clip(_as_string(compatibility), COMPATIBILITY_MAX)
    tools = meta.get("allowed-tools")
    if isinstance(tools, (list, tuple)):
        tools = " ".join(str(item).strip() for item in tools if str(item).strip())
    if tools is not None and str(tools).strip():
        out["allowed-tools"] = str(tools).strip()
    if md:
        out["metadata"] = md
    return out


def render(meta: dict[str, Any], body: str) -> str:
    """Serialize frontmatter + body into ``SKILL.md`` text."""
    header = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=100).strip()
    return f"---\n{header}\n---\n\n{body.lstrip()}".rstrip() + "\n"


__all__ = [
    "ALWAYS_KEY",
    "COMPATIBILITY_MAX",
    "DESCRIPTION_MAX",
    "FrontmatterError",
    "MAX_FILES",
    "MAX_FILE_BYTES",
    "MAX_TOTAL_BYTES",
    "NAME_MAX",
    "REQUIRES_BINS_KEY",
    "REQUIRES_ENV_KEY",
    "REQUIRES_SANDBOX_KEY",
    "SKILL_FILE",
    "SPEC_FIELDS",
    "SUPPORT_FILE_SUFFIXES",
    "TAGS_KEY",
    "is_valid_name",
    "normalize_frontmatter",
    "parse_frontmatter",
    "read_always",
    "read_requires",
    "read_tags",
    "read_value",
    "render",
    "split_frontmatter",
    "split_list",
    "to_name",
    "validate_frontmatter",
]
