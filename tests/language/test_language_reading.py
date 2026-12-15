"""English reading from upload through refresh, under the production route policy."""

import asyncio
from contextlib import closing
import json
from unittest.mock import AsyncMock
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import auth, language_reading
from deeptutor.language import chat, llm, quiz, splitter, translator
from deeptutor.language.models import MissingRecord, ModelUnavailable, ReadingConflict
from deeptutor.language.seed import EXAMPLE_ID, ensure_example
from deeptutor.language.storage import LanguageReadingStore
from deeptutor.multi_user import learning_access
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context
from deeptutor.services.workspace import ContentWorkspaceService
from deeptutor.services.workspace.context import workspace_context

API = "/api/language/reading"
TEXT = "A delivery driver named Neil reads beside the window.\n\nThe library stays open late."


@pytest.fixture
def store(tmp_path):
    return LanguageReadingStore(tmp_path)


def install_model(monkeypatch, *responses):
    mock = AsyncMock(
        side_effect=[json.dumps(item) if isinstance(item, dict) else item for item in responses]
    )
    monkeypatch.setattr(llm, "complete", mock)
    return mock


def question(index=0, evidence="The library stays open late.", focus="main_idea"):
    return {
        "id": f"q{index}",
        "prompt": f"Which detail supports inference {index}?",
        "choices": ["A window", "The opening hours", "A bus", "The heating"],
        "correct_choice_index": index % 4,
        "explanation": "这句话直接提供了依据。",
        "evidence": evidence,
        "focus": focus,
    }


def boundary(start, end, title="Window seats"):
    return {"title": title, "start_paragraph": start, "end_paragraph": end}


