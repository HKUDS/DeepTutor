"""Static content-contract validator for the public DeepTutor docs & manual layer.

Runs with Python only (no Node.js, no Astro build, no secrets). Contributors
and CI invoke the exact same command:

    python3 docs/scripts/check_content.py
    python3 docs/scripts/check_content.py staged-locales

Pages are written in one language. A page may exist in any subset of the
contract's locales; the site shows readers an existing version when theirs is
missing, so no translation is required.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "docs"
CONTRACT_PATH = DOCS_DIR / "contract" / "site.contract.json"
MANIFEST = ROOT / "assets" / "figs" / "web-dev" / "manifest.json"
CHANNELS = ROOT / "deeptutor" / "partners" / "channels"
CHANNEL_SCHEMA = ROOT / "deeptutor" / "partners" / "config" / "schema.py"

SKIP_CHANNEL_MODULES = {"base", "manager", "registry", "weixin_qr", "lark_http"}
SHARED_SWITCHES = {"enabled", "send_progress", "send_tool_hints", "streaming", "allow_from"}

# Top-level entries permitted directly inside `docs/` in the public repo.
ALLOWED_DOCS_TOP_LEVEL = {
    "README.md",
    "contract",
    "data",
    "media",
    "pages",
    "scripts",
    "tests",
}

FENCED_BLOCK_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)

# Detects raw HTML / JSX opening tags (e.g. `<script>`, `<CardGrid>`, `<img ...>`).
HTML_TAG_RE = re.compile(r"<([A-Za-z][A-Za-z0-9_-]*)(?=[\s/>])([^>]*)>", re.DOTALL)
EVENT_HANDLER_RE = re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE)
DANGEROUS_URI_RE = re.compile(r"\b(?:javascript|vbscript)\s*:|data\s*:\s*text/html", re.IGNORECASE)
ESM_LINE_RE = re.compile(
    r"^[ \t]*(?:import\s+(?:[\w*{}\s,]+\s+from\s+)?['\"]|export\s+(?:default|const|let|var|function|class|type|interface)\b)",
    re.MULTILINE,
)

GITHUB_LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")

MD_LINK_RE = re.compile(r"(!?)\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
HTML_ATTR_URL_RE = re.compile(r"""\b(href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def load_contract() -> dict[str, Any]:
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def load_frontmatter_schema(contract: dict[str, Any]) -> dict[str, Any]:
    schema_path = ROOT / contract["paths"]["frontmatterSchema"]
    return json.loads(schema_path.read_text(encoding="utf-8"))


def strip_code_and_comments(body: str) -> str:
    text = FENCED_BLOCK_RE.sub("", body)
    text = INLINE_CODE_RE.sub("", text)
    text = HTML_COMMENT_RE.sub("", text)
    return text


def split_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, str | None]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return None, text, "missing YAML frontmatter block"
    try:
        parsed = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return None, text[match.end() :], f"invalid YAML frontmatter: {exc}"
    if not isinstance(parsed, dict):
        return None, text[match.end() :], "frontmatter must be a YAML mapping"
    return parsed, text[match.end() :], None


def page_rel_to_url(rel_posix: str, contract: dict[str, Any]) -> str | None:
    """Map a path relative to `docs/pages/` to its canonical site URL."""
    parts = rel_posix.split("/")
    if len(parts) < 3:
        return None
    locale_dir = parts[0]
    locales = contract["locales"]
    locale_cfg = None
    for cfg in locales.values():
        if cfg["dir"] == locale_dir:
            locale_cfg = cfg
            break
    if locale_cfg is None:
        return None
    area = parts[1]
    if area not in contract["areas"]:
        return None
    rest = "/".join(parts[2:])
    if not rest.endswith(".md"):
        return None
    stem = rest[:-3]
    if stem == "index":
        slug = ""
    elif stem.endswith("/index"):
        slug = stem[: -len("/index")]
    else:
        slug = stem
    prefix = locale_cfg["urlPrefix"]
    area_base = contract["areas"][area]["urlBase"]
    if slug:
        return f"{prefix}{area_base}/{slug}/"
    return f"{prefix}{area_base}/"


def locale_prefixes(contract: dict[str, Any]) -> list[str]:
    """URL prefixes of every site locale, e.g. ["", "/zh-cn", "/ja"]."""
    return [cfg["urlPrefix"] for cfg in contract["locales"].values()]


