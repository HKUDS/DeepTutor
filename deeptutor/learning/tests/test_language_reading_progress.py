"""End-to-end reading state without provider traffic or learner data."""

import asyncio
from contextlib import aclosing
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.api.routers import dashboard, language_reading
from deeptutor.language import llm, sentence_analysis, translation_jobs
from deeptutor.language.models import GuidedQuestion, QuizCompletion, ReadingPosition
from deeptutor.language.seed import EXAMPLE_ID
from deeptutor.language.storage import LanguageReadingStore, navigation_documents
from deeptutor.multi_user import learning_access
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context
from deeptutor.services.workspace import ContentWorkspaceService
from deeptutor.services.workspace.context import workspace_context

API = "/api/language/reading"
AID = EXAMPLE_ID + "-2"
ARTICLE = API + "/articles/" + AID
DETAIL = f"{API}/documents/{EXAMPLE_ID}/articles/{AID}"
STREAM = ARTICLE + "/immersive-translation/stream"
LOC = {"paragraph_index": 1, "fraction": 0.625, "progress": 0.44}


@pytest.fixture
def reader(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    app = FastAPI()
    app.include_router(language_reading.router, prefix=API)
    user = CurrentUser("reader", "reader", "admin", UserScope("admin", "reader", tmp_path))
    with user_context(user), TestClient(app) as client:
        yield client


def test_position_is_validated_stored_and_per_article(reader):
    assert reader.get(DETAIL).json()["document"]["resume_article_id"] is None
    for invalid in [
        {"paragraph_index": 9999},
        {"progress": 1.01},
        {"fraction": -1},
        {"progress": True},
    ]:
        assert reader.put(ARTICLE + "/position", json={**LOC, **invalid}).status_code == 422
    assert reader.put(ARTICLE + "/position", json=LOC).status_code == 204
    doc = reader.get(API + "/documents").json()[0]
    assert doc["resume_article_id"] == AID
    assert doc["articles"][1]["position"] == LOC
    assert doc["articles"][0]["position"] is None
    assert doc["mastered_count"] == 0
    assert reader.put(ARTICLE[:-1] + "1/position", json={**LOC, "progress": 1}).status_code == 204
    latest = reader.get(DETAIL).json()["document"]
    assert latest["resume_article_id"] == EXAMPLE_ID + "-1"
    assert latest["mastered_count"] == 0
    assert latest["articles"][1]["position"] == LOC


@pytest.mark.asyncio
async def test_sidebar_is_scoped_filtered_and_read_only(reader, monkeypatch):
    assert navigation_documents(include_quiz=True) == []
    other = ContentWorkspaceService().create_workspace("Other")["workspace_id"]
    store = LanguageReadingStore()
    assert await language_reading.reading_navigation() == []
    store.insert_document(
        document_id="local",
        title="A private book",
        filename="book.txt",
        passages=[("Title", "Verbatim private passage.")],
        import_method="library",
        source_reference="original",
    )
    first = store.article("local-1")
    store.save_position(store.article(AID), ReadingPosition(**LOC))
    with workspace_context(other):
        assert not await language_reading.reading_navigation()
        assert not LanguageReadingStore().documents()[0].resume_article_id
    index = await dashboard.get_learning_index()
    rows = index["sources"]["languageReading"]
    assert len(rows) == 2
    assert {r["article_id"] for r in rows} == {"local-1", AID}
    assert all(r["content_workspace_id"] == "" for r in rows)
    assert "Verbatim" not in str(rows)
    quiz = store.add_quiz(
        first.article_id,
        "",
        GuidedQuestion(
            id="q1",
            prompt="What is it about?",
            choices=["A", "B", "C", "D"],
            correct_choice_index=0,
            explanation="原文",
            evidence="Verbatim",
            focus="main_idea",
        ),
    )
    assert store.document("local").articles[0].quiz_status == "in_progress"
    store.claim_quiz_step("local-1", quiz.quiz_id, 1, "test", 20, True)
    store.finish_quiz_step(
        quiz.quiz_id,
        1,
        "test",
        {"on_correct": QuizCompletion(completed=True, completion_summary="已经理解。")},
    )
    store.answer_question("local-1", quiz.quiz_id, "q1", 0)
    assert store.document("local").mastered_count == 1
    assert store.document("local").articles[0].quiz_status == "mastered"
    policy = {
        "allowed_surfaces": ["reading"],
        "reading": {"material_ids": ["original"], "extensions": []},
    }
    monkeypatch.setattr(learning_access, "current_learning_policy", lambda: policy)
    restricted = await language_reading.reading_navigation()
    assert len(restricted) == 1 and restricted[0]["mastered_count"] == 0
    assert reader.get(API + "/documents").json()[0]["articles"][0]["quiz_status"] is None
    assert reader.put(ARTICLE + "/position", json=LOC).status_code == 403
    policy["reading"]["material_ids"] = []
    assert not await language_reading.reading_navigation()
    policy["allowed_surfaces"] = ["chat"]
    assert not (await dashboard.get_learning_index())["sources"]["languageReading"]
    store.delete_document("local")
    assert "local" not in str(navigation_documents(include_quiz=True))


def test_sentence_analysis_rejects_invented_text_and_is_cached_by_occurrence(reader, monkeypatch):
    store = LanguageReadingStore()
    sentence = "She took a seat."
    lead = "🌿 First. "
    content = lead + sentence + " Later. " + sentence
    store.insert_document(
        document_id="d", title="Repeat", filename="book.txt", passages=[("Title", content)]
    )
    url = API + "/articles/d-1/sentence-analysis"
    request = {"start": len(lead), "sentence": sentence}
    result = dict(
        translation="她坐了下来。",
        structure="主谓宾结构。",
        parts=[
            dict(text="She", role="subject", explanation="主语"),
            dict(text="took", role="verb", explanation="谓语"),
            dict(text="a seat.", role="object", explanation="宾语"),
        ],
    )
    fake = json.dumps({**result, "parts": [{**result["parts"][0], "text": "Made up"}]})
    model = AsyncMock(side_effect=[fake, fake, json.dumps(result), json.dumps(result), fake, fake])
    monkeypatch.setattr(llm, "complete", model)
    assert reader.post(url, json={**request, "start": 0}).status_code == 422
    assert reader.post(url, json=request).status_code == 502
    assert reader.post(url, json=request).json() == result
    assert reader.post(url, json=request).json() == result
    assert model.await_count == 3
    assert reader.post(url, json={**request, "start": content.rindex(sentence)}).json() == result
    assert json.loads(model.await_args.kwargs["prompt"])["before"].endswith("Later. ")
    assert reader.post(url, json={**request, "force": True}).status_code == 502
    assert "previous" not in json.loads(model.await_args_list[3].kwargs["prompt"])
    assert json.loads(model.await_args.kwargs["prompt"])["previous"] == result
    assert reader.post(url, json=request).json() == result
    assert model.await_count == 6
    assert reader.delete(API + "/documents/d").status_code == 204
    assert store.sentence_analysis("d-1", len(lead), sentence) is None


def test_wrapped_sentence_keeps_its_source_and_retries_incomplete_explanations(reader, monkeypatch):
    sentence = "The judges,\nwho had disagreed,\tleft together."
    store = LanguageReadingStore()
    store.insert_document(
        document_id="wrapped", title="Book", filename="book.txt", passages=[("Part", sentence)]
    )
    url = API + "/articles/wrapped-1/sentence-analysis"
    request = {"start": 0, "sentence": sentence}
    answer = {
        "translation": "几位意见不合的评委一起离开了。",
        "structure": "跳过中间的定语从句即可看到主语和谓语。",
        "parts": [
            {
                "text": "The judges, who had disagreed,",
                "role": "subject",
                "explanation": "主语和修饰它的从句。",
            },
            {"text": "left together.", "role": "verb", "explanation": "谓语和方式状语。"},
        ],
    }
    config = SimpleNamespace(binding="deepseek", model="deepseek-flash", reasoning_effort="xhigh")
    monkeypatch.setattr(llm, "get_llm_config", lambda: config)
    model = AsyncMock(side_effect=["", json.dumps(answer)])
    monkeypatch.setattr(llm, "complete", model)
    result = reader.post(url, json=request)
    assert result.status_code == 200
    assert result.json()["parts"][0]["text"] == "The judges,\nwho had disagreed,"
    assert json.loads(model.await_args.kwargs["prompt"])["sentence"] == " ".join(sentence.split())
    assert [c.kwargs["reasoning_effort"] for c in model.await_args_list] == ["none", "none"]
    assert reader.post(url, json=request).json() == result.json()
    assert model.await_count == 2 and config.reasoning_effort == "xhigh"
    with pytest.raises(ValueError, match="Chinese"):
        sentence_analysis._grounded({**answer, "structure": "Only English."}, sentence)
    with pytest.raises(ValueError, match="missing"):
        sentence_analysis._grounded({**answer, "parts": answer["parts"][:1]}, sentence)
    with pytest.raises(ValueError):
        sentence_analysis._grounded(answer, sentence.replace("judges", "writers"))


@pytest.mark.asyncio
async def test_quick_calls_leave_unrelated_reading_tasks_and_providers_alone(monkeypatch):
    config = SimpleNamespace(binding="deepseek", model="deepseek-flash", reasoning_effort="xhigh")
    monkeypatch.setattr(llm, "get_llm_config", lambda: config)
    model = AsyncMock(side_effect=["{}", '{"valid":true}'])
    monkeypatch.setattr(llm, "complete", model)
    assert await llm.structured(
        "Read", {}, lambda obj: obj["valid"] if obj else None, max_tokens=80
    )
    assert [c.kwargs["reasoning_effort"] for c in model.await_args_list] == [None, "low"]
    assert config.reasoning_effort == "xhigh"
    config.binding = "custom"
    assert llm.interactive_effort() is None
    config.binding, config.model = "deepseek", "deepseek-reasoner"
    assert llm.interactive_effort() is None


def test_stream_alignment_priority_final_cache_and_denied_grants(reader, monkeypatch):
    source = reader.get(DETAIL).json()["article"]["content"].split("\n\n")
    calls = []

    async def fake(prompt, **kwargs):
        requested = json.loads(prompt)["paragraphs"]
        assert json.loads(prompt)["context"] == []
        assert kwargs["reasoning_effort"] == "none"
        calls.append([p["index"] for p in requested])
        yield '<think>{"paragraphs":[{"index":0,"translation":"private"}]}</thi'
        yield 'nk>{"paragraphs":['
        for item in requested:
            i = item["index"]
            assert item["text"] == source[i]
            if i != requested[0]["index"]:
                yield ","
            yield '{"index":'
            yield str(i) + ',"translation":"译文' + str(i) + '"}'
        yield "]}"

    config = SimpleNamespace(binding="deepseek", model="deepseek-flash", reasoning_effort="xhigh")
    monkeypatch.setattr(llm, "get_llm_config", lambda: config)
    monkeypatch.setattr(translation_jobs, "stream", fake)
    response = reader.post(STREAM, json={"first_paragraph": 2})
    assert response.status_code == 200
    assert config.reasoning_effort == "xhigh"
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "private" not in response.text
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert events[0]["status"] == "running" and events[-1]["status"] == "done"
    assert sorted(p["index"] for event in events for p in event["paragraphs"]) == list(
        range(len(source))
    )
    assert calls == [[*range(2, len(source)), 0, 1]]
    full = reader.get(DETAIL).json()["immersive_translation"]
    assert full["paragraphs"] == [
        {"index": i, "translation": f"译文{i}"} for i in range(len(source))
    ]
    assert reader.post(ARTICLE + "/immersive-translation").json() == full
    assert reader.post(STREAM, json={}).status_code == 200 and len(calls) == 1
    policy = {"reading": {"material_ids": ["*"], "extensions": []}}
    monkeypatch.setattr(learning_access, "current_learning_policy", lambda: policy)
    detail = reader.get(DETAIL).json()
    assert detail["translation_progress"] is None and detail["immersive_translation"] is None
    assert (
        not detail["analysis_allowed"]
        and not detail["quiz_allowed"]
        and not detail["translation_allowed"]
    )
    assert reader.post(STREAM, json={}).status_code == reader.get(STREAM).status_code == 403
    assert reader.post(ARTICLE + "/immersive-translation/bad/cancel").status_code == 403
    assert (
        reader.post(
            ARTICLE + "/sentence-analysis", json={"start": 0, "sentence": "Every"}
        ).status_code
        == 403
    )


@pytest.mark.asyncio
async def test_stream_detach_cancel_restart_only_missing_and_reject_late_writes(
    tmp_path, monkeypatch
):
    store = LanguageReadingStore(tmp_path)
    article = store.article(AID)
    paused = asyncio.Event()
    calls = []

    async def fake(prompt, **kwargs):
        rows = json.loads(prompt)["paragraphs"]
        if calls:
            assert json.loads(prompt)["context"] == [
                {"index": 1, "text": article.content.split("\n\n")[1]}
            ]
        calls.append([p["index"] for p in rows])
        yield '{"paragraphs":['
        for n, item in enumerate(rows):
            if n:
                yield ","
            yield json.dumps({"index": item["index"], "translation": "一段译文。"})
            if len(calls) == 1:
                paused.set()
                await asyncio.Event().wait()
        yield "]}"

    monkeypatch.setattr(translation_jobs, "stream", fake)
    job = await translation_jobs.start(store, article, 1)
    async with aclosing(translation_jobs.events(store, article, job)) as stream:
        assert '"running"' in await anext(stream)
        await asyncio.wait_for(paused.wait(), 3)
        assert '"index":1' in await anext(stream)
    again = await translation_jobs.start(LanguageReadingStore(tmp_path), article, 0)
    assert again.job_id == job.job_id and len(again.paragraphs) == 1
    await translation_jobs.cancel(store, article, job.job_id)
    assert translation_jobs.snapshot(store, article).status == "cancelled"
    assert not translation_jobs._checkpoint(store, article.article_id, again)
    new = await translation_jobs.start(store, article, 0)
    assert new.job_id != job.job_id
    await translation_jobs.cancel(store, article, job.job_id)
    received = [e async for e in translation_jobs.events(store, article, new)]
    assert '"done"' in received[-1]
    assert len(calls) == 2 and 1 not in calls[1]
    assert store.immersive_translation(AID).paragraphs[1].translation == "一段译文。"


@pytest.mark.asyncio
async def test_stream_repairs_only_missing_rows_without_overwriting_verified_text(
    tmp_path, monkeypatch
):
    store = LanguageReadingStore(tmp_path)
    article = store.article(AID)
    source = article.content.split("\n\n")

    async def partial(*args, **kwargs):
        yield '{"paragraphs":[{"index":1,"translation":"有效译文。"},'
        yield '{"index":1,"translation":"重复的译文。"},{"index":999,"translation":"越界。"},'
        yield '{"index":0,"translation":" "},{"index":2,"translation":"尚未写完'

    missing = [*range(2, len(source)), 0]
    repaired = [{"index": i, "translation": f"补译{i}"} for i in missing]
    complete = AsyncMock(return_value=json.dumps({"paragraphs": repaired}))
    config = SimpleNamespace(binding="deepseek", model="deepseek-v4-flash")
    monkeypatch.setattr(llm, "get_llm_config", lambda: config)
    monkeypatch.setattr(translation_jobs, "stream", partial)
    monkeypatch.setattr(llm, "complete", complete)
    job = await translation_jobs.start(store, article, 1)
    events = [e async for e in translation_jobs.events(store, article, job)]
    assert '"done"' in events[-1]
    complete.assert_awaited_once()
    assert complete.await_args.kwargs["reasoning_effort"] == "none"
    assert json.loads(complete.await_args.kwargs["prompt"])["paragraphs"] == [
        {"index": i, "text": source[i]} for i in missing
    ]
    assert [p.translation for p in store.immersive_translation(AID).paragraphs] == [
        "有效译文。" if i == 1 else f"补译{i}" for i in range(len(source))
    ]


@pytest.mark.asyncio
async def test_failed_stream_keeps_verified_paragraphs_and_crashed_jobs_can_resume(
    tmp_path, monkeypatch
):
    store = LanguageReadingStore(tmp_path)
    article = store.article(AID)

    async def broken(*args, **kwargs):
        yield '{"paragraphs":[{"index":0,"translation":"正确译文"}'
        raise RuntimeError("provider offline")

    monkeypatch.setattr(translation_jobs, "stream", broken)
    state = await translation_jobs.start(store, article, 0)
    events = [e async for e in translation_jobs.events(store, article, state)]
    assert '"failed"' in events[-1] and "provider offline" not in events[-1]
    assert translation_jobs.snapshot(store, article).paragraphs[0].translation == "正确译文"
    assert store.immersive_translation(AID) is None
    with store.connection() as db:
        db.execute("UPDATE language_reading_translation_jobs SET status='running', expires_at=0")
    assert translation_jobs.snapshot(store, article).status == "failed"
