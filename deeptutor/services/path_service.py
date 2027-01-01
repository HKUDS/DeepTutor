#!/usr/bin/env python
"""
PathService - centralized runtime storage layout for ``data/user``.

Runtime data is constrained to:

data/user/
├── .runtime/
├── chat_history.db
├── logs/
├── settings/
└── workspace/
    ├── memory/
    ├── notebook/
    ├── co-writer/
    ├── book/
    └── chat/
        ├── chat/
        ├── deep_solve/
        ├── deep_question/
        ├── deep_research/
        ├── math_animator/
        └── _detached_exec/
"""

from pathlib import Path
import shutil
from typing import Literal, cast

from deeptutor.runtime.home import PACKAGE_ROOT, get_runtime_data_root
from deeptutor.utils.secret_files import ensure_private_directory, write_secret_text

AgentModule = Literal[
    "solve",
    "chat",
    "question",
    "research",
    "co-writer",
    "exec_workspace",
    "logs",
    "math_animator",
    "video_lesson",
]

ChatWorkspaceFeature = Literal[
    "chat",
    "deep_solve",
    "deep_question",
    "deep_research",
    "math_animator",
    "video_lesson",
    "_detached_exec",
]

WorkspaceFeature = Literal[
    "memory",
    "notebook",
    "co-writer",
    "chat",
    "book",
    "reading",
    "timed_media",
]