def strip_locale_prefix(url: str, contract: dict[str, Any]) -> str:
    """`/ja/docs/x/` -> `/docs/x/`; `/zh-cn/` -> `/`. Root URLs pass through."""
    for prefix in locale_prefixes(contract):
        if prefix and (url == prefix or url.startswith(prefix + "/")):
            return url[len(prefix) :] or "/"
    return url


def load_audiences(contract: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    errors: list[str] = []
    audiences_path = ROOT / contract["areas"]["manual"]["audiencesFile"]
    if not audiences_path.is_file():
        return [], [f"missing manual audiences file: {audiences_path.relative_to(ROOT)}"]
    try:
        data = json.loads(audiences_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [], [f"{audiences_path.relative_to(ROOT)}: invalid JSON ({exc})"]
    if not isinstance(data, list) or not data:
        return [], [f"{audiences_path.relative_to(ROOT)}: must be a non-empty JSON array"]

    seen_slugs: set[str] = set()
    slug_re = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    for idx, item in enumerate(data):
        ctx = f"{audiences_path.relative_to(ROOT)}[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{ctx}: must be an object")
            continue
        unknown = set(item.keys()) - {"slug", "en", "zh"}
        if unknown:
            errors.append(f"{ctx}: unknown keys {sorted(unknown)}")
        slug = item.get("slug")
        if not isinstance(slug, str) or not slug_re.match(slug):
            errors.append(f"{ctx}: invalid slug {slug!r}")
        elif slug in seen_slugs:
            errors.append(f"{ctx}: duplicate slug {slug!r}")
        else:
            seen_slugs.add(slug)
        for lang in ("en", "zh"):
            block = item.get(lang)
            if not isinstance(block, dict):
                errors.append(f"{ctx}.{lang}: must be an object")
                continue
            unknown_lang = set(block.keys()) - {"label", "description"}
            if unknown_lang:
                errors.append(f"{ctx}.{lang}: unknown keys {sorted(unknown_lang)}")
            for field, limit in (("label", 80), ("description", 240)):
                val = block.get(field)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"{ctx}.{lang}.{field}: must be a non-empty string")
                elif len(val) > limit:
                    errors.append(f"{ctx}.{lang}.{field}: exceeds {limit} chars ({len(val)})")
    return data, errors


def check_layout_and_forbidden_files(
    contract: dict[str, Any], valid_audiences: set[str]
) -> list[str]:
    errors: list[str] = []
    forbidden_exts = set(contract["security"]["forbiddenExtensions"])
    allowed_page_exts = set(contract["security"]["allowedPageExtensions"])
    locale_dirs = {cfg["dir"] for cfg in contract["locales"].values()}
    areas = set(contract["areas"].keys())

    # 1. Prevent private site shell or build artifacts from re-entering `docs/`.
    for entry in sorted(DOCS_DIR.iterdir()):
        if entry.name == ".DS_Store":
            continue
        if entry.name not in ALLOWED_DOCS_TOP_LEVEL:
            errors.append(
                f"unexpected top-level entry in docs/: {entry.relative_to(ROOT)} "
                f"(site shell and build artifacts belong in the private site repo)"
            )

    # 2. Validate every file under docs/pages/.
    pages_root = ROOT / contract["paths"]["pagesRoot"]
    if not pages_root.is_dir():
        return errors + [f"missing pages directory: {pages_root.relative_to(ROOT)}"]

    for path in sorted(pages_root.rglob("*")):
        if not path.is_file() or path.name == ".DS_Store":
            continue
        rel = path.relative_to(pages_root).as_posix()
        ext = path.suffix.lower()
        if ext in forbidden_exts or ext not in allowed_page_exts:
            errors.append(
                f"docs/pages/{rel}: disallowed file extension {ext!r} "
                f"(only {sorted(allowed_page_exts)} permitted)"
            )
            continue
        parts = rel.split("/")
        if len(parts) < 3 or parts[0] not in locale_dirs or parts[1] not in areas:
            errors.append(
                f"docs/pages/{rel}: must live under <locale>/<area>/ "
                f"(locales={sorted(locale_dirs)}, areas={sorted(areas)})"
            )
            continue
        if parts[1] == "manual":
            if len(parts) < 4:
                errors.append(
                    f"docs/pages/{rel}: manual guides must live under manual/<audience>/<guide>.md"
                )
            elif valid_audiences and parts[2] not in valid_audiences:
                errors.append(
                    f"docs/pages/{rel}: unknown manual audience {parts[2]!r} "
                    f"(not declared in docs/data/manual-audiences.json)"
                )

    # 3. Validate every file under docs/media/.
    media_root = ROOT / contract["paths"]["mediaRoot"]
    if not media_root.is_dir():
        errors.append(f"missing media directory: {media_root.relative_to(ROOT)}")
    else:
        allowed_subdirs = set(contract["media"]["allowedSubdirs"])
        allowed_media_exts = set(contract["media"]["allowedExtensions"])
        allowed_meta = set(contract["media"].get("allowedMetadataFiles", []))
        max_bytes = int(contract["media"]["maxFileBytes"])
        for path in sorted(media_root.rglob("*")):
            if not path.is_file() or path.name == ".DS_Store":
                continue
            rel = path.relative_to(media_root).as_posix()
            top = rel.split("/", 1)[0]
            if top not in allowed_subdirs:
                errors.append(f"docs/media/{rel}: must live under one of {sorted(allowed_subdirs)}")
            ext = path.suffix.lower()
            if rel not in allowed_meta:
                if ext in forbidden_exts or ext not in allowed_media_exts:
                    errors.append(
                        f"docs/media/{rel}: disallowed media extension {ext!r} "
                        f"(allowed: {sorted(allowed_media_exts)})"
                    )
            size = path.stat().st_size
            if size > max_bytes:
                errors.append(
                    f"docs/media/{rel}: file size {size} bytes exceeds max {max_bytes} bytes"
                )

    # 4. Ensure no code files sneak into docs/data/.
    data_root = ROOT / contract["paths"]["dataRoot"]
    if data_root.is_dir():
        for path in sorted(data_root.rglob("*")):
            if not path.is_file() or path.name == ".DS_Store":
                continue
            rel = path.relative_to(data_root).as_posix()
            if path.suffix.lower() != ".json":
                errors.append(f"docs/data/{rel}: only .json data files are allowed")

    return errors


