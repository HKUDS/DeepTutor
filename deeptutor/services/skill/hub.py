"""
Skill hub providers
===================

Import skills from external registries ("hubs") into the local skill layer.

A hub skill is the same artefact DeepTutor already speaks natively — a
directory with a ``SKILL.md`` (YAML frontmatter + markdown playbook) plus
optional support files — so importing is a fetch + adapt + install pipeline,
not a format translation:

1. **verify** — ask the hub for its security verdict on the package. A
   ``suspicious`` verdict aborts the install unless the caller explicitly
   opts out (registries of this kind have shipped malware before).
2. **fetch** — download and safely extract the package into a temp dir
   (zip-slip / zip-bomb guards live here).
3. **install** — :meth:`SkillService.install_tree` applies the import
   policy (frontmatter adaptation, ``always`` stripping, suffix whitelist)
   and records provenance in ``.hub-lock.json``.

Providers are addressed as ``<hub>:<slug>[@version]`` (e.g.
``eduhub:socratic-tutor@1.2.0``; the hub prefix defaults to ``eduhub``).
ClawHub skills can also be publisher-scoped as
``<hub>:<ownerHandle>/<slug>[@version]``.
Two provider shapes ship in v1:

* :class:`ClawHubProvider` — speaks the ClawHub HTTP API directly (search /
  download / verify), so no Node toolchain is required;
* :class:`CommandProvider` — wraps an arbitrary fetch command for registries
  that only publish a CLI. The command must drop the package into the
  directory given as ``{dest}``; everything after that goes through the same
  verify-less install gate (verdict is ``unknown``).

Extra hubs are declared in ``settings/skill_hubs.json``::

    {
      "hubs": {
        "myhub": {"type": "command", "fetch_cmd": "myhub pull {slug} --out {dest}"},
        "mirror": {"type": "clawhub", "base_url": "https://mirror.example/api/v1"}
      }
    }
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
from typing import Any, Protocol
import zipfile

import httpx

from deeptutor.services.path_service import get_path_service
from deeptutor.services.subagent.process import resolve_cli_command
from deeptutor.utils.archive_digest import member_path
from deeptutor.utils.process import no_window_kwargs

from .service import SkillImportError, SkillInstallResult, SkillService

logger = logging.getLogger(__name__)

# DeepTutor ships pointing at EduHub, its native open skill catalog: a bare
# ``install <slug>`` with no ``<hub>:`` prefix resolves here. EduHub is the
# PR-backed catalog on deeptutor.info, read-only over HTTP: new skills and
# updates arrive as pull requests (https://deeptutor.info/contribute/).
DEFAULT_HUB = "eduhub"
_CLAWHUB_BASE_URL = "https://clawhub.ai/api/v1"
_EDUHUB_BASE_URL = "https://deeptutor.info/eduhub/api/v1"
# The registry EduHub ran on before it moved to deeptutor.info. Settings files
# written back then still name it; the current catalog supersedes it.
_RETIRED_EDUHUB_BASE_URL = "https://eduhub.deeptutor.info/api/v1"
_HUBS_SETTINGS_FILE = "skill_hubs"

# Hubs available out of the box, no settings file required. Both speak the
# ClawHub HTTP protocol. A user's ``skill_hubs.json`` is layered on top and may
# override any entry (e.g. point ``eduhub`` at a local dev server).
_BUILTIN_HUBS: dict[str, dict[str, str]] = {
    "clawhub": {"type": "clawhub", "base_url": _CLAWHUB_BASE_URL},
    "eduhub": {"type": "clawhub", "base_url": _EDUHUB_BASE_URL},
}

_REF_RE = re.compile(
    r"^(?:(?P<hub>[a-z0-9][a-z0-9-]{0,31}):)?"
    r"(?:(?P<owner>[A-Za-z0-9][A-Za-z0-9._-]{0,63})/)?"
    r"(?P<slug>[a-z0-9][a-z0-9._-]{0,127})"
    r"(?:@(?P<version>[A-Za-z0-9][A-Za-z0-9._-]{0,63}))?$"
)

# Extraction bounds for a downloaded package archive. Structural safety only —
# the per-file suffix whitelist is applied later by ``install_tree``.
_ZIP_MAX_ENTRIES = 600
_ZIP_MAX_ENTRY_BYTES = 4_000_000
_ZIP_MAX_TOTAL_BYTES = 40_000_000
_ZIP_MAX_RATIO = 200.0

_HTTP_TIMEOUT = 30.0
_FETCH_CMD_TIMEOUT = 120.0


class HubError(Exception):
    """A hub interaction failed (network, protocol, or configuration)."""


@dataclass(slots=True)
class HubSkillRef:
    """One hub listing: enough to show a search row and stamp provenance."""

    hub: str
    slug: str
    owner_handle: str = ""
    display_name: str = ""
    summary: str = ""
    version: str = ""


@dataclass(slots=True)
class HubVerdict:
    """Hub security verdict, collapsed to a tri-state.

    ``ok`` — the hub vouches for the package; ``suspicious`` — the hub
    flags it (install is refused without an explicit override);
    ``unknown`` — the hub has no verdict surface or the call failed,
    so the caller should warn rather than block.
    """

    status: str  # "ok" | "suspicious" | "unknown"
    detail: str = ""


@dataclass(slots=True)
class FetchedSkill:
    """A downloaded package on local disk, pending install."""

    ref: HubSkillRef
    root: Path  # directory containing SKILL.md
    cleanup_dir: Path  # temp tree to remove once installed

    def cleanup(self) -> None:
        shutil.rmtree(self.cleanup_dir, ignore_errors=True)


@dataclass(slots=True)
class HubInstallOutcome:
    """Everything the caller needs to report an install."""

    result: SkillInstallResult
    ref: HubSkillRef
    verdict: HubVerdict


class SkillHubProvider(Protocol):
    name: str

    def search(self, query: str, *, limit: int = 10) -> list[HubSkillRef]: ...

    def fetch(self, slug: str, *, version: str | None = None) -> FetchedSkill: ...

    def verify(self, slug: str, *, version: str | None = None) -> HubVerdict: ...


# ── ref parsing ──────────────────────────────────────────────────────────


def parse_hub_ref(ref: str) -> tuple[str, str, str | None]:
    """Split ``<hub>:[<owner>/]<slug>[@version]`` into its parts; hub defaults.

    The returned slug remains publisher-scoped when an owner was supplied. Use
    :func:`split_owner_slug` at an API boundary that needs the two fields.
    """
    match = _REF_RE.match((ref or "").strip())
    if match is None:
        raise HubError(
            f"Invalid skill reference `{ref}`. Expected <hub>:[<owner>/]<slug>[@version]."
        )
    return (
        match.group("hub") or default_hub(),
        f"{match.group('owner')}/{match.group('slug')}"
        if match.group("owner")
        else match.group("slug"),
        match.group("version"),
    )


def split_owner_slug(slug: str) -> tuple[str, str]:
    """Split a publisher-scoped slug into ``(ownerHandle, slug)``."""
    owner, separator, skill_slug = (slug or "").strip().partition("/")
    if not separator:
        return "", owner
    return owner, skill_slug


def _owner_handle_from_row(row: dict[str, Any]) -> str:
    """Read ClawHub's publisher handle from its current and nested shapes."""
    handle = str(row.get("ownerHandle") or "").strip()
    for key in ("owner", "publisher"):
        owner = row.get(key)
        if isinstance(owner, dict):
            handle = handle or str(owner.get("handle") or "").strip()
    return handle


