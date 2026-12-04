import json
from pathlib import Path
from subprocess import CompletedProcess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".github/scripts"))
import docs_worker_preview as preview

RUN = {
    "id": 123,
    "head_sha": "abc",
    "head_branch": "edit",
    "html_url": "https://github.com/build",
    "head_repository": {"id": 2, "owner": {"login": "author"}},
    "pull_requests": [],
    "run_attempt": 1,
}
OPEN = {"state": "open", "number": 17, "head": {"sha": "abc", "repo": {"id": 2}, "ref": "edit"}}
CLOSED = dict(OPEN, state="closed")


class WorkerPreviewTest(unittest.TestCase):
    def test_fork_fallback_requires_unique_matching_head(self):
        with patch.object(preview, "pages", return_value=[OPEN]):
            self.assertEqual(preview.matching_pr(RUN), 17)
        with patch.object(preview, "pages", return_value=[OPEN, dict(OPEN, number=18)]):
            with self.assertRaises(RuntimeError):
                preview.matching_pr(RUN)

    def test_publish_then_close_during_upload(self):
        with (
            patch.object(preview, "pull", side_effect=[OPEN, CLOSED]),
            patch.object(
                preview, "publish", return_value="https://pr-17.example.workers.dev"
            ) as publish,
            patch.object(preview, "cleanup") as cleanup,
            patch.object(preview, "comment") as comment,
        ):
            preview.reconcile(17, RUN)
            publish.assert_called_once()
            cleanup.assert_called_once_with(17)
            comment.assert_not_called()

    def test_success_and_stale_build(self):
        with (
            patch.object(preview, "pull", return_value=OPEN),
            patch.object(
                preview, "publish", return_value="https://pr-17.example.workers.dev"
            ) as publish,
            patch.object(preview, "comment") as comment,
        ):
            preview.reconcile(17, RUN)
            preview.reconcile(17, dict(RUN, head_sha="older"))
            publish.assert_called_once()
            comment.assert_called_once()
            self.assertIn("abc", comment.call_args.args[1])

    def test_merged_and_unmerged_close_events_without_docs_paths(self):
        for merged in (True, False):
            event = {"pull_request": {"number": 17, "merged": merged}}
            with TemporaryDirectory() as tmp:
                payload = Path(tmp) / "event.json"
                payload.write_text(json.dumps(event))
                with (
                    patch.dict("os.environ", GITHUB_EVENT_PATH=str(payload)),
                    patch.object(preview, "pull", return_value=CLOSED),
                    patch.object(preview, "cleanup") as cleanup,
                ):
                    preview.main()
                    cleanup.assert_called_once_with(17)

    def test_sweep_only_removes_closed_managed_previews(self):
        with TemporaryDirectory() as tmp:
            payload = Path(tmp) / "event.json"
            payload.write_text("{}")
            with (
                patch.dict("os.environ", GITHUB_EVENT_PATH=str(payload)),
                patch.object(preview, "previews", return_value={"pr-17", "pr-18", "other"}),
                patch.object(preview, "pull", side_effect=[CLOSED, OPEN]),
                patch.object(preview, "cleanup") as cleanup,
            ):
                preview.main()
                cleanup.assert_called_once_with(17)

    def test_cleanup_confirms_absence_and_is_repeatable(self):
        with (
            patch.dict("os.environ", DOCS_PREVIEW_WORKER="docs-test"),
            patch.object(
                preview, "previews", side_effect=[{"pr-17", "pr-18"}, {"pr-18"}, {"pr-18"}]
            ),
            patch.object(preview, "wrangler") as delete,
            patch.object(preview.time, "sleep"),
            patch.object(preview, "comment") as comment,
        ):
            preview.cleanup(17)
            preview.cleanup(17)
            delete.assert_called_once_with(
                "preview",
                "delete",
                "--worker-name",
                "docs-test",
                "--name",
                "pr-17",
                "--skip-confirmation",
            )
            self.assertEqual(comment.call_count, 2)

    def test_cleanup_failure_does_not_claim_success(self):
        with (
            patch.object(preview, "previews", side_effect=RuntimeError("forbidden")),
            patch.object(preview, "comment") as comment,
        ):
            with self.assertRaises(RuntimeError):
                preview.cleanup(17)
            comment.assert_not_called()

    def test_publish_uses_downloaded_site_and_returned_url(self):
        with (
            TemporaryDirectory() as tmp,
            patch.dict(
                "os.environ",
                DOCS_PREVIEW_WORKER="docs-test",
                DOCS_COMPATIBILITY_DATE="2026-11-01",
                GITHUB_REPOSITORY="example/test",
            ),
        ):
            directory = Path(tmp)
            site = directory / "site"
            site.mkdir()
            (site / "index.html").touch()
            url = "https://example.workers.dev"

            def run_command(args, **kwargs):
                if args[0] == "gh":
                    return CompletedProcess(args, 0)
                output_file = (kwargs.get("env") or {}).get("WRANGLER_OUTPUT_FILE_PATH")
                if output_file:
                    records = (
                        {"type": "wrangler-session", "version": 1},
                        {"type": "preview", "version": 1, "preview_urls": [url]},
                    )
                    Path(output_file).write_text(
                        "".join(json.dumps(record) + "\n" for record in records),
                        encoding="utf-8",
                    )
                stdout = "Building list of assets...\n" + json.dumps({"preview": {"urls": [url]}})
                return CompletedProcess(args, 0, stdout=stdout)

            with patch.object(preview.subprocess, "run", side_effect=run_command) as run:
                self.assertEqual(preview.publish(17, RUN, directory), url)
                self.assertIn("docs-preview-1", run.call_args_list[0].args[0])
                self.assertEqual(
                    json.loads((directory / "wrangler.json").read_text())["assets"],
                    {"directory": "./site"},
                )


if __name__ == "__main__":
    unittest.main()