def _validate_prev_next(value: Any, ctx: str) -> list[str]:
    if isinstance(value, bool):
        return []
    if isinstance(value, str):
        return [] if value.strip() else [f"{ctx}: must be a non-empty string"]
    if isinstance(value, dict):
        unknown = set(value.keys()) - {"link", "label"}
        errs = [f"{ctx}: unknown keys {sorted(unknown)}"] if unknown else []
        for k in ("link", "label"):
            if k in value and (not isinstance(value[k], str) or not value[k].strip()):
                errs.append(f"{ctx}.{k}: must be a non-empty string")
        return errs
    return [f"{ctx}: must be boolean, string, or {{link, label}} object"]


def validate_frontmatter_dict(data: dict[str, Any], schema: dict[str, Any], rel: str) -> list[str]:
    errors: list[str] = []
    props = schema["properties"]
    allowed_keys = set(props.keys())
    unknown = set(data.keys()) - allowed_keys
    if unknown:
        errors.append(f"{rel}: unknown frontmatter field(s): {', '.join(sorted(unknown))}")

    for req in schema.get("required", []):
        if req not in data:
            errors.append(f"{rel}: missing required frontmatter field `{req}`")

    title = data.get("title")
    if "title" in data:
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{rel}: `title` must be a non-empty string")
        elif len(title) > props["title"]["maxLength"]:
            errors.append(
                f"{rel}: `title` exceeds {props['title']['maxLength']} chars ({len(title)})"
            )

    desc = data.get("description")
    if "description" in data:
        if not isinstance(desc, str) or not desc.strip():
            errors.append(f"{rel}: `description` must be a non-empty string")
        elif len(desc) > props["description"]["maxLength"]:
            errors.append(
                f"{rel}: `description` exceeds {props['description']['maxLength']} chars ({len(desc)})"
            )

    quadrant = data.get("quadrant")
    if "quadrant" in data:
        allowed_q = props["quadrant"]["enum"]
        if quadrant not in allowed_q:
            errors.append(f"{rel}: `quadrant` must be one of {allowed_q}, got {quadrant!r}")

    if "sidebar" in data:
        sb = data["sidebar"]
        if not isinstance(sb, dict):
            errors.append(f"{rel}: `sidebar` must be a mapping")
        else:
            sb_props = props["sidebar"]["properties"]
            sb_unknown = set(sb.keys()) - set(sb_props.keys())
            if sb_unknown:
                errors.append(f"{rel}: unknown `sidebar` field(s): {', '.join(sorted(sb_unknown))}")
            if "order" in sb and (
                isinstance(sb["order"], bool) or not isinstance(sb["order"], (int, float))
            ):
                errors.append(f"{rel}: `sidebar.order` must be a number")
            if "label" in sb:
                if not isinstance(sb["label"], str) or not sb["label"].strip():
                    errors.append(f"{rel}: `sidebar.label` must be a non-empty string")
                elif len(sb["label"]) > sb_props["label"]["maxLength"]:
                    errors.append(f"{rel}: `sidebar.label` exceeds max length")
            if "hidden" in sb and not isinstance(sb["hidden"], bool):
                errors.append(f"{rel}: `sidebar.hidden` must be a boolean")

    for nav_key in ("prev", "next"):
        if nav_key in data:
            errors.extend(_validate_prev_next(data[nav_key], f"{rel}: `{nav_key}`"))

    if "draft" in data and not isinstance(data["draft"], bool):
        errors.append(f"{rel}: `draft` must be a boolean")

    if "contributors" in data:
        errors.extend(_validate_contributors(data["contributors"], props["contributors"], rel))

    return errors