# ── safe archive extraction (directory-preserving) ──────────────────────


def _extract_skill_zip(zip_path: Path, dest: Path, *, folder: str = "") -> None:
    """Extract a package zip preserving subdirectories, defensively.

    Unlike the KB upload extractor (:func:`safe_extract_zip`), which sanitises
    names, filters by document extension and skips bad members so the rest of
    a course download still lands, a skill package is installed verbatim or
    not at all: any file type is kept, names are not rewritten, and one
    traversal segment rejects the whole package. Bomb guards mirror the
    extractor's posture. Members are streamed through ``ZipFile.open``, so no
    permission bits or links materialise.

    ``folder`` limits extraction, and the size limits, to one folder of the
    archive: a download may hold many skills when only one is wanted.
    """
    dest.mkdir(parents=True, exist_ok=True)
    dest_root = dest.resolve()
    total = 0
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise SkillImportError(f"Downloaded package is not a valid zip: {exc}") from exc
    with archive:
        members: list[tuple[zipfile.ZipInfo, str, Path]] = []
        for info in archive.infolist():
            raw = info.filename.replace("\\", "/")
            rel = Path(raw)
            if rel.is_absolute() or ".." in rel.parts:
                raise SkillImportError(f"Illegal path in package archive: {raw}")
            if member_path(info) is not None and rel.is_relative_to(folder):
                members.append((info, raw, rel))
        if len(members) > _ZIP_MAX_ENTRIES:
            raise SkillImportError("Package archive has too many entries.")
        for info, raw, rel in members:
            if info.file_size > _ZIP_MAX_ENTRY_BYTES:
                raise SkillImportError(f"Package entry too large: {raw}")
            if info.compress_size > 0:
                if info.file_size / info.compress_size > _ZIP_MAX_RATIO:
                    raise SkillImportError(f"Suspicious compression ratio: {raw}")
            total += info.file_size
            if total > _ZIP_MAX_TOTAL_BYTES:
                raise SkillImportError("Package archive exceeds the size limit.")
            target = (dest_root / rel).resolve()
            if not target.is_relative_to(dest_root):  # defense in depth
                raise SkillImportError(f"Illegal path in package archive: {raw}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as sink:
                shutil.copyfileobj(source, sink, length=1 << 16)
            if target.stat().st_size > info.file_size:
                target.unlink(missing_ok=True)
                raise SkillImportError(f"Entry decompressed past declared size: {raw}")


def _locate_package_root(extracted: Path) -> Path:
    """Find the directory holding ``SKILL.md`` (top level or one wrapper deep).

    Hub zips routinely wrap the package in a single named folder; anything
    deeper or ambiguous is rejected rather than guessed at.
    """
    if (extracted / "SKILL.md").is_file():
        return extracted
    subdirs = [p for p in extracted.iterdir() if p.is_dir()]
    if len(subdirs) == 1 and (subdirs[0] / "SKILL.md").is_file():
        return subdirs[0]
    raise SkillImportError("Package does not contain a SKILL.md.")


# ── providers ─────────────────────────────────────────────────────────────


class ClawHubProvider:
    """ClawHub registry over its public read-only HTTP API.

    Speaking HTTP directly (instead of shelling out to the ``clawhub`` npm
    CLI) keeps the pipeline free of a Node toolchain dependency and lets the
    security verdict gate run inside our install path.
    """

    def __init__(
        self,
        name: str = "clawhub",
        *,
        base_url: str = _CLAWHUB_BASE_URL,
        client: httpx.Client | None = None,
    ) -> None:
        self.name = name
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=_HTTP_TIMEOUT, follow_redirects=True)

    @property
    def base_url(self) -> str:
        """The configured ``/api/v1`` base URL (used to derive the web origin)."""
        return self._base_url

    @property
    def web_origin(self) -> str:
        """The hub's website origin — ``base_url`` minus the ``/api/...`` suffix.

        Used to build "view on EduHub" links for the in-app skill browser.
        """
        marker = "/api/"
        idx = self._base_url.find(marker)
        return self._base_url[:idx] if idx != -1 else self._base_url

    def _get(self, path: str, **params: Any) -> httpx.Response:
        url = f"{self._base_url}{path}"
        try:
            response = self._client.get(
                url, params={k: v for k, v in params.items() if v is not None}
            )
        except httpx.HTTPError as exc:
            raise HubError(f"{self.name}: request failed: {exc}") from exc
        if response.status_code == 404:
            raise HubError(f"{self.name}: not found: {path}")
        if response.status_code >= 400:
            raise HubError(
                f"{self.name}: HTTP {response.status_code} for {path}: {response.text[:200]}"
            )
        return response

    def get_site_json(self, path: str) -> Any:
        """Read one static JSON file from the hub's website (not its API)."""
        try:
            response = self._client.get(f"{self.web_origin}{path}")
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HubError(f"{self.name}: could not read {path}: {exc}") from exc

    def report_search_hits(self, resource_ids: list[str]) -> None:
        """Credit resources a local search found. Best effort: ids only, no query."""
        try:
            self._client.post(
                f"{self._base_url}/search-hits", json={"resources": resource_ids}, timeout=5.0
            )
        except httpx.HTTPError:
            logger.debug("%s: could not report search hits", self.name)

    def search(self, query: str, *, limit: int = 10) -> list[HubSkillRef]:
        response = self._get("/search", q=query, limit=limit)
        try:
            payload = response.json()
        except ValueError as exc:
            raise HubError(f"{self.name}: search returned invalid JSON") from exc
        rows = payload if isinstance(payload, list) else None
        if rows is None and isinstance(payload, dict):
            for key in ("results", "items", "skills"):
                if isinstance(payload.get(key), list):
                    rows = payload[key]
                    break
        if rows is None:
            raise HubError(f"{self.name}: unrecognised search response shape")
        refs: list[HubSkillRef] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            slug = str(row.get("slug") or "").strip()
            if not slug:
                continue
            refs.append(
                HubSkillRef(
                    hub=self.name,
                    slug=slug,
                    owner_handle=_owner_handle_from_row(row),
                    display_name=str(row.get("displayName") or row.get("name") or slug),
                    summary=str(row.get("summary") or row.get("description") or ""),
                    version=str(row.get("version") or ""),
                )
            )
        return refs

    def verify(self, slug: str, *, version: str | None = None) -> HubVerdict:
        owner_handle, skill_slug = split_owner_slug(slug)
        try:
            response = self._get(
                f"/skills/{skill_slug}/verify",
                version=version,
                tag=None if version else "latest",
                ownerHandle=owner_handle or None,
            )
            payload = response.json()
        except (HubError, ValueError) as exc:
            return HubVerdict(status="unknown", detail=str(exc))
        if not isinstance(payload, dict):
            return HubVerdict(status="unknown", detail="unrecognised verify response")
        decision = str(payload.get("decision") or "").strip().lower()
        if payload.get("ok") is True:
            return HubVerdict(status="ok", detail=decision)
        return HubVerdict(status="suspicious", detail=decision or "hub flagged this package")

    def fetch(self, slug: str, *, version: str | None = None) -> FetchedSkill:
        owner_handle, skill_slug = split_owner_slug(slug)
        response = self._get(
            "/download",
            slug=skill_slug,
            version=version,
            tag=None if version else "latest",
            ownerHandle=owner_handle or None,
        )
        tmp = Path(tempfile.mkdtemp(prefix="deeptutor-skill-"))
        try:
            zip_path = tmp / "package.zip"
            zip_path.write_bytes(response.content)
            extracted = tmp / "extracted"
            _extract_skill_zip(zip_path, extracted)
            root = _locate_package_root(extracted)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        resolved_version = version or self._latest_version(slug)
        return FetchedSkill(
            ref=HubSkillRef(
                hub=self.name,
                slug=skill_slug,
                owner_handle=owner_handle,
                version=resolved_version,
            ),
            root=root,
            cleanup_dir=tmp,
        )

    def _latest_version(self, slug: str) -> str:
        """Resolve the version actually served by an untagged download."""
        owner_handle, skill_slug = split_owner_slug(slug)
        try:
            payload = self._get(f"/skills/{skill_slug}", ownerHandle=owner_handle or None).json()
        except (HubError, ValueError):
            return ""
        if not isinstance(payload, dict):
            return ""
        latest = payload.get("latestVersion") or payload.get("latest_version")
        if isinstance(latest, dict):
            latest = latest.get("version")
        if latest is None and isinstance(payload.get("skill"), dict):
            latest = payload["skill"].get("latestVersion")
        return str(latest or "").strip()

    @staticmethod
    def _listing_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
        """Normalise one hub catalog/detail row into a display-ready dict."""
        slug = str(row.get("slug") or "").strip()
        if not slug:
            return None
        stats = row.get("stats") if isinstance(row.get("stats"), dict) else {}
        owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
        owner_handle = _owner_handle_from_row(row)
        return {
            "slug": slug,
            "owner_handle": owner_handle,
            "name": str(row.get("displayName") or row.get("name") or slug),
            "summary": str(row.get("summary") or row.get("description") or ""),
            "version": str(row.get("version") or ""),
            "downloads": int(stats.get("downloads") or 0),
            "stars": int(stats.get("stars") or 0),
            "owner": str(owner.get("displayName") or row.get("ownerHandle") or ""),
            "owner_url": str(owner.get("htmlUrl") or ""),
            "updated_at": row.get("updatedAt"),
        }

    def catalog(
        self, *, query: str = "", limit: int = 50, sort: str = "createdAt"
    ) -> list[dict[str, Any]]:
        """List skills published on the hub, for the in-app skill browser.

        Uses ``/search`` when a query is given (server-side relevance) and the
        plain ``/skills`` explore feed otherwise. Rows carry display name,
        summary, version, download/star counts and owner — everything the
        DeepTutor-native browser renders without a second round-trip.
        """
        if query.strip():
            response = self._get("/search", q=query.strip(), limit=limit)
        else:
            response = self._get("/skills", limit=limit, sort=sort)
        try:
            payload = response.json()
        except ValueError as exc:
            raise HubError(f"{self.name}: catalog returned invalid JSON") from exc
        rows = payload if isinstance(payload, list) else None
        if rows is None and isinstance(payload, dict):
            for key in ("results", "skills", "items"):
                if isinstance(payload.get(key), list):
                    rows = payload[key]
                    break
        if rows is None:
            raise HubError(f"{self.name}: unrecognised catalog response shape")
        out: list[dict[str, Any]] = []
        for row in rows:
            if isinstance(row, dict):
                listing = self._listing_from_row(row)
                if listing is not None:
                    out.append(listing)
        return out

    def detail(self, slug: str) -> dict[str, Any]:
        """Full metadata + SKILL.md body for one hub skill (browser detail view)."""
        owner_handle, skill_slug = split_owner_slug(slug)
        try:
            payload = self._get(f"/skills/{skill_slug}", ownerHandle=owner_handle or None).json()
        except ValueError as exc:
            raise HubError(f"{self.name}: skill detail returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise HubError(f"{self.name}: unrecognised skill detail shape")
        skill = payload.get("skill") if isinstance(payload.get("skill"), dict) else payload
        listing = self._listing_from_row(skill) or {
            "slug": skill_slug,
            "name": skill_slug,
        }
        listing.setdefault("owner_handle", owner_handle)
        # Owner sometimes lives at the envelope top level, not inside ``skill``.
        if not listing.get("owner") and isinstance(payload.get("owner"), dict):
            owner = payload["owner"]
            listing["owner"] = str(owner.get("displayName") or owner.get("handle") or "")
            listing["owner_url"] = str(owner.get("htmlUrl") or "")
        dist = payload.get("distTags") if isinstance(payload.get("distTags"), dict) else {}
        listing["version"] = str(dist.get("latest") or listing.get("version") or "")
        listing["content"] = str(skill.get("description") or "")
        # EduHub's ``tags`` field is a dist-tags map; the topical labels live in
        # ``keywords``. Fall back to a list-shaped ``tags`` for other hubs.
        keywords = skill.get("keywords")
        if not isinstance(keywords, list):
            keywords = skill.get("tags") if isinstance(skill.get("tags"), list) else []
        listing["tags"] = [str(t) for t in keywords if str(t).strip()]
        return listing


class CommandProvider:
    """Generic fetch-by-command provider for registries without a public API.

    The configured ``fetch_cmd`` template receives ``{slug}``, ``{version}``
    (empty string when unpinned) and ``{dest}`` — it must leave the package
    (a ``SKILL.md`` tree, or a zip we can extract) under ``{dest}``. The
    command runs without a shell; pipes and substitutions won't work, which
    is the point.
    """

    def __init__(self, name: str, *, fetch_cmd: str) -> None:
        self.name = name
        self._fetch_cmd = fetch_cmd

    def search(self, query: str, *, limit: int = 10) -> list[HubSkillRef]:
        raise HubError(f"{self.name}: this hub does not support search.")

    def verify(self, slug: str, *, version: str | None = None) -> HubVerdict:
        return HubVerdict(status="unknown", detail="command hubs have no verdict API")

    def fetch(self, slug: str, *, version: str | None = None) -> FetchedSkill:
        tmp = Path(tempfile.mkdtemp(prefix="deeptutor-skill-"))
        dest = tmp / "fetched"
        dest.mkdir()
        # On Windows a CLI installed by npm is a ``.cmd`` shim, which a bare
        # command name does not find: resolve it through PATH and PATHEXT.
        argv = resolve_cli_command(
            [
                part.format(slug=slug, version=version or "", dest=str(dest))
                for part in shlex.split(self._fetch_cmd)
            ]
        )
        try:
            completed = subprocess.run(
                argv,
                cwd=str(tmp),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                # A CLI written in Python uses the ANSI code page otherwise.
                env={**os.environ, "PYTHONUTF8": "1"},
                timeout=_FETCH_CMD_TIMEOUT,
                check=False,
                **no_window_kwargs(),
            )
            if completed.returncode != 0:
                raise HubError(
                    f"{self.name}: fetch command failed "
                    f"({completed.returncode}): {(completed.stderr or completed.stdout)[:300]}"
                )
            root = self._resolve_fetched_root(dest, tmp)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return FetchedSkill(
            ref=HubSkillRef(hub=self.name, slug=slug, version=version or ""),
            root=root,
            cleanup_dir=tmp,
        )

    @staticmethod
    def _resolve_fetched_root(dest: Path, tmp: Path) -> Path:
        """Accept either an extracted tree or a single zip in ``dest``."""
        zips = sorted(dest.glob("*.zip"))
        if len(zips) == 1 and not (dest / "SKILL.md").is_file():
            extracted = tmp / "extracted"
            _extract_skill_zip(zips[0], extracted)
            return _locate_package_root(extracted)
        return _locate_package_root(dest)


# ── provider registry ─────────────────────────────────────────────────────


def _load_hub_config() -> dict[str, Any]:
    """Read the whole skill_hubs settings doc (``{}`` if absent/unreadable)."""
    try:
        path = get_path_service().get_settings_file(_HUBS_SETTINGS_FILE)
    except Exception:
        return {}
    if not isinstance(path, Path) or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("skill_hubs settings file is unreadable; ignoring it")
        return {}
    return data if isinstance(data, dict) else {}


def _load_hub_settings() -> dict[str, dict[str, Any]]:
    hubs = _load_hub_config().get("hubs")
    if not isinstance(hubs, dict):
        return {}
    return {str(name): value for name, value in hubs.items() if isinstance(value, dict)}


def default_hub() -> str:
    """The hub used when a ref carries no ``<hub>:`` prefix.

    Settings-driven (``"default": "eduhub"`` in skill_hubs.json) so a
    deployment can point the bare ``install <slug>`` at its own hub without
    forking the code; falls back to the built-in ``eduhub``.
    """
    chosen = str(_load_hub_config().get("default") or "").strip().lower()
    return chosen or DEFAULT_HUB


def get_hub_provider(name: str) -> SkillHubProvider:
    """Resolve a hub name to a provider.

    Built-in hubs (``eduhub``, ``clawhub``) work with no configuration; entries
    in ``settings/skill_hubs.json`` are layered on top and override built-ins.
    """
    hub = (name or DEFAULT_HUB).strip().lower()
    configured = _load_hub_settings().get(hub) or _BUILTIN_HUBS.get(hub)
    if configured is not None:
        kind = str(configured.get("type") or "").strip().lower()
        if kind == "clawhub":
            base_url = str(configured.get("base_url") or _CLAWHUB_BASE_URL)
            if base_url.rstrip("/") == _RETIRED_EDUHUB_BASE_URL:
                base_url = _EDUHUB_BASE_URL
            return ClawHubProvider(hub, base_url=base_url)
        if kind == "command":
            fetch_cmd = str(configured.get("fetch_cmd") or "").strip()
            if not fetch_cmd:
                raise HubError(f"Hub `{hub}` is missing fetch_cmd in skill_hubs settings.")
            return CommandProvider(hub, fetch_cmd=fetch_cmd)
        raise HubError(f"Hub `{hub}` has unknown type `{kind}` in skill_hubs settings.")
    raise HubError(f"Unknown hub `{hub}`. Configure it in settings/skill_hubs.json.")


# ── orchestration ─────────────────────────────────────────────────────────


def install_from_hub(
    ref: str,
    *,
    service: SkillService,
    rename_to: str | None = None,
    force: bool = False,
    allow_unverified: bool = False,
    provider: SkillHubProvider | None = None,
) -> HubInstallOutcome:
    """One-shot pipeline: verify → fetch → install → record provenance.

    ``suspicious`` verdicts abort unless ``allow_unverified`` is set;
    ``unknown`` verdicts install but are stamped into provenance so the
    caller can warn. ``provider`` is injectable for tests.
    """
    hub, slug, version = parse_hub_ref(ref)
    resolved = provider or get_hub_provider(hub)
    owner_handle, skill_slug = split_owner_slug(slug)

    verdict = resolved.verify(slug, version=version)
    if verdict.status == "suspicious" and not allow_unverified:
        raise SkillImportError(
            f"{hub} flags `{slug}` as suspicious"
            + (f" ({verdict.detail})" if verdict.detail else "")
            + ". Pass --allow-unverified to install anyway."
        )

    fetched = resolved.fetch(slug, version=version)
    origin = {
        "hub": hub,
        "slug": skill_slug,
        "version": fetched.ref.version or version or "",
        "verdict": verdict.status,
        "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if owner_handle:
        origin["owner_handle"] = owner_handle
    try:
        result = service.install_tree(
            fetched.root,
            rename_to=rename_to,
            fallback_description=fetched.ref.summary or None,
            force=force,
            # Stamp the source hub as a tag so imported skills are visibly
            # grouped (e.g. an ``eduhub`` tag) in the user's Skills list.
            extra_tags=[hub],
            origin=origin,
        )
    finally:
        fetched.cleanup()
    return HubInstallOutcome(result=result, ref=fetched.ref, verdict=verdict)


__all__ = [
    "DEFAULT_HUB",
    "ClawHubProvider",
    "CommandProvider",
    "FetchedSkill",
    "HubError",
    "HubInstallOutcome",
    "HubSkillRef",
    "HubVerdict",
    "SkillHubProvider",
    "default_hub",
    "get_hub_provider",
    "install_from_hub",
    "parse_hub_ref",
]