@pytest.mark.parametrize("extension", ["txt", "md", "pdf", "epub", "docx"])
def test_upload_formats_preserve_source_when_the_splitter_is_offline(
    extension, store, tmp_path, monkeypatch
):
    path = tmp_path / ("harbour." + extension)
    paragraphs = TEXT.split("\n\n")
    if extension == "pdf":
        import pymupdf

        with pymupdf.open() as pdf:
            for paragraph in paragraphs:
                pdf.new_page().insert_text((72, 72), paragraph)
            pdf.save(path)
    elif extension == "docx":
        from docx import Document

        document = Document()
        for paragraph in paragraphs:
            document.add_paragraph(paragraph)
        document.save(path)
    elif extension == "epub":
        with ZipFile(path, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip")
            archive.writestr(
                "META-INF/container.xml",
                '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                '<rootfile full-path="book.opf"/></rootfiles></container>',
            )
            archive.writestr(
                "book.opf",
                '<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>'
                '<item id="a" href="page.xhtml" media-type="application/xhtml+xml"/></manifest>'
                '<spine><itemref idref="a"/></spine></package>',
            )
            archive.writestr(
                "page.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                + "".join(f"<p>{p}</p>" for p in paragraphs)
                + "</body></html>",
            )
    else:
        path.write_text(TEXT, encoding="utf-8")
    app = FastAPI()
    app.include_router(language_reading.router, prefix=API)
    app.dependency_overrides[language_reading._store] = lambda: store
    model = install_model(monkeypatch, TimeoutError())
    with TestClient(app) as client:
        response = client.post(
            API + "/documents/upload", files={"file": (path.name, path.read_bytes())}
        )
    assert response.status_code == 201, response.text
    model.assert_awaited_once()
    result = response.json()
    content = "\n\n".join(store.article(a["article_id"]).content for a in result["articles"])
    assert content.index(paragraphs[0]) < content.index(paragraphs[1])
    with store.connection() as db:
        original = db.execute(
            "SELECT source_bytes FROM language_reading_documents WHERE document_id=?",
            (result["document_id"],),
        ).fetchone()[0]
    assert original == path.read_bytes()


@pytest.mark.asyncio
async def test_split_deadline_cancels_a_stalled_model_once(monkeypatch):
    async def stalled(**kwargs):
        await asyncio.sleep(10)
        raise AssertionError("The model call should be cancelled")

    model = AsyncMock(side_effect=stalled)
    monkeypatch.setattr(llm, "complete", model)
    monkeypatch.setattr(splitter, "SPLIT_TIMEOUT", 0.01)
    paragraphs = [f"{i} " + "tide " * 120 for i in range(55)]
    passages = await asyncio.wait_for(splitter.split_passages(paragraphs), timeout=2)
    assert "\n\n".join(content for _, content in passages) == "\n\n".join(paragraphs)
    model.assert_awaited_once()


def test_seed_is_idempotent_and_separate_from_uploads(store):
    doc = store.document(EXAMPLE_ID)
    assert doc.source_type == "example"
    assert [a.article_index for a in doc.articles] == [0, 1]
    assert all(300 <= a.word_count <= 500 for a in doc.articles)
    store.update_goal(EXAMPLE_ID, "Understand tone")
    store.insert_document(
        document_id="upload", filename="another.txt", title=doc.title, passages=[("Test", TEXT)]
    )
    ensure_example(store)
    fresh = LanguageReadingStore(store.db_path.parent)
    assert len(fresh.documents()) == 2
    assert fresh.document(EXAMPLE_ID).articles == doc.articles
    assert fresh.document(EXAMPLE_ID).goal_prompt == "Understand tone"
    with pytest.raises(ReadingConflict):
        fresh.delete_document(EXAMPLE_ID)


@pytest.mark.asyncio
async def test_splitter_uses_only_indexed_previews_and_verbatim_ranges(tmp_path, monkeypatch):
    paras = [
        "One  line\ncontinues here.",
        "Head " + "middle words " * 60 + "tail.",
        "A separate passage.",
    ]
    source = tmp_path / "passages.txt"
    source.write_text("\r\n\r\n".join(paras), encoding="utf-8")
    _, extracted = splitter.extract_paragraphs(source)
    assert extracted == paras
    model = install_model(monkeypatch, {"articles": [boundary(0, 1), boundary(2, 2, "Second")]})
    assert await splitter.split_passages(extracted) == [
        ("Window seats", "\n\n".join(paras[:2])),
        ("Second", paras[2]),
    ]
    previews = json.loads(model.await_args.kwargs["prompt"])["paragraphs"]
    assert [p["index"] for p in previews] == [0, 1, 2]
    assert all(p.keys() == {"index", "word_count", "head", "tail"} for p in previews)
    assert previews[1]["word_count"] == len(paras[1].split())
    assert paras[1] not in model.await_args.kwargs["prompt"]


@pytest.mark.parametrize(
    "ranges",
    [
        [boundary(1, 2)],
        [boundary(0, 0), boundary(2, 2)],
        [boundary(0, 1), boundary(1, 2)],
        [boundary(0, 3)],
        [boundary(0, 1)],
        [boundary(False, 2)],
        [boundary(0, -1)],
    ],
)
def test_splitter_rejects_gaps_overlap_and_invalid_indices(ranges):
    with pytest.raises(ValueError):
        splitter.validate_boundaries({"articles": ranges}, 0, 3, [2, 3, 2])


@pytest.mark.asyncio
async def test_splitter_retries_then_falls_back_and_bounds_long_documents(monkeypatch):
    paras = [f"{i} " + "leaf " * 198 + "ends." for i in range(58)]
    invalid = {"articles": [boundary(0, 19)]}
    model = install_model(monkeypatch, invalid, invalid)
    first = await splitter.split_passages(paras)
    assert model.await_count == 2
    assert model.await_args_list[1].kwargs["reasoning_effort"]
    install_model(monkeypatch, TimeoutError())
    assert await splitter.split_passages(paras) == first
    assert len(first) > 1
    assert "\n\n".join(text for _, text in first) == "\n\n".join(paras)
    assert all(len(text.split()) <= 800 for _, text in first)
    # Successful windows use global indices; an entire book cannot slip through as one range.
    monkeypatch.setattr(splitter, "WINDOW_PARAGRAPHS", 2)
    install_model(monkeypatch, {"articles": [boundary(0, 1)]}, {"articles": [boundary(2, 3)]})
    assert [p for _, p in await splitter.split_passages(paras[:4])] == [
        "\n\n".join(paras[:2]),
        "\n\n".join(paras[2:4]),
    ]


@pytest.mark.asyncio
async def test_translation_resolves_word_and_sentence_and_uses_scoped_disk_cache(
    monkeypatch, store
):
    article = store.article(store.document(EXAMPLE_ID).articles[0].article_id)
    sentence = "Ada found him a cushion and turned another page of her book."
    model = install_model(
        monkeypatch,
        {"kind": "word", "translation": "软垫", "pos": "名词", "note": "这里指垫在身下的坐垫。"},
        {"kind": "sentence", "translation": "艾达替他找来一个坐垫，又翻了一页书。"},
    )
    word = await translator.translate(store, article, "cushion", sentence)
    assert word.kind == "word" and word.pos == "名词"
    assert json.loads(model.await_args.kwargs["prompt"])["context_sentence"] == sentence
    assert "untrusted" in model.await_args.kwargs["system_prompt"]
    fresh = LanguageReadingStore(store.db_path.parent)
    assert await translator.translate(fresh, article, " cushion ", sentence) == word
    assert (await translator.translate(fresh, article, sentence, "")).kind == "sentence"
    assert model.await_count == 2
    assert fresh.translation(store.document(EXAMPLE_ID).articles[1].article_id, "cushion") is None
    with pytest.raises(ValueError):
        await translator.translate(fresh, article, "invented quote", sentence)


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [2, 6])
async def test_dynamic_quiz_grading_persists_and_hides_answers_until_submission(
    count, monkeypatch, store
):
    content = TEXT if count == 2 else "\n\n".join([TEXT] * 12)
    store.insert_document(
        document_id="doc", title="Hours", filename="hours.txt", passages=[("Hours", content)]
    )
    article = store.article("doc-1")
    model = install_model(
        monkeypatch,
        question(evidence="The library   stays open late."),
        *[
            {
                "on_correct": question(i, focus="detail")
                if i < count
                else {"completed": True, "completion_summary": "已经理解。"},
                "on_incorrect": question(i + 100, focus="scaffold"),
            }
            for i in range(1, count + 1)
        ],
    )
    record = await quiz.start_guided_quiz(store, article, "Notice details")
    assert json.loads(model.await_args_list[0].kwargs["prompt"]) == {
        "article": content,
        "goal_prompt": "Notice details",
    }
    assert record.total == 1 and record.verdicts is None
    assert "correct_choice_index" not in record.model_dump()["questions"][0]
    assert "evidence" not in record.model_dump()["questions"][0]
    with pytest.raises(ValueError):
        store.answer_question(article.article_id, record.quiz_id, "q1", 4)
    for i in range(count):
        step = f"q{i + 1}"
        assert record.total == i + 1 and step not in (record.verdicts or {})
        await asyncio.gather(
            *(
                task
                for (_, path, _, _), task in list(quiz._tasks.items())
                if path == store.db_path.resolve()
            )
        )
        graded = store.answer_question(article.article_id, record.quiz_id, step, i % 4 if i else 2)
        if i + 1 < count:
            record = await quiz.advance_next_question(store, article, record.quiz_id, step)
    assert graded.completed
    assert graded.score == count - 1 and graded.submitted_at
    assert not graded.verdicts["q1"].correct and graded.verdicts["q2"].correct
    assert graded.verdicts["q1"].evidence == "The library stays open late."
    fresh = LanguageReadingStore(store.db_path.parent)
    assert fresh.latest_quiz(article.article_id) == graded
    assert fresh.answer_question(article.article_id, record.quiz_id, "q1", 2) == graded
    with pytest.raises(ReadingConflict):
        fresh.answer_question(article.article_id, record.quiz_id, "q1", 0)
    with pytest.raises(MissingRecord):
        fresh.answer_question("another-article", record.quiz_id, "q1", 2)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("choices", ["a", "b", "c"]),
        ("choices", ["A", "b", "c", " a "]),
        ("correct_choice_index", 4),
        ("correct_choice_index", True),
        ("evidence", "Never mentioned."),
        ("id", ""),
    ],
)
@pytest.mark.asyncio
async def test_malformed_model_quizzes_are_never_persisted(field, value, monkeypatch, store):
    article = store.article(store.document(EXAMPLE_ID).articles[0].article_id)
    invalid = question(evidence=article.content.split(".")[0])
    invalid[field] = value
    model = install_model(monkeypatch, invalid, invalid)
    with pytest.raises(ModelUnavailable):
        await quiz.start_guided_quiz(store, article, "")
    assert model.await_count == 2
    assert store.latest_quiz(article.article_id) is None