def _validate_contributors(value: Any, spec: dict[str, Any], rel: str) -> list[str]:
    """`contributors: [{name, github}]` credits the people who wrote this version."""
    ctx = f"{rel}: `contributors`"
    if not isinstance(value, list) or not value:
        return [f"{ctx} must be a non-empty list of {{name, github}} entries"]
    errors: list[str] = []
    if len(value) > spec["maxItems"]:
        errors.append(f"{ctx} lists more than {spec['maxItems']} people")
    item_props = spec["items"]["properties"]
    seen: set[str] = set()
    for idx, item in enumerate(value):
        item_ctx = f"{ctx}[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{item_ctx} must be a mapping with `name` and `github`")
            continue
        unknown = set(item.keys()) - set(item_props.keys())
        if unknown:
            errors.append(f"{item_ctx}: unknown field(s): {', '.join(sorted(unknown))}")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{item_ctx}.name must be a non-empty string (the name to show)")
        elif len(name) > item_props["name"]["maxLength"]:
            errors.append(f"{item_ctx}.name exceeds {item_props['name']['maxLength']} chars")
        github = item.get("github")
        if not isinstance(github, str) or not GITHUB_LOGIN_RE.match(github):
            errors.append(
                f"{item_ctx}.github must be a GitHub username without `@` or URL, got {github!r}"
            )
        elif github.lower() in seen:
            errors.append(f"{item_ctx}.github {github!r} is listed twice")
        else:
            seen.add(github.lower())
    return errors


def check_body_security(body: str, contract: dict[str, Any], rel: str) -> list[str]:
    errors: list[str] = []
    cleaned = strip_code_and_comments(body)
    allowed_tags = {t.lower() for t in contract["security"]["allowedHtmlTags"]}
    forbidden_tags = {t.lower() for t in contract["security"]["forbiddenHtmlTags"]}

    if ESM_LINE_RE.search(cleaned):
        errors.append(f"{rel}: MDX/JS import or export statements are forbidden in public .md")

    for match in HTML_TAG_RE.finditer(cleaned):
        raw_tag = match.group(1)
        attrs = match.group(2)
        tag = raw_tag.lower()
        # Ignore autolinks like <https://...> or <mailto:...>
        if tag in {"http", "https", "mailto"}:
            continue
        if raw_tag[0].isupper():
            errors.append(f"{rel}: JSX component tag <{raw_tag}> is forbidden in public .md")
            continue
        if tag in forbidden_tags or tag not in allowed_tags:
            errors.append(
                f"{rel}: disallowed HTML tag <{raw_tag}> "
                f"(allowed: {', '.join(sorted(allowed_tags))})"
            )
        if EVENT_HANDLER_RE.search(attrs):
            errors.append(
                f"{rel}: inline event handler attribute (on*) is forbidden in <{raw_tag}>"
            )
        if DANGEROUS_URI_RE.search(attrs):
            errors.append(f"{rel}: dangerous URI scheme in <{raw_tag}> attributes")

    for _, url in MD_LINK_RE.findall(cleaned):
        if DANGEROUS_URI_RE.search(url):
            errors.append(f"{rel}: dangerous URI scheme in markdown link {url!r}")

    return errors


