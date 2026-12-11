import json
from pathlib import Path
from subprocess import CompletedProcess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".github/scripts"))
import docs_worker_preview as preview

HEAD = "a" * 40
VERSION = {"pr": 17, "head": HEAD, "base": "b" * 40, "merge": "c" * 40}
RELEASE = {
    "head": HEAD,
    "merge": VERSION["merge"],
    "url": "https://revision.example.workers.dev",
    "latest": "https://pr-17.example.workers.dev",
}
RUN = {
    "id": 123,
    "head_sha": HEAD,
    "head_branch": "edit",
    "html_url": "https://github.com/build",
    "head_repository": {"id": 2, "owner": {"login": "author"}},
    "pull_requests": [],
    "run_attempt": 1,
    "run_number": 4,
    "conclusion": "success",
}
OPEN = {"state": "open", "number": 17, "head": {"sha": HEAD, "repo": {"id": 2}, "ref": "edit"}}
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
            patch.object(preview, "pull", side_effect=[OPEN, OPEN, CLOSED]),
            patch.object(preview, "find_comment", return_value=None),
            patch.object(preview, "download", return_value=(VERSION, {})),
            patch.object(preview, "publish", return_value=RELEASE) as publish,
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
            patch.object(preview, "find_comment", return_value=None),
            patch.object(preview, "download", return_value=(VERSION, {})),
            patch.object(preview, "publish", return_value=RELEASE) as publish,
            patch.dict("os.environ", GITHUB_REPOSITORY="example/test"),
            patch.object(preview, "comment") as comment,
        ):
            preview.reconcile(17, RUN)
            preview.reconcile(17, dict(RUN, head_sha="older"))
            publish.assert_called_once()
            comment.assert_called_once()
            self.assertIn(HEAD, comment.call_args.args[1])
            self.assertIn(RELEASE["latest"], comment.call_args.args[1])
            self.assertIn(RELEASE["url"], comment.call_args.args[1])

    def test_new_commit_during_download_does_not_touch_stable_preview(self):
        changed = dict(OPEN, head=dict(OPEN["head"], sha="d" * 40))
        with (
            patch.object(preview, "pull", side_effect=[OPEN, changed]),
            patch.object(preview, "find_comment", return_value=None),
            patch.object(preview, "download", return_value=(VERSION, {})),
            patch.object(preview, "publish") as publish,
        ):
            preview.reconcile(17, RUN)
            publish.assert_not_called()

    def test_failed_build_keeps_last_verified_revision(self):
        state = {"head": "d" * 40, "published": dict(RELEASE, head="d" * 40)}
        existing = {"body": f"{preview.MARKER}\n{preview.STATE_PREFIX}{json.dumps(state)} -->"}
        with (
            patch.object(preview, "pull", return_value=OPEN),
            patch.object(preview, "find_comment", return_value=existing),
            patch.object(preview, "download") as download,
            patch.object(preview, "comment") as comment,
        ):
            preview.reconcile(17, dict(RUN, conclusion="failure"))
            download.assert_not_called()
            body = comment.call_args.args[1]
            self.assertIn("Docs build did not succeed", body)
            self.assertIn(f"[Last verified preview]({RELEASE['url']}/)", body)

    def test_pending_or_outdated_run_cannot_replace_verified_state(self):
        state = {"head": HEAD, "status": "ready", "run": [4, 2], "published": RELEASE}
        existing = {"body": f"{preview.MARKER}\n{preview.STATE_PREFIX}{json.dumps(state)} -->"}
        with (
            patch.object(preview, "pull", return_value=OPEN),
            patch.object(preview, "find_comment", return_value=existing),
            patch.object(preview, "comment") as comment,
        ):
            preview.reconcile(17, event_head=HEAD)
            preview.reconcile(17, dict(RUN, conclusion="failure"))
            preview.reconcile(17, dict(RUN, run_attempt=2, status="in_progress", conclusion=None))
            comment.assert_not_called()

    def test_rerun_can_mark_current_revision_pending(self):
        state = {"head": HEAD, "status": "ready", "run": [4, 1], "published": RELEASE}
        existing = {"body": f"{preview.MARKER}\n{preview.STATE_PREFIX}{json.dumps(state)} -->"}
        with (
            patch.object(preview, "pull", return_value=OPEN),
            patch.object(preview, "find_comment", return_value=existing),
            patch.object(preview, "comment") as comment,
        ):
            preview.reconcile(17, dict(RUN, run_attempt=2, status="in_progress", conclusion=None))
            self.assertIn("Waiting for the docs build", comment.call_args.args[1])

    def test_changed_page_links_target_revision_and_enable_review(self):
        diff = {
            "pages": [
                {
                    "route": "/zh-cn/start/",
                    "status": "modified",
                    "sections": [
                        {"id": "模型配置", "title": "模型配置"},
                    ],
                },
                {
                    "route": "/removed/",
                    "status": "deleted",
                    "source": "docs/src/content/docs/removed.md",
                },
                {"route": "//example.com/", "status": "modified"},
            ]
        }
        with patch.dict("os.environ", GITHUB_REPOSITORY="example/test"):
            message = preview.changed_pages(17, diff, RELEASE["url"])
        self.assertIn(f"{RELEASE['url']}/zh-cn/start/?review=1#%E6%A8%A1", message)
        self.assertIn("https://github.com/example/test/pull/17/files#diff-", message)
        self.assertNotIn("example.com", message)

    def test_comment_links_to_full_list_when_page_summary_is_truncated(self):
        diff = {
            "pages": [
                {"route": f"{locale}/guide-{index}/", "status": "modified"}
                for locale in ("", "/zh-cn")
                for index in range(7)
            ]
        }
        with patch.dict("os.environ", GITHUB_REPOSITORY="example/test"):
            message = preview.changed_pages(17, diff, RELEASE["url"])
        self.assertEqual(message.count("- Modified"), 10)
        self.assertIn(f"4 more in [Changed pages]({RELEASE['url']}/?review=1)", message)

    def test_merged_and_unmerged_close_events_without_docs_paths(self):
        for merged in (True, False):
            event = {"action": "closed", "pull_request": {"number": 17, "merged": merged}}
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
            metadata = site / "_preview"
            metadata.mkdir()
            (metadata / "version.json").write_text(json.dumps(VERSION))
            (metadata / "previous.json").write_text('{"url":"https://untrusted.example"}')

            def run_command(args, **kwargs):
                if args[0] == "gh":
                    return CompletedProcess(args, 0)
                output_file = (kwargs.get("env") or {}).get("WRANGLER_OUTPUT_FILE_PATH")
                if output_file:
                    records = (
                        {"type": "wrangler-session", "version": 1},
                        {
                            "type": "preview",
                            "version": 1,
                            "preview_urls": [RELEASE["latest"]],
                            "deployment_urls": [RELEASE["url"]],
                        },
                    )
                    Path(output_file).write_text(
                        "".join(json.dumps(record) + "\n" for record in records),
                        encoding="utf-8",
                    )
                return CompletedProcess(args, 0, stdout="Building list of assets...")

            with (
                patch.object(preview.subprocess, "run", side_effect=run_command) as run,
                patch.object(preview, "verify_deployment") as verify,
            ):
                older_release = dict(RELEASE, merge="d" * 40)
                self.assertEqual(preview.download(17, RUN, directory, older_release), (VERSION, {}))
                previous = json.loads((metadata / "previous.json").read_text())
                self.assertEqual(
                    previous, {"head": HEAD, "url": RELEASE["url"], "merge": older_release["merge"]}
                )
                self.assertEqual(preview.publish(17, directory, VERSION), RELEASE)
                self.assertIn("docs-preview-1", run.call_args_list[0].args[0])
                self.assertEqual(
                    [call.args for call in verify.call_args_list],
                    [(RELEASE["url"], VERSION), (RELEASE["latest"], VERSION)],
                )
                self.assertEqual(
                    json.loads((directory / "wrangler.json").read_text())["assets"],
                    {"directory": "./site"},
                )


if __name__ == "__main__":
    unittest.main()
