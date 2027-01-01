"""Exercise the writing lifecycle through its HTTP contract."""

import asyncio
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from docx import Document
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from deeptutor.co_writer.storage import CoWriterStorage
from deeptutor.language_learning.feedback import _check_document, _request_feedback
from deeptutor.language_learning.guidance import guide_writing
from deeptutor.language_learning.models import (
    DraftInput,
    SubmissionInput,
    TaskInput,
    WritingAnnotation,
    WritingGuidanceInput,
)
from deeptutor.language_learning.routes import get_store, router
from deeptutor.language_learning.storage import LanguageLearningStore
from deeptutor.services.path_service import PathService


class LanguageLearningTest(unittest.TestCase):
    def test_selected_hint_treats_the_excerpt_as_the_current_writing_position(self):
        with TemporaryDirectory() as temp:
            store = LanguageLearningStore(Path(temp))
            task = store.create_task(
                TaskInput(title="Invitation", instructions="Invite a friend.", target_language="en")
            )
            attempt = store.open_attempt(task.id)
            before = "🌿 Dear friend. "
            selected = "We can play games."
            following = " Please reply soon."
            text = before + selected + following
            with (
                patch("deeptutor.language_learning.guidance._resolve_feedback_model"),
                patch(
                    "deeptutor.services.settings.interface_settings.get_ui_language",
                    return_value="zh",
                ),
                patch(
                    "deeptutor.services.llm.factory.complete_with_config",
                    return_value="可以补充活动细节。",
                ) as complete,
            ):
                result = asyncio.run(
                    guide_writing(
                        store,
                        attempt.id,
                        WritingGuidanceInput(
                            mode="hint",
                            text=text,
                            draft_version=0,
                            selection=selected,
                            selection_start=len(before.encode("utf-16-le")) // 2,
                        ),
                    )
                )
                payload = json.loads(complete.await_args.args[1])
                self.assertEqual(payload["draft"], before + selected)
                self.assertEqual(payload["selection"], selected)
                self.assertEqual(payload["following_context"], following)
                self.assertEqual(result.draft_text, text)
                self.assertEqual(store.list_guidance(attempt.id)[0].selection, selected)

                asyncio.run(
                    guide_writing(
                        store,
                        attempt.id,
                        WritingGuidanceInput(
                            mode="hint",
                            text=text,
                            draft_version=0,
                        ),
                    )
                )
                payload = json.loads(complete.await_args.args[1])
                self.assertEqual(payload["draft"], text)
                self.assertNotIn("following_context", payload)

    def test_model_request_uses_submission_and_configured_feedback_language(self):
        with TemporaryDirectory() as temp:
            store = LanguageLearningStore(Path(temp))
            task = store.create_task(
                TaskInput(
                    title="Write a reply", instructions="Confirm the date.", target_language="ja"
                )
            )
            attempt = store.open_attempt(task.id)
            draft = store.save_draft(
                attempt.id, DraftInput(version=0, text="お招きありがとうございます。")
            )
            submission = store.submit(
                attempt.id,
                SubmissionInput(submission_id=uuid4(), draft_version=draft.draft_version),
            )
            store.save_draft(attempt.id, DraftInput(version=1, text="Unsubmitted text"))
            with (
                patch("deeptutor.language_learning.feedback._resolve_feedback_model"),
                patch(
                    "deeptutor.services.settings.interface_settings.get_ui_language",
                    return_value="zh",
                ),
                patch(
                    "deeptutor.services.llm.factory.complete_with_config",
                    return_value='{"annotations": []}',
                ) as complete,
            ):
                result = asyncio.run(_request_feedback(task, submission.text))
            self.assertEqual(result, {"annotations": []})
            self.assertEqual(
                json.loads(complete.await_args.args[1]),
                {
                    "target_language": "ja",
                    "explanation_language": "zh",
                    "assignment": "Confirm the date.",
                    "submission": "お招きありがとうございます。",
                },
            )

    def test_feedback_is_grounded_cached_and_version_scoped(self):
        with TemporaryDirectory() as temp:
            store = LanguageLearningStore(Path(temp))
            task = store.create_task(
                TaskInput(
                    title="Email", instructions="Reply to the invitation.", target_language="en"
                )
            )
            attempt = store.open_attempt(task.id)
            draft = store.save_draft(
                attempt.id,
                DraftInput(version=0, text="🌿 I recieved it. She go. I can coming. Best wish."),
            )
            submission = store.submit(
                attempt.id,
                SubmissionInput(submission_id=uuid4(), draft_version=draft.draft_version),
            )
            api = FastAPI()
            api.include_router(router)
            api.dependency_overrides[get_store] = lambda: store
            path = f"/writing/submissions/{submission.id}/feedback"
            spelling = {
                "kind": "spelling",
                "quote": "recieved",
                "replacement": "received",
                "explanation": "Use ei after c in this word.",
            }
            grammar = {
                "kind": "grammar",
                "quote": "She go",
                "replacement": "She goes",
                "explanation": "Use goes with she in the simple present.",
            }
            unrelated = {**spelling, "quote": "missing excerpt"}
            later_errors = [
                {**grammar, "quote": "can coming", "replacement": "can come"},
                {**grammar, "quote": "Best wish", "replacement": "Best wishes"},
            ]
            with (
                TestClient(api) as client,
                patch("deeptutor.language_learning.feedback._request_feedback") as request,
            ):
                request.side_effect = [
                    {"annotations": [unrelated]},
                    {"annotations": [grammar, unrelated, spelling]},
                    {"annotations": [unrelated]},
                    {"annotations": [spelling, grammar, *later_errors]},
                    {"annotations": []},
                ]
                self.assertEqual(client.post(path).status_code, 502)
                self.assertIsNone(store.get_submission(submission.id).feedback)
                result = client.post(path)
                self.assertEqual(result.status_code, 200, result.text)
                feedback = result.json()
                items = feedback["annotations"]
                self.assertEqual([item["kind"] for item in items], ["spelling", "grammar"])
                self.assertEqual(items[0]["start"], 5)  # Emoji occupies two JS code units.
                self.assertEqual(items[0]["quote"], "recieved")
                self.assertEqual(client.post(path).json(), feedback)
                self.assertEqual(request.await_count, 2)
                versions = client.get(f"/writing/attempts/{attempt.id}/submissions")
                self.assertEqual(versions.json()[0]["feedback"], feedback)
                self.assertEqual(client.post(path, params={"refresh": "true"}).status_code, 502)
                self.assertEqual(client.post(path).json(), feedback)
                refreshed = client.post(path, params={"refresh": "true"})
                self.assertEqual(refreshed.status_code, 200)
                self.assertEqual(len(refreshed.json()["annotations"]), 4)
                self.assertEqual(client.post(path).json(), refreshed.json())

                draft = store.save_draft(attempt.id, DraftInput(version=1, text="I received it."))
                revised = store.submit(
                    attempt.id,
                    SubmissionInput(submission_id=uuid4(), draft_version=draft.draft_version),
                )
                self.assertIsNone(revised.feedback)
                result = client.post(f"/writing/submissions/{revised.id}/feedback")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["annotations"], [])
                self.assertEqual(
                    client.post(f"/writing/submissions/{uuid4()}/feedback").status_code, 404
                )

    def test_long_feedback_reviews_every_section_and_preserves_offsets(self):
        task = TaskInput(title="Email", instructions="Write a letter.", target_language="en")
        with TemporaryDirectory() as temp:
            stored_task = LanguageLearningStore(Path(temp)).create_task(task)
            text = "🌿 Recieve the letter. " * 6
            reviewed: list[str] = []

            async def review_section(_task, section, **_context):
                reviewed.append(section)
                return {
                    "annotations": [
                        {
                            "kind": "spelling",
                            "quote": "Recieve",
                            "replacement": "Receive",
                            "explanation": "Use ei after c.",
                        }
                    ]
                }

            with (
                patch("deeptutor.language_learning.feedback._SECTION_SIZE", 27),
                patch(
                    "deeptutor.language_learning.feedback._request_feedback",
                    side_effect=review_section,
                ),
            ):
                annotations = asyncio.run(_check_document(stored_task, text))
            self.assertEqual("".join(reviewed), text)
            self.assertEqual(len(annotations), 6)
            encoded = text.encode("utf-16-le")
            self.assertTrue(
                all(
                    encoded[2 * item.start : 2 * item.end].decode("utf-16-le") == "Recieve"
                    for item in annotations
                )
            )
            self.assertEqual(len({item.start for item in annotations}), 6)

    def test_document_material_imports(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            notes = CoWriterStorage(PathService(root / "notes"))
            note = notes.create_document(title="Email", content="Please reply in Japanese.")
            store = LanguageLearningStore(root / "writing")
            app = FastAPI()
            app.include_router(router)
            app.dependency_overrides[get_store] = lambda: store
            with (
                TestClient(app) as client,
                patch("deeptutor.co_writer.storage.get_co_writer_storage", return_value=notes),
            ):
                response = client.post(
                    "/materials/import/co-writer", json={"document_id": note.id, "language": "en"}
                )
                self.assertEqual(response.status_code, 201, response.text)
                saved = response.json()
                self.assertEqual(saved["source_kind"], "cowriter")
                self.assertEqual(saved["source_ref"], note.id)
                self.assertEqual(saved["text"], note.content)
                self.assertEqual(
                    client.post(
                        "/materials/import/co-writer", json={"document_id": "../../not-a-doc"}
                    ).status_code,
                    422,
                )

                payload = BytesIO()
                word = Document()
                word.add_paragraph("请用日语回复这封邮件。")
                word.save(payload)
                response = client.post(
                    "/materials/import/docx",
                    files={"file": ("Prompt.docx", payload.getvalue())},
                    data={"language": "zh"},
                )
                self.assertEqual(response.status_code, 201, response.text)
                imported = response.json()
                self.assertEqual(imported["source_kind"], "docx")
                self.assertEqual(imported["title"], "Prompt")
                self.assertEqual(imported["language"], "zh")
                self.assertEqual(imported["text"], "请用日语回复这封邮件。")
                self.assertEqual(
                    client.post(
                        "/materials/import/docx", files={"file": ("broken.docx", b"invalid")}
                    ).status_code,
                    422,
                )
                self.assertEqual(client.get("/materials").json(), [imported, saved])
                self.assertEqual([item.id for item in notes.list_documents()], [note.id])

    def test_writing_lifecycle(self):
        with TemporaryDirectory() as temp:
            app = FastAPI()
            app.include_router(router)

            def workspace_store(request: Request):
                workspace = "other" if request.headers.get("X-Test-Workspace") else "general"
                return LanguageLearningStore(Path(temp) / workspace)

            app.dependency_overrides[get_store] = workspace_store
            with TestClient(app) as client:
                material = client.post(
                    "/materials",
                    json={"title": "酒店邮件", "text": "可以寄存行李。", "language": "zh"},
                )
                self.assertEqual(material.status_code, 201)
                data = {
                    "title": "Reply to the hotel",
                    "instructions": "Confirm your reservation.",
                    "target_language": "ja",
                    "material_id": material.json()["id"],
                }
                task = client.post("/writing/tasks", json=data)
                self.assertEqual(task.status_code, 201)
                self.assertEqual(task.json()["material_snapshot"]["language"], "zh")
                self.assertEqual(task.json()["target_language"], "ja")
                task_path = "/writing/tasks/" + task.json()["id"]
                second_material = client.post(
                    "/materials", json={"title": "范文", "text": "另一篇材料。"}
                ).json()
                updated = client.put(
                    task_path + "/material", json={"material_id": second_material["id"]}
                )
                self.assertEqual(updated.status_code, 200)
                self.assertEqual(updated.json()["material_snapshot"]["text"], "另一篇材料。")
                self.assertEqual(client.get(task_path).json()["material_id"], second_material["id"])
                self.assertEqual(
                    client.put(task_path + "/material", json={"material_id": None}).json()[
                        "material_snapshot"
                    ],
                    None,
                )
                self.assertEqual(
                    client.put(
                        task_path + "/material", json={"material_id": str(uuid4())}
                    ).status_code,
                    404,
                )
                attempt = client.post(task_path + "/attempts").json()
                self.assertEqual(client.post(task_path + "/attempts").json()["id"], attempt["id"])
                attempt_path = "/writing/attempts/" + attempt["id"]
                with self.subTest("empty submission"):
                    response = client.post(
                        attempt_path + "/submissions",
                        json={"submission_id": str(uuid4()), "draft_version": 0},
                    )
                    self.assertEqual(response.status_code, 422)

                first = client.put(
                    attempt_path + "/draft", json={"text": "こんにちは", "version": 0}
                )
                self.assertEqual(first.json()["draft_version"], 1)
                self.assertEqual(client.get(attempt_path).json()["draft_text"], "こんにちは")
                conflict = client.put(attempt_path + "/draft", json={"text": "stale", "version": 0})
                self.assertEqual(conflict.status_code, 409)

                submissions = attempt_path + "/submissions"
                first_request = {"submission_id": str(uuid4()), "draft_version": 1}
                first_result = client.post(submissions, json=first_request).json()
                client.put(
                    attempt_path + "/draft", json={"text": "ありがとうございます", "version": 1}
                )
                second_result = client.post(
                    submissions, json={"submission_id": str(uuid4()), "draft_version": 2}
                ).json()
                self.assertEqual(client.post(submissions, json=first_request).json(), first_result)
                self.assertEqual(client.get(submissions).json(), [second_result, first_result])
                self.assertEqual(first_result["text"], "こんにちは")
                self.assertEqual(second_result["revision_no"], 2)

                with patch(
                    "deeptutor.language_learning.feedback._check_document",
                    return_value=[
                        WritingAnnotation(
                            kind="grammar",
                            quote="ありがとう",
                            replacement="ありがとうございます",
                            explanation="Use the polite expression.",
                            start=0,
                            end=5,
                        ),
                    ],
                ):
                    review = client.post(
                        attempt_path + "/review", json={"text": "ありがとう", "draft_version": 2}
                    ).json()
                ignored_path = f"{attempt_path}/reviews/{review['id']}/ignored/0"
                ignored = client.put(ignored_path)
                self.assertEqual(ignored.status_code, 200)
                self.assertEqual(ignored.json()["ignored_annotations"], [0])
                self.assertEqual(client.put(ignored_path).json()["ignored_annotations"], [0])
                self.assertEqual(client.get(attempt_path + "/reviews").json()[0], ignored.json())
                self.assertEqual(client.put(ignored_path[:-1] + "1").status_code, 404)

                other = {"X-Test-Workspace": "other"}
                self.assertEqual(client.put(ignored_path, headers=other).status_code, 404)
                self.assertEqual(client.get("/materials", headers=other).json(), [])
                self.assertEqual(client.get(task_path, headers=other).status_code, 404)
                self.assertEqual(
                    client.post("/writing/tasks", headers=other, json=data).status_code, 404
                )