def locale_versions(paths: set[str], contract: dict[str, Any]) -> dict[str, list[str]]:
    """Map each locale-free page path (`docs/a.md`) to the locale dirs that have it."""
    order = [cfg["dir"] for cfg in contract["locales"].values()]
    versions: dict[str, list[str]] = {}
    for path in paths:
        head, _, rest = path.partition("/")
        if head in order and rest:
            versions.setdefault(rest, []).append(head)
    return {rest: sorted(dirs, key=order.index) for rest, dirs in versions.items()}


def check_locale_paths(paths: set[str], contract: dict[str, Any]) -> list[str]:
    """Every page lives under a declared locale folder. One language is enough."""
    if not paths:
        return ["no pages found in docs/pages"]
    locale_dirs = [cfg["dir"] for cfg in contract["locales"].values()]
    return [
        f"docs/pages/{path}: unknown locale folder {path.split('/', 1)[0]!r} "
        f"(use one of {', '.join(locale_dirs)})"
        for path in sorted(paths)
        if path.split("/", 1)[0] not in locale_dirs
    ]


def check_staged_locales() -> list[str]:
    contract = load_contract()
    pages_rel = contract["paths"]["pagesRoot"]
    indexed = subprocess.check_output(
        ["git", "ls-files", "-z", "--", pages_rel], cwd=ROOT, encoding="utf-8"
    )
    paths = {
        path.removeprefix(f"{pages_rel}/") for path in indexed.split("\0") if path.endswith(".md")
    }
    return check_locale_paths(paths, contract)


