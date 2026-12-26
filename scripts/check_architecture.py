#!/usr/bin/env python3
"""AST-enforced dependency boundaries, including imports inside functions.

This check has three layers of rules:

1. Legacy hard rules (never baselined): core purity, app -> api,
   domain/runtime -> api, domain/runtime/core -> app, and unregistered
   top-level packages.
2. Layered dependency rules: a module in a lower layer must not import a
   module in a higher layer. Existing violations are recorded in the committed
   baseline; only new violations fail the check.
3. Special bans that cannot be expressed by top-level layers, such as
   intra-layer and intra-package dependencies.

Package-level strongly connected components are also ratcheted through the
baseline: existing cycles may shrink but must not grow or appear anew.
"""

from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import sys

# Low -> high. A module may depend on the same layer or a lower layer.
LAYER_ORDER = ("core", "infra", "runtime", "domains", "app", "api")
LAYER_INDEX = {layer: index for index, layer in enumerate(LAYER_ORDER)}

# Temporary mapping from the dependency-rules report. `services` and
# `multi_user` are mixed packages: they are recorded in the baseline under the
# layers below until they are split.
PACKAGE_LAYERS: dict[str, str] = {
    "core": "core",
    "__version__": "core",
    "response_languages": "core",
    "services": "infra",
    "utils": "infra",
    "logging": "infra",
    "events": "infra",
    "i18n": "infra",
    "config": "infra",
    "runtime": "runtime",
    "agents": "runtime",
    "modules": "runtime",
    "plugins": "runtime",
    "knowledge": "domains",
    "learning": "domains",
    "book": "domains",
    "reading": "domains",
    "partners": "domains",
    "notes": "domains",
    "co_writer": "domains",
    "multi_user": "domains",
    "capabilities": "domains",
    "tools": "domains",
    "video_learning": "domains",
    "visualizers": "domains",
    "textbook_struct": "domains",
    "app": "app",
    "api": "api",
}

# Top-level roots that are intentionally not part of the layered graph.
UNLAYERED_ROOTS = frozenset({"__main__", "skills"})

SERVICES_CONFIG_TARGETS = ("llm", "rag", "parsing", "embedding")

BASELINE_VERSION = 1


@dataclass(frozen=True, slots=True)
class ImportEdge:
    importer: str
    imported: str
    path: Path
    line: int

    @property
    def importer_root(self) -> str:
        parts = self.importer.split(".")
        return parts[1] if len(parts) > 1 else ""

    @property
    def imported_root(self) -> str:
        parts = self.imported.split(".")
        return parts[1] if len(parts) > 1 else ""


@dataclass(frozen=True, slots=True)
class RuleHit:
    edge: ImportEdge
    rule: str
    target: str

    @property
    def key(self) -> str:
        return f"{self.edge.importer} -> {self.target}"


class BaselineError(RuntimeError):
    pass