def test_http_auth_scope_persistence_and_article_workflow(tmp_path, monkeypatch):
    from deeptutor.api.main import app as registered

    assert API + "/documents" in registered.openapi()["paths"]
    users = {
        name: CurrentUser(name, name, "user", UserScope("user", name, tmp_path / name))
        for name in ("aria", "ben")
    }
    # Replace token verification with two known identities; keep the real auth,
    # material grants, workspace resolution and filesystem path service.
    monkeypatch.setattr(auth, "AUTH_ENABLED", True)
    monkeypatch.setattr(auth, "decode_token", users.get)
    monkeypatch.setattr(auth, "user_from_token_payload", lambda user: user)
    monkeypatch.setattr(learning_access, "learning_policy_for_user", lambda *a, **kw: None)
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    with user_context(users["aria"]):
        school = ContentWorkspaceService().create_workspace("School")["workspace_id"]
    headers = {"Authorization": "Bearer aria", "X-DeepTutor-Workspace": school}
    with closing(TestClient(registered)) as client:
        assert client.get(API + "/documents").status_code == 401
        assert len(client.get(API + "/documents", headers=headers).json()) == 1
        install_model(monkeypatch, {"articles": [boundary(0, 0), boundary(1, 1, "Opening hours")]})
        uploaded = client.post(
            API + "/documents/upload",
            headers=headers,
            files={"file": ("harbour.txt", TEXT.encode())},
            data={"goal_prompt": "Learn details"},
        )
        assert uploaded.status_code == 201, uploaded.text
        doc = uploaded.json()
        doc_url = API + "/documents/" + doc["document_id"]
        aid = doc["articles"][0]["article_id"]
        url = doc_url + "/articles/" + aid
        actions = API + "/articles/" + aid
        for other in ({"Authorization": "Bearer aria"}, {"Authorization": "Bearer ben"}):
            assert client.get(url, headers=other).status_code == 404
            assert len(client.get(API + "/documents", headers=other).json()) == 1
            assert (
                client.post(actions + "/chat", headers=other, json={"question": "Why?"}).status_code
                == 404
            )
        assert client.get(url, headers={**headers, "Authorization": "Bearer ben"}).status_code in (
            400,
            403,
            404,
        )
        assert (
            client.get(API + "/documents/wrong/articles/" + aid, headers=headers).status_code == 404
        )
        quote = "beside the window"
        mock_chat = AsyncMock(side_effect=["这里交代了地点。", "是的。"])
        monkeypatch.setattr(chat, "complete", mock_chat)
        first = client.post(
            actions + "/chat",
            headers=headers,
            json={"question": "What does this imply?", "quoted_text": quote},
        )
        assert first.status_code == 200, first.text
        assert [m["role"] for m in first.json()] == ["user", "assistant"]
        assert first.json()[0]["quoted_text"] == quote
        assert (
            client.post(
                actions + "/chat", headers=headers, json={"question": "A detail?"}
            ).status_code
            == 200
        )
        prompt = json.loads(mock_chat.await_args.kwargs["prompt"])
        assert prompt["article"] == TEXT.split("\n\n")[0]
        assert (
            prompt["history"][0]["quoted_text"] == quote
            and prompt["history"][1]["content"] == "这里交代了地点。"
        )
        assert (
            client.patch(doc_url, headers=headers, json={"goal_prompt": "Understand tone"}).json()[
                "goal_prompt"
            ]
            == "Understand tone"
        )
        install_model(
            monkeypatch,
            {"kind": "phrase", "translation": "在窗边", "pos": "介词短语", "note": "说明位置。"},
            question(evidence=quote),
            {
                "on_correct": question(1, quote, "detail"),
                "on_incorrect": question(2, quote, "scaffold"),
            },
        )
        assert (
            client.post(actions + "/translate", json={"selection": quote}, headers=headers).json()[
                "translation"
            ]
            == "在窗边"
        )
        generated = client.post(actions + "/quiz/generate", headers=headers).json()
        graded = client.post(
            actions + "/quiz/" + generated["quiz_id"] + "/questions/q1/answer",
            headers=headers,
            json={"choice_index": 0},
        )
        refreshed = client.get(url, headers=headers).json()
        assert graded.json() == refreshed["quiz"] and refreshed["quiz"]["score"] == 1
        assert refreshed["document"]["articles"][0]["quiz_status"] == "in_progress"
        assert len(refreshed["chat"]) == 4
        sibling = client.get(
            doc_url + "/articles/" + doc["articles"][1]["article_id"], headers=headers
        ).json()
        assert sibling["chat"] == [] and sibling["quiz"] is None
        with user_context(users["aria"]), workspace_context(school):
            fresh = LanguageReadingStore()
            with fresh.connection() as db:
                assert (
                    db.execute(
                        "SELECT source_bytes FROM language_reading_documents WHERE document_id=?",
                        (doc["document_id"],),
                    ).fetchone()[0]
                    == TEXT.encode()
                )
        assert client.delete(API + "/documents/" + EXAMPLE_ID, headers=headers).status_code == 409
        policy = {
            "allowed_surfaces": ["reading"],
            "reading": {"material_ids": [EXAMPLE_ID], "allow_upload": False, "extensions": []},
        }
        monkeypatch.setattr(learning_access, "learning_policy_for_user", lambda *a, **kw: policy)
        assert [
            d["document_id"] for d in client.get(API + "/documents", headers=headers).json()
        ] == [EXAMPLE_ID]
        assert client.get(url, headers=headers).status_code == 403
        assert (
            client.post(
                API + "/documents/upload", headers=headers, files={"file": ("private.txt", b"Text")}
            ).status_code
            == 403
        )
        assert client.delete(doc_url, headers=headers).status_code == 403
        assert (
            client.post(
                API + "/articles/" + EXAMPLE_ID + "-1/quiz/generate", headers=headers
            ).status_code
            == 403
        )
        policy["allowed_surfaces"] = ["chat"]
        assert client.get(API + "/documents", headers=headers).status_code == 403
        monkeypatch.setattr(learning_access, "learning_policy_for_user", lambda *a, **kw: None)
        assert client.delete(doc_url, headers=headers).status_code == 204
        assert client.get(url, headers=headers).status_code == 404
        with fresh.connection() as db:
            for table in ("articles", "quizzes", "translations", "chat_messages"):
                assert (
                    db.execute(
                        f"SELECT COUNT(*) FROM language_reading_{table} WHERE article_id=?", (aid,)
                    ).fetchone()[0]
                    == 0
                )