def check_pages_and_links(contract: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    pages_root = ROOT / contract["paths"]["pagesRoot"]
    media_root = ROOT / contract["paths"]["mediaRoot"]
    allowed_media_subdirs = set(contract["media"]["allowedSubdirs"])

    md_files = sorted(pages_root.rglob("*.md"))
    rel_paths = {p.relative_to(pages_root).as_posix() for p in md_files}
    errors = check_locale_paths(rel_paths, contract)

    # Every page and shell route renders under every locale prefix: a missing
    # version shows an existing one, so any locale's URL is a valid target.
    logical_routes = {
        strip_locale_prefix(route, contract) for route in contract.get("privateRoutes", [])
    }
    for rel in rel_paths:
        url = page_rel_to_url(rel, contract)
        if url:
            logical_routes.add(strip_locale_prefix(url, contract))
    valid_routes = {
        (prefix + route if route != "/" else (prefix + "/" if prefix else "/"))
        for prefix in locale_prefixes(contract)
        for route in logical_routes
    }

    def normalize_route(path_part: str) -> str:
        if path_part in {"", "/"}:
            return "/"
        return path_part if path_part.endswith("/") else path_part + "/"

    for path in md_files:
        rel = path.relative_to(pages_root).as_posix()
        text = path.read_text(encoding="utf-8")
        fm, body, fm_err = split_frontmatter(text)
        if fm_err or fm is None:
            errors.append(f"docs/pages/{rel}: {fm_err}")
            continue
        errors.extend(validate_frontmatter_dict(fm, schema, f"docs/pages/{rel}"))
        errors.extend(check_body_security(body, contract, f"docs/pages/{rel}"))

        # Check internal links & media references in prose/HTML (outside code blocks).
        cleaned = strip_code_and_comments(body)
        urls_to_check: list[str] = []
        for _, url in MD_LINK_RE.findall(cleaned):
            urls_to_check.append(url)
        for _, url in HTML_ATTR_URL_RE.findall(cleaned):
            urls_to_check.append(url)

        for raw_url in urls_to_check:
            if raw_url.startswith(
                ("http://", "https://", "mailto:", "data:", "#", "javascript:", "//")
            ):
                continue
            if not raw_url.startswith("/"):
                continue
            clean_path = raw_url.split("#", 1)[0].split("?", 1)[0]
            if not clean_path:
                continue
            first_seg = clean_path.lstrip("/").split("/", 1)[0]
            # Media asset reference
            if first_seg in allowed_media_subdirs:
                asset_file = media_root / clean_path.lstrip("/")
                if not asset_file.is_file():
                    errors.append(f"docs/pages/{rel}: missing media asset {raw_url}")
                continue
            # Internal site route reference
            if normalize_route(clean_path) not in valid_routes:
                errors.append(f"docs/pages/{rel}: broken internal link {raw_url}")

    return errors


def check_screenshots(contract: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    pages_root = ROOT / contract["paths"]["pagesRoot"]
    media_root = ROOT / contract["paths"]["mediaRoot"]
    public_shots = media_root / "screenshots" / "dev"
    if MANIFEST.is_file():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for row in manifest["files"]:
            name = row["file"]
            copy = public_shots / name
            if not copy.exists():
                continue
            digest = hashlib.sha256(copy.read_bytes()).hexdigest()
            if digest != row["sha256"]:
                errors.append(f"{name} sha256 {digest} != manifest {row['sha256']}")
    referenced: set[str] = set()
    for path in pages_root.rglob("*.md"):
        text = HTML_COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
        referenced.update(re.findall(r"/screenshots/dev/([A-Za-z0-9_.-]+)", text))
    for name in sorted(referenced):
        if not (public_shots / name).exists():
            errors.append(f"missing screenshot {name}")
    return errors


def check_gifs(contract: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    pages_root = ROOT / contract["paths"]["pagesRoot"]
    gifs_dir = ROOT / contract["paths"]["mediaRoot"] / "gifs"

    by_page: dict[str, set[str]] = {}
    missing: set[str] = set()
    for path in sorted(pages_root.rglob("*.md")):
        text = HTML_COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
        names = set(re.findall(r"/gifs/([A-Za-z0-9_.-]+)", text))
        rel = path.relative_to(pages_root).as_posix()
        by_page[rel] = names
        for name in names:
            if not (gifs_dir / name).exists():
                missing.add(name)
    for name in sorted(missing):
        errors.append(f"missing gif {name}")
    # Translations of one page show the same lesson GIFs. The first existing
    # version in contract order is the reference.
    for rest, dirs in sorted(locale_versions(set(by_page), contract).items()):
        ref_rel = f"{dirs[0]}/{rest}"
        for locale_dir in dirs[1:]:
            rel = f"{locale_dir}/{rest}"
            if by_page[rel] != by_page[ref_rel]:
                errors.append(
                    f"{rel} gif refs {sorted(by_page[rel])} != {ref_rel} {sorted(by_page[ref_rel])}"
                )
    return errors


def _class_fields(node: ast.ClassDef) -> list[str]:
    fields = []
    for stmt in node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            name = stmt.target.id
            if not name.startswith("_"):
                fields.append(name)
    return fields


def _class_index(paths: list[Path]) -> dict[str, tuple[list[str], list[str]]]:
    index: dict[str, tuple[list[str], list[str]]] = {}
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    bases.append(base.id)
                elif isinstance(base, ast.Attribute):
                    bases.append(base.attr)
            index[node.name] = (bases, _class_fields(node))
    return index


def _resolved_fields(
    index: dict[str, tuple[list[str], list[str]]], name: str, seen: set[str] | None = None
) -> list[str]:
    seen = seen or set()
    if name in seen or name not in index:
        return []
    seen.add(name)
    bases, fields = index[name]
    resolved: list[str] = []
    for base in bases:
        resolved.extend(_resolved_fields(index, base, seen))
    resolved.extend(fields)
    return resolved


def _channel_configs() -> dict[str, list[str]]:
    index = _class_index([CHANNEL_SCHEMA, *sorted(CHANNELS.glob("*.py"))])
    configs: dict[str, list[str]] = {}
    for path in sorted(CHANNELS.glob("*.py")):
        if path.stem in SKIP_CHANNEL_MODULES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef) or not node.name.endswith("Channel"):
                continue
            key = None
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and any(
                        isinstance(target, ast.Name) and target.id == "name"
                        for target in stmt.targets
                    )
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    key = stmt.value.value
            if not key:
                continue
            config_name = node.name.replace("Channel", "Config")
            fields = _resolved_fields(index, config_name)
            if fields:
                configs[key] = list(dict.fromkeys(fields))
    return configs


def _mentioned_fields(text: str) -> set[str]:
    names = set(re.findall(r"`([a-z][a-z0-9_]*)`", text))
    for label in re.findall(r"\*\*([^*]+)\*\*", text):
        slug = re.sub(r"[^a-z0-9_]", "", label.strip().lower().replace(" ", "_").replace("-", "_"))
        if slug:
            names.add(slug)
    return names


def _schema_sections(text: str) -> tuple[str, dict[str, str]]:
    parts = re.split(r'<a id="([^"]+)"></a>', text)
    sections: dict[str, str] = {}
    iterator = iter(parts[1:])
    for key, body in zip(iterator, iterator):
        sections[key] = body
    shared = ""
    match = re.search(
        r"## (?:Shared delivery switches|共享投递开关)(.*?)(?:\n## |\Z)", parts[0], re.S
    )
    if match:
        shared = match.group(1)
    return shared, sections


def check_channel_schema(contract: dict[str, Any]) -> list[str]:
    """The hand-written channel pages must name every config field the source declares."""
    errors: list[str] = []
    configs = _channel_configs()
    if not configs:
        return ["channel schema source produced no configs"]
    pages_root = ROOT / contract["paths"]["pagesRoot"]
    pages = {
        "en": pages_root / "en" / "docs" / "channels" / "schema.md",
        "zh": pages_root / "zh-cn" / "docs" / "channels" / "schema.md",
    }
    for locale, path in pages.items():
        if not path.is_file():
            errors.append(f"missing channel schema page: {path.relative_to(ROOT)}")
            continue
        text = path.read_text(encoding="utf-8")
        shared, sections = _schema_sections(text)
        shared_names = _mentioned_fields(shared)
        for key, fields in sorted(configs.items()):
            if f"`{key}`" not in text:
                errors.append(f"{locale} channel matrix is missing `{key}`")
            section = sections.get(key, "")
            if not section:
                errors.append(f"{locale} channel schema is missing the {key} field section")
                continue
            mentioned = _mentioned_fields(section) | (shared_names & SHARED_SWITCHES)
            missing = [field for field in fields if field not in mentioned]
            if missing:
                errors.append(f"{locale} {key} docs omit {', '.join(missing)}")
    return errors


def check_generated_reference(contract: dict[str, Any]) -> list[str]:
    """Ensure generated capabilities and HTTP route index pages match source manifests."""
    spec = importlib.util.spec_from_file_location(
        "generate_reference", Path(__file__).resolve().with_name("generate_reference.py")
    )
    if spec is None or spec.loader is None:
        return ["unable to load generate_reference.py"]
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    pages_root = ROOT / contract["paths"]["pagesRoot"]
    errors: list[str] = []
    for locale, folder in (
        ("en", pages_root / "en" / "docs"),
        ("zh", pages_root / "zh-cn" / "docs"),
    ):
        cap_path = folder / "developers" / "reference" / "capabilities.md"
        expected_cap = mod.capabilities(locale)
        if not cap_path.exists() or cap_path.read_text(encoding="utf-8") != expected_cap:
            errors.append(
                f"{cap_path.relative_to(ROOT)} drifted; run python3 docs/scripts/generate_reference.py"
            )
        http_path = folder / "developers" / "reference" / "http-api.md"
        if not http_path.exists():
            errors.append(f"{http_path.relative_to(ROOT)} is missing")
            continue
        actual_http = http_path.read_text(encoding="utf-8")
        head = (
            actual_http.split(mod.MARKER, 1)[0].rstrip() + "\n\n"
            if mod.MARKER in actual_http
            else actual_http.rstrip() + "\n\n"
        )
        expected_http = head + mod.route_index(locale)
        if actual_http != expected_http:
            errors.append(
                f"{http_path.relative_to(ROOT)} route index drifted; run python3 docs/scripts/generate_reference.py"
            )
    return errors


def run_all_checks() -> list[str]:
    contract = load_contract()
    schema = load_frontmatter_schema(contract)
    audiences, data_errors = load_audiences(contract)
    valid_audiences = {
        row["slug"]
        for row in audiences
        if isinstance(row, dict) and isinstance(row.get("slug"), str)
    }
    return (
        data_errors
        + check_layout_and_forbidden_files(contract, valid_audiences)
        + check_pages_and_links(contract, schema)
        + check_screenshots(contract)
        + check_gifs(contract)
        + check_channel_schema(contract)
        + check_generated_reference(contract)
    )


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    # `staged-parity` is the old name, kept so existing local hooks still run.
    if mode in {"staged-locales", "staged-parity"}:
        errors = check_staged_locales()
    elif mode in {"all", "source"}:
        errors = run_all_checks()
    else:
        print(f"Unknown mode: {mode!r} (expected 'all' or 'staged-locales')", file=sys.stderr)
        return 2
    if errors:
        print("\n".join(errors))
        return 1
    print("content checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