def _module_name(path: Path, project_root: Path) -> tuple[str, bool]:
    relative = path.relative_to(project_root).with_suffix("")
    parts = list(relative.parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts.pop()
    return ".".join(parts), is_package


def _resolve_from_import(
    importer: str,
    *,
    is_package: bool,
    node: ast.ImportFrom,
) -> list[str]:
    if node.level == 0:
        return [str(node.module or "")]
    package = importer.split(".") if is_package else importer.split(".")[:-1]
    ascend = node.level - 1
    prefix = package[: max(0, len(package) - ascend)]
    if node.module:
        return [".".join([*prefix, node.module])]
    return [".".join([*prefix, alias.name]) for alias in node.names]


def collect_import_edges(project_root: Path) -> list[ImportEdge]:
    package_root = project_root / "deeptutor"
    edges: list[ImportEdge] = []
    for path in sorted(package_root.rglob("*.py")):
        if "__pycache__" in path.parts or "tests" in path.parts:
            continue
        importer, is_package = _module_name(path, project_root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported_names: list[str] = []
            if isinstance(node, ast.Import):
                imported_names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported_names = _resolve_from_import(
                    importer,
                    is_package=is_package,
                    node=node,
                )
            for imported in imported_names:
                if imported == "deeptutor" or imported.startswith("deeptutor."):
                    edges.append(
                        ImportEdge(
                            importer=importer,
                            imported=imported,
                            path=path,
                            line=int(getattr(node, "lineno", 0)),
                        )
                    )
    return edges


def _is_within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _unique_roots(*roots: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(root for root in roots if root))


def hard_violations(edges: list[ImportEdge]) -> list[tuple[ImportEdge, str]]:
    """Legacy hard rules plus unregistered top-level packages."""

    violations: list[tuple[ImportEdge, str]] = []
    for edge in edges:
        source = edge.importer_root
        target = edge.imported_root
        if source == "core" and target in {"app", "api", "runtime", "services"}:
            violations.append((edge, "core may contain values/protocols only"))
        if source == "app" and target == "api":
            violations.append((edge, "application must not depend on API adapters"))
        if source not in {"", "api", "app", "core"} and target == "api":
            violations.append((edge, "domain/runtime code must not depend on API adapters"))
        if source not in {"", "api", "app"} and target == "app":
            violations.append(
                (edge, "domain/runtime code must not depend on the application facade")
            )
        for root in _unique_roots(source, target):
            if root not in PACKAGE_LAYERS and root not in UNLAYERED_ROOTS:
                violations.append(
                    (
                        edge,
                        f"unregistered top-level package `{root}` (add it to PACKAGE_LAYERS)",
                    )
                )
    return violations


def rule_hits(edges: list[ImportEdge]) -> list[RuleHit]:
    """Layered rules and special bans that are recorded in the baseline."""

    hits: list[RuleHit] = []
    for edge in edges:
        source = edge.importer_root
        target = edge.imported_root
        if (
            source in PACKAGE_LAYERS
            and target in PACKAGE_LAYERS
            and LAYER_INDEX[PACKAGE_LAYERS[source]] < LAYER_INDEX[PACKAGE_LAYERS[target]]
        ):
            hits.append(RuleHit(edge, "reverse layer dependency", target))
        if source == "utils" and target == "services":
            hits.append(RuleHit(edge, "special ban: utils must not import services", "services"))
        if (source, target) in {("notes", "co_writer"), ("co_writer", "notes")}:
            hits.append(
                RuleHit(edge, "special ban: notes and co_writer must not import each other", target)
            )
        if _is_within(edge.importer, "deeptutor.services.config"):
            for name in SERVICES_CONFIG_TARGETS:
                if _is_within(edge.imported, f"deeptutor.services.{name}"):
                    hits.append(
                        RuleHit(
                            edge,
                            f"special ban: services.config must not import services.{name}",
                            f"services.{name}",
                        )
                    )
        # These two same-layer infra dependencies are existing debt recorded in
        # the baseline; they are not part of the first batch of special bans.
        if source == "logging" and target == "services":
            hits.append(RuleHit(edge, "infra reverse dependency: logging -> services", "services"))
        if source == "i18n" and target == "services":
            hits.append(RuleHit(edge, "infra reverse dependency: i18n -> services", "services"))
    return hits


def _strongly_connected_components(graph: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for target in graph.get(node, set()):
            if target not in indices:
                visit(target)
                lowlinks[node] = min(lowlinks[node], lowlinks[target])
            elif target in on_stack:
                lowlinks[node] = min(lowlinks[node], indices[target])
        if lowlinks[node] != indices[node]:
            return
        component: list[str] = []
        while stack:
            target = stack.pop()
            on_stack.remove(target)
            component.append(target)
            if target == node:
                break
        if len(component) > 1:
            components.append(sorted(component))

    for node in sorted(graph):
        if node not in indices:
            visit(node)
    return components


def package_cycles(edges: list[ImportEdge]) -> list[tuple[str, ...]]:
    graph: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        source = edge.importer_root
        target = edge.imported_root
        if not source or not target or source == target:
            continue
        graph[source].add(target)
        graph[target]
    return sorted(tuple(component) for component in _strongly_connected_components(graph))


def _baseline_cycles(cycles: list[tuple[str, ...]]) -> set[frozenset[str]]:
    return {frozenset(cycle) for cycle in cycles}


def new_cycles(
    current: list[tuple[str, ...]], baseline: list[tuple[str, ...]]
) -> list[tuple[str, ...]]:
    allowed = _baseline_cycles(baseline)
    return [cycle for cycle in current if not any(frozenset(cycle) <= group for group in allowed)]


def stale_cycles(
    current: list[tuple[str, ...]], baseline: list[tuple[str, ...]]
) -> list[tuple[str, ...]]:
    present = _baseline_cycles(current)
    return [cycle for cycle in baseline if frozenset(cycle) not in present]


def baseline_entries(hits: list[RuleHit]) -> set[str]:
    return {hit.key for hit in hits}


def load_baseline(path: Path) -> tuple[set[str], list[tuple[str, ...]]]:
    if not path.exists():
        raise BaselineError(f"architecture baseline not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError(f"cannot read architecture baseline {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise BaselineError(f"architecture baseline {path} must be a JSON object")
    if data.get("version") != BASELINE_VERSION:
        raise BaselineError(f"architecture baseline {path} must have version {BASELINE_VERSION}")
    violations = data.get("violations")
    cycles = data.get("package_cycles")
    if not isinstance(violations, list) or not all(isinstance(item, str) for item in violations):
        raise BaselineError(f"architecture baseline {path} has invalid 'violations'")
    if len(set(violations)) != len(violations):
        raise BaselineError(f"architecture baseline {path} has duplicate 'violations'")
    if not isinstance(cycles, list) or not all(
        isinstance(cycle, list) and cycle and all(isinstance(item, str) for item in cycle)
        for cycle in cycles
    ):
        raise BaselineError(f"architecture baseline {path} has invalid 'package_cycles'")
    normalized_cycles = sorted(tuple(sorted(cycle)) for cycle in cycles)
    if len(set(normalized_cycles)) != len(normalized_cycles):
        raise BaselineError(f"architecture baseline {path} has duplicate 'package_cycles'")
    return set(violations), normalized_cycles


def write_baseline(path: Path, violation_keys: set[str], cycles: list[tuple[str, ...]]) -> None:
    payload = {
        "version": BASELINE_VERSION,
        "violations": sorted(violation_keys),
        "package_cycles": [list(cycle) for cycle in sorted(cycles)],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def compare_baselines(base_path: Path, current_path: Path, *, allow_growth: bool) -> int:
    """Fail when the current baseline grows beyond the base-branch baseline."""

    try:
        base_keys, base_cycles = load_baseline(base_path)
        current_keys, current_cycles = load_baseline(current_path)
    except BaselineError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    added_keys = sorted(current_keys - base_keys)
    added_cycles = new_cycles(current_cycles, base_cycles)
    removed = len(base_keys - current_keys)
    if added_keys or added_cycles:
        if not allow_growth:
            print("Architecture baseline grew relative to the base branch:", file=sys.stderr)
            for key in added_keys:
                print(f"- {key}", file=sys.stderr)
            for cycle in added_cycles:
                print(f"- new/enlarged package cycle: {', '.join(cycle)}", file=sys.stderr)
            print(
                "The architecture baseline may only shrink. Intentional growth needs "
                "maintainer approval via the `architecture-baseline-growth` PR label.",
                file=sys.stderr,
            )
            return 1
        print("Architecture baseline growth is allowed by --allow-growth:")
        for key in added_keys:
            print(f"- {key}")
        for cycle in added_cycles:
            print(f"- new/enlarged package cycle: {', '.join(cycle)}")
        return 0

    print(
        f"Architecture baseline did not grow: {len(base_keys)} -> {len(current_keys)} "
        f"violation entries ({removed} removed), {len(base_cycles)} -> {len(current_cycles)} "
        "package cycles"
    )
    return 0


def _print_hard_violations(root: Path, violations: list[tuple[ImportEdge, str]]) -> None:
    print("Architecture boundary violations:", file=sys.stderr)
    seen: set[tuple[Path, int, str, str]] = set()
    for edge, reason in violations:
        key = (edge.path, edge.line, reason, edge.imported)
        if key in seen:
            continue
        seen.add(key)
        print(
            f"- {edge.path.relative_to(root)}:{edge.line}: {reason}: {edge.imported}",
            file=sys.stderr,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="architecture baseline JSON (default: <root>/scripts/architecture_baseline.json)",
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="rewrite the baseline from the current violations (shrink only unless --allow-growth)",
    )
    parser.add_argument(
        "--compare-baseline",
        type=Path,
        default=None,
        metavar="BASE_BASELINE",
        help="fail if the committed baseline grew beyond this base-branch baseline",
    )
    parser.add_argument(
        "--allow-growth",
        action="store_true",
        help="allow --update-baseline or --compare-baseline to accept growth",
    )
    args = parser.parse_args(argv)
    if args.update_baseline and args.compare_baseline is not None:
        parser.error("--update-baseline and --compare-baseline are mutually exclusive")
    if args.allow_growth and not (args.update_baseline or args.compare_baseline is not None):
        parser.error("--allow-growth requires --update-baseline or --compare-baseline")

    root = args.root.resolve()
    baseline_path = (
        args.baseline
        if args.baseline is not None
        else root / "scripts" / "architecture_baseline.json"
    ).resolve()

    if args.compare_baseline is not None:
        return compare_baselines(
            args.compare_baseline.resolve(), baseline_path, allow_growth=args.allow_growth
        )

    edges = collect_import_edges(root)
    hard = hard_violations(edges)
    if hard:
        _print_hard_violations(root, hard)
        return 1

    hits = rule_hits(edges)
    hits_by_key: dict[str, list[RuleHit]] = defaultdict(list)
    for hit in hits:
        hits_by_key[hit.key].append(hit)
    current_keys = set(hits_by_key)
    current_cycles = package_cycles(edges)

    if args.update_baseline:
        if baseline_path.exists():
            try:
                baseline_keys, baseline_cycles = load_baseline(baseline_path)
            except BaselineError as exc:
                print(str(exc), file=sys.stderr)
                return 1
        else:
            baseline_keys, baseline_cycles = set(), []
        added_keys = sorted(current_keys - baseline_keys)
        added_cycles = new_cycles(current_cycles, baseline_cycles)
        if (added_keys or added_cycles) and not args.allow_growth:
            print(
                "Refusing to grow the architecture baseline; review these additions "
                "and rerun with --allow-growth if approved:",
                file=sys.stderr,
            )
            for key in added_keys:
                print(f"- {key}", file=sys.stderr)
            for cycle in added_cycles:
                print(f"- new/enlarged package cycle: {', '.join(cycle)}", file=sys.stderr)
            return 1
        write_baseline(baseline_path, current_keys, current_cycles)
        print(
            f"Architecture baseline updated: {baseline_path} "
            f"({len(current_keys)} violation entries, {len(current_cycles)} package cycles)"
        )
        return 0

    try:
        baseline_keys, baseline_cycles = load_baseline(baseline_path)
    except BaselineError as exc:
        print(str(exc), file=sys.stderr)
        print(
            "Run `python scripts/check_architecture.py --update-baseline --allow-growth` "
            "once to create it.",
            file=sys.stderr,
        )
        return 1

    added_keys = sorted(current_keys - baseline_keys)
    removed_keys = sorted(baseline_keys - current_keys)
    added_cycles = new_cycles(current_cycles, baseline_cycles)
    removed_cycles = stale_cycles(current_cycles, baseline_cycles)

    failed = False
    if added_keys:
        failed = True
        print("Architecture boundary violations (not in baseline):", file=sys.stderr)
        for key in added_keys:
            for hit in hits_by_key.get(key, []):
                location = f"{hit.edge.path.relative_to(root)}:{hit.edge.line}"
                print(f"- {key}: {hit.rule}: {location}: {hit.edge.imported}", file=sys.stderr)
    if added_cycles:
        failed = True
        print("New or enlarged package dependency cycles:", file=sys.stderr)
        for cycle in added_cycles:
            print(f"- {', '.join(cycle)}", file=sys.stderr)
    if removed_keys or removed_cycles:
        failed = True
        print(
            "Baseline entries no longer present (run `python scripts/check_architecture.py "
            "--update-baseline` to shrink the baseline):",
            file=sys.stderr,
        )
        for key in removed_keys:
            print(f"- {key}", file=sys.stderr)
        for cycle in removed_cycles:
            print(f"- {', '.join(cycle)}", file=sys.stderr)
    if failed:
        return 1

    print("Architecture boundaries: OK")
    print(
        f"Architecture baseline: {len(baseline_keys)} violation entries "
        f"covering {len(hits)} import edges, {len(baseline_cycles)} package cycle(s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