class PathService:
    """Runtime path manager rooted at a workspace root.

    The default root is the historical ``data/`` directory.  The optional
    multi-user layer instantiates this class with ``data/users/<uid>/`` so the
    public API can stay the same while disk writes become scoped per user.
    """

    _instance: "PathService | None" = None

    _AGENT_TO_WORKSPACE: dict[str, tuple[str, str | None]] = {
        "solve": ("chat", "deep_solve"),
        "chat": ("chat", "chat"),
        "question": ("chat", "deep_question"),
        "research": ("chat", "deep_research"),
        "math_animator": ("chat", "math_animator"),
        "video_lesson": ("chat", "video_lesson"),
        "co-writer": ("co-writer", None),
        "exec_workspace": ("chat", "_detached_exec"),
    }
    _PRIVATE_SUFFIXES = {".json", ".sqlite", ".db", ".md", ".yaml", ".yml", ".py", ".log"}

    def __init__(self, workspace_root: Path | None = None):
        self._package_root = PACKAGE_ROOT
        self._uses_default_workspace_root = workspace_root is None
        self._workspace_root = (workspace_root or get_runtime_data_root()).resolve()
        self._project_root = self._workspace_root.parent.resolve()
        self._user_data_dir = (self._workspace_root / "user").resolve()

    @classmethod
    def get_instance(cls) -> "PathService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        cls._instance = None

    @property
    def project_root(self) -> Path:
        return self._project_root

    @property
    def user_data_dir(self) -> Path:
        return self._user_data_dir

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root

    @property
    def package_root(self) -> Path:
        return self._package_root

    def get_user_root(self) -> Path:
        return self._user_data_dir

    def get_knowledge_bases_root(self) -> Path:
        return self._workspace_root / "knowledge_bases"

    def get_parse_cache_root(self) -> Path:
        """Shared, content-addressed document-parse cache.

        Lives under the workspace root (sibling of ``knowledge_bases``) so it is
        automatically scoped per user/workspace. Both knowledge-base indexing
        and question extraction draw from this one cache, keyed by
        ``(source_hash, parser_signature)`` — see ``deeptutor/services/parsing``.
        """
        return self._workspace_root / "parse_cache"

    def get_chat_history_db(self) -> Path:
        return self._user_data_dir / "chat_history.db"

    def get_public_outputs_root(self) -> Path:
        return self._user_data_dir

    def resolve_public_output_path(self, path: str | Path) -> Path | None:
        """Return a safe, public output file below this service's user root.

        Resolving and authorizing the path in one operation gives callers the
        exact canonical path they may read.  In particular, callers should not
        validate against one workspace and then reconstruct the file path from
        a different root.
        """
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = (self.get_public_outputs_root() / candidate).resolve()
        else:
            candidate = candidate.resolve()

        root = self.get_public_outputs_root().resolve()
        try:
            relative = candidate.relative_to(root)
        except ValueError:
            return None

        if not candidate.is_file():
            return None
        # Markdown is a valid generated artifact (for example, an exec tool
        # may write a report.md). Keep the private-suffix guard for settings,
        # source, and runtime files, but let the explicit public-output
        # allowlist below decide whether a .md artifact is readable.
        if candidate.suffix.lower() in self._PRIVATE_SUFFIXES - {".md"}:
            return None

        parts = relative.parts
        if parts[:3] == ("workspace", "co-writer", "audio"):
            return candidate

        # Content-workspace runtimes write chat outputs beneath their selected
        # workspace. Partner execution scopes therefore materialize the legacy
        # chat shapes as ``workspace/outputs/chat/<session>/<turn>/<kind>/...``.
        if (
            len(parts) >= 6
            and parts[:3] == ("workspace", "outputs", "chat")
            and parts[5] in {"exec", "media", "cli"}
        ):
            return candidate

        if (
            len(parts) >= 5
            and parts[:3] == ("workspace", "chat", "deep_solve")
            and "artifacts" in parts[4:]
        ):
            return candidate

        if (
            len(parts) >= 5
            and parts[:3] == ("workspace", "chat", "math_animator")
            and "artifacts" in parts[4:]
        ):
            return candidate

        # Video lessons publish only their self-contained player page; the
        # lesson source and build workspace beside it stay private.
        if (
            len(parts) == 6
            and parts[:3] == ("workspace", "chat", "video_lesson")
            and parts[4] == "artifacts"
            and parts[5] == "lesson.html"
        ):
            return candidate

        if len(parts) >= 5 and parts[:2] == ("workspace", "chat") and "code_runs" in parts[3:]:
            return candidate

        # Generated media (imagegen / videogen tools write under <task>/media/).
        if len(parts) >= 5 and parts[:2] == ("workspace", "chat") and "media" in parts[3:]:
            return candidate

        if len(parts) >= 5 and parts[:3] == ("workspace", "chat", "chat") and parts[4] == "exec":
            return candidate

        # Files a CLI app produced. One directory per turn shared by every app,
        # not one per app, so a model can render with one and post-process with
        # another. Listed explicitly rather than folded into the ``exec`` branch:
        # what is publicly linkable is worth being able to read off this function.
        if len(parts) >= 5 and parts[:3] == ("workspace", "chat", "chat") and parts[4] == "cli":
            return candidate

        if len(parts) >= 4 and parts[:3] == ("workspace", "chat", "_detached_exec"):
            return candidate

        return None

    def is_public_output_path(self, path: str | Path) -> bool:
        return self.resolve_public_output_path(path) is not None

    def get_workspace_dir(self) -> Path:
        return self._user_data_dir / "workspace"

    def get_settings_dir(self) -> Path:
        return self._user_data_dir / "settings"

    def get_runtime_state_dir(self) -> Path:
        """Private state for active runs, never part of a content workspace."""

        return self._user_data_dir / ".runtime"

    def get_settings_file(self, name: str) -> Path:
        if "." not in name:
            name = f"{name}.json"
        return self.get_settings_dir() / name

    def get_runtime_config_file(self, name: str) -> Path:
        if not name.endswith(".yaml"):
            name = f"{name}.yaml"
        return self.get_settings_dir() / name

    def get_workspace_feature_dir(self, feature: WorkspaceFeature) -> Path:
        return self.get_workspace_dir() / feature

    def get_chat_workspace_root(self) -> Path:
        return self.get_workspace_feature_dir("chat")

    def get_chat_feature_dir(self, feature: ChatWorkspaceFeature) -> Path:
        return self.get_chat_workspace_root() / feature

    def get_task_workspace(self, feature: str, task_id: str) -> Path:
        task_root = self._resolve_feature_root(feature)
        return task_root / task_id

    def get_session_workspace(self, feature: str, session_id: str) -> Path:
        session_root = self._resolve_feature_root(feature)
        return session_root / session_id

    def _resolve_feature_root(self, feature: str) -> Path:
        if feature in {
            "chat",
            "deep_solve",
            "deep_question",
            "deep_research",
            "math_animator",
            "video_lesson",
            "_detached_exec",
        }:
            return self.get_chat_feature_dir(cast(ChatWorkspaceFeature, feature))
        if feature in {"memory", "notebook", "co-writer", "book"}:
            return self.get_workspace_feature_dir(cast(WorkspaceFeature, feature))
        raise ValueError(f"Unknown workspace feature: {feature}")

    def get_agent_base_dir(self) -> Path:
        return self.get_workspace_dir()

    def get_agent_dir(self, module: str) -> Path:
        if module == "logs":
            return self.get_logs_dir()
        root_name, child_name = self._AGENT_TO_WORKSPACE[module]
        base = self.get_workspace_feature_dir(cast(WorkspaceFeature, root_name))
        return base / child_name if child_name else base

    def get_session_file(self, module: str) -> Path:
        return self.get_agent_dir(module) / "sessions.json"

    def get_task_dir(self, module: str, task_id: str) -> Path:
        return self.get_agent_dir(module) / task_id

    def get_notebook_dir(self) -> Path:
        return self.get_workspace_feature_dir("notebook")

    def get_notebook_file(self, notebook_id: str) -> Path:
        return self.get_notebook_dir() / f"{notebook_id}.json"

    def get_notebook_index_file(self) -> Path:
        return self.get_notebook_dir() / "notebooks_index.json"

    def get_memory_dir(self) -> Path:
        return self.workspace_root / "memory"

    def get_learning_journal_dir(self) -> Path:
        """Soft multi-session learning journal (#740); workspace data, unlike memory."""
        return self.workspace_root / "learning_journal"

    def get_learning_journal_file(self) -> Path:
        return self.get_learning_journal_dir() / "journal.json"

    def migrate_legacy_memory_markdown(self) -> bool:
        """Move the old workspace memory files into the canonical memory root once.

        Older versions stored loose Markdown files in
        ``data/user/workspace/memory``.  Keeping this migration out of the path
        getter is important: a read-only path lookup must never recreate files
        that the v1-to-v2 migration has already archived.
        """
        new_dir = self.get_memory_dir()
        old_dir = self.get_workspace_feature_dir("memory")
        default_root = (self.project_root / "data").resolve()
        marker = old_dir / ".migrated-to-data-memory-v2"
        if self.workspace_root != default_root or marker.exists() or not old_dir.exists():
            return False

        legacy_files = sorted(
            path for path in old_dir.iterdir() if path.is_file() and path.suffix == ".md"
        )
        if not legacy_files:
            return False

        ensure_private_directory(new_dir)
        conflict_dir = new_dir / "backup" / "legacy-workspace"
        for source in legacy_files:
            target = new_dir / source.name
            if not target.exists():
                shutil.move(str(source), str(target))
                continue
            if source.read_bytes() == target.read_bytes():
                source.unlink()
                continue

            ensure_private_directory(conflict_dir)
            conflict = conflict_dir / source.name
            counter = 1
            while conflict.exists() and conflict.read_bytes() != source.read_bytes():
                conflict = conflict_dir / f"{source.stem}-{counter}{source.suffix}"
                counter += 1
            if conflict.exists():
                source.unlink()
            else:
                shutil.move(str(source), str(conflict))

        write_secret_text(
            marker,
            "Legacy workspace memory was migrated to data/memory.\n",
        )
        return True

    def get_solve_dir(self) -> Path:
        return self.get_chat_feature_dir("deep_solve")

    def get_solve_session_file(self) -> Path:
        return self.get_session_file("solve")

    def get_solve_task_dir(self, task_id: str) -> Path:
        return self.get_task_dir("solve", task_id)

    def get_chat_dir(self) -> Path:
        return self.get_chat_feature_dir("chat")

    def get_chat_session_file(self) -> Path:
        return self.get_session_file("chat")

    def get_question_dir(self) -> Path:
        return self.get_chat_feature_dir("deep_question")

    def get_question_batch_dir(self, batch_id: str) -> Path:
        return self.get_task_dir("question", batch_id)

    def get_research_dir(self) -> Path:
        return self.get_chat_feature_dir("deep_research")

    def get_research_reports_dir(self) -> Path:
        return self.get_research_dir() / "reports"

    def get_co_writer_dir(self) -> Path:
        return self.get_workspace_feature_dir("co-writer")

    def get_co_writer_history_file(self) -> Path:
        return self.get_co_writer_dir() / "history.json"

    def get_co_writer_tool_calls_dir(self) -> Path:
        return self.get_co_writer_dir() / "tool_calls"

    def get_co_writer_audio_dir(self) -> Path:
        return self.get_co_writer_dir() / "audio"

    def get_co_writer_docs_dir(self) -> Path:
        """Root directory holding co-writer documents (one sub-directory per doc)."""
        return self.get_co_writer_dir() / "documents"

    def get_co_writer_doc_root(self, doc_id: str) -> Path:
        """Per-document root directory."""
        return self.get_co_writer_docs_dir() / f"doc_{doc_id}"

    def get_co_writer_doc_manifest(self, doc_id: str) -> Path:
        return self.get_co_writer_doc_root(doc_id) / "manifest.json"

    # ── Book Engine paths ────────────────────────────────────────────────

    def get_book_dir(self) -> Path:
        """Root directory holding all books (one sub-directory per book)."""
        return self.get_workspace_feature_dir("book")

    def get_book_root(self, book_id: str) -> Path:
        """Per-book root directory."""
        return self.get_book_dir() / f"book_{book_id}"

    def get_book_manifest_file(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "manifest.json"

    def get_book_spine_file(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "spine.json"

    def get_book_progress_file(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "progress.json"

    def get_book_inputs_file(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "inputs.json"

    def get_book_log_file(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "log.md"

    def get_book_pages_dir(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "pages"

    def get_book_page_file(self, book_id: str, page_id: str) -> Path:
        return self.get_book_pages_dir(book_id) / f"{page_id}.json"

    def get_book_learning_captures_file(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "learning_captures.json"

    def get_book_assets_dir(self, book_id: str) -> Path:
        return self.get_book_root(book_id) / "assets"

    def ensure_book_root(self, book_id: str) -> Path:
        root = self.get_book_root(book_id)
        root.mkdir(parents=True, exist_ok=True)
        (root / "pages").mkdir(parents=True, exist_ok=True)
        (root / "assets").mkdir(parents=True, exist_ok=True)
        return root

    def get_exec_workspace_dir(self) -> Path:
        return self.get_chat_feature_dir("_detached_exec")

    def get_logs_dir(self) -> Path:
        return self.get_user_root() / "logs"

    def ensure_agent_dir(self, module: str) -> Path:
        path = self.get_agent_dir(module)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def ensure_task_dir(self, module: str, task_id: str) -> Path:
        path = self.get_task_dir(module, task_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def ensure_workspace_dir(self) -> Path:
        path = self.get_workspace_dir()
        return ensure_private_directory(path)

    def ensure_notebook_dir(self) -> Path:
        path = self.get_notebook_dir()
        path.mkdir(parents=True, exist_ok=True)
        return path

    def ensure_memory_dir(self) -> Path:
        self.migrate_legacy_memory_markdown()
        path = self.get_memory_dir()
        return ensure_private_directory(path)

    def ensure_settings_dir(self) -> Path:
        path = self.get_settings_dir()
        return ensure_private_directory(path)

    def ensure_runtime_state_dir(self) -> Path:
        return ensure_private_directory(self.get_runtime_state_dir())

    def ensure_all_directories(self) -> None:
        ensure_private_directory(self.get_user_root())
        self.ensure_settings_dir()
        self.ensure_runtime_state_dir()
        self.ensure_workspace_dir()
        self.ensure_memory_dir()
        self.ensure_notebook_dir()
        ensure_private_directory(self.get_logs_dir())
        for workspace_feature in cast(tuple[WorkspaceFeature, ...], ("co-writer", "book")):
            self.get_workspace_feature_dir(workspace_feature).mkdir(parents=True, exist_ok=True)
        for chat_feature in cast(
            tuple[ChatWorkspaceFeature, ...],
            (
                "chat",
                "deep_solve",
                "deep_question",
                "deep_research",
                "math_animator",
                "video_lesson",
                "_detached_exec",
            ),
        ):
            self.get_chat_feature_dir(chat_feature).mkdir(parents=True, exist_ok=True)
        self.get_co_writer_tool_calls_dir().mkdir(parents=True, exist_ok=True)
        self.get_co_writer_audio_dir().mkdir(parents=True, exist_ok=True)
        self.get_research_reports_dir().mkdir(parents=True, exist_ok=True)


def get_shared_cache_root() -> Path:
    """Process-independent cache for public data shared across workspaces."""
    return get_runtime_data_root() / "cache"


def get_path_service() -> PathService:
    from deeptutor.multi_user.paths import get_current_path_service

    # Resolution failure is an error, never permission to read the admin's
    # data. This also prevents an invalid workspace silently falling back.
    return get_current_path_service()


__all__ = [
    "AgentModule",
    "ChatWorkspaceFeature",
    "PathService",
    "WorkspaceFeature",
    "get_path_service",
    "get_shared_cache_root",
]
