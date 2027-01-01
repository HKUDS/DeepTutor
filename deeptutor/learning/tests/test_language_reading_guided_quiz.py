"""Guided quiz contracts with real workspace SQLite and a controllable structured model."""

import asyncio
import json
import sqlite3

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from deeptutor.api.routers import language_reading
from deeptutor.language import llm, quiz
from deeptutor.language.models import GuidedQuestion
from deeptutor.language.seed import EXAMPLE_ID
from deeptutor.language.storage import LanguageReadingStore
from deeptutor.multi_user import learning_access
from deeptutor.multi_user.models import CurrentUser, UserScope
from deeptutor.multi_user.paths import user_context

API = "/api/language/reading"
AID = EXAMPLE_ID + "-1"
QUIZ = f"{API}/articles/{AID}/quiz"
DETAIL = f"{API}/documents/{EXAMPLE_ID}/articles/{AID}"
QUOTE = "Only three people came the first evening."


SUMMARY = "你已经理解了文章的主旨，也看出了安静阅读的空间为什么受到欢迎。"
COMPLETION = {"completed": True, "completion_summary": SUMMARY}


def question(prompt, focus):
    return {
        "id": "provider-id",
        "prompt": prompt,
        "choices": ["Three", "Seven", "Nine", "All"],
        "correct_choice_index": 0,
        "explanation": "原文交代了第一晚到场的人数。",
        "evidence": "Only three  people came the first evening.",
        "focus": focus,
    }


class Tutor:
    def __init__(self):
        self.calls = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.bad_pair = ""
        self.openings = 0
        self.mastery_after = None

    async def __call__(self, *, prompt, system_prompt, **kwargs):
        inputs = json.loads(prompt)
        if "history" not in inputs:
            self.openings += 1
            self.calls.append(("first", 1, inputs))
            return json.dumps(
                question(f"What is the central idea from angle {self.openings}?", "main_idea")
            )
        step = inputs["next_step"]
        mastery = self.mastery_after is not None and step > self.mastery_after
        if '"on_correct"' in system_prompt:
            self.calls.append(("pair", step, inputs))
            self.started.set()
            await self.release.wait()
            correct = question(f"Which detail adds depth at step {step}?", "detail")
            scaffold = question(f"Which clue supports the reader at step {step}?", "scaffold")
            if mastery:
                correct = COMPLETION
            if self.bad_pair == "wrong_completion":
                scaffold = COMPLETION
            elif self.bad_pair == "blank_summary":
                correct = {"completed": True, "completion_summary": " "}
            elif self.bad_pair == "duplicate":
                scaffold["prompt"] = correct["prompt"].upper()
            elif self.bad_pair == "evidence":
                correct["evidence"] = "This sentence was invented."
            elif self.bad_pair == "prior":
                correct["prompt"] = inputs["history"][0]["prompt"]
            return json.dumps({"on_correct": correct, "on_incorrect": scaffold})
        self.calls.append(("exact", step, inputs))
        if mastery and inputs["history"][-1]["was_correct"]:
            return json.dumps(COMPLETION)
        focus = "inference" if inputs["history"][-1]["was_correct"] else "scaffold"
        return json.dumps(question(f"What clarifies your answer at step {step}?", focus))

    def at(self, step):
        return [kind for kind, index, _ in self.calls if index == step]


@pytest_asyncio.fixture
async def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_WORKSPACE_ROOT", raising=False)
    tutor = Tutor()
    monkeypatch.setattr(llm, "complete", tutor)
    app = FastAPI()
    app.include_router(language_reading.router, prefix=API)
    user = CurrentUser("reader", "reader", "admin", UserScope("admin", "reader", tmp_path))
    with user_context(user):
        store = LanguageReadingStore()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            try:
                yield client, store, tutor
            finally:
                tutor.release.set()
                await drain(store)


async def drain(store):
    tasks = [
        t for (_, path, _, _), t in list(quiz._tasks.items()) if path == store.db_path.resolve()
    ]
    if tasks:
        await asyncio.wait_for(asyncio.gather(*tasks), 5)


async def start(client):
    response = await client.post(QUIZ + "/generate")
    assert response.status_code == 200, response.text
    return response.json()


def assert_hidden(record, qid):
    delivered = next(q for q in record["questions"] if q["id"] == qid)
    assert len(set(delivered["choices"])) == 4
    assert {"correct_choice_index", "evidence", "explanation", "suggest_complete"}.isdisjoint(
        delivered
    )
    assert qid not in (record["verdicts"] or {}) and qid not in (record["answers"] or {})
    assert "on_correct" not in record and "prefetch_json" not in record
    assert not record["completed"] and record["completion_summary"] is None
    assert record["total"] == len(record["questions"]) == len(record["answers"] or {}) + 1
    assert record["questions"][-1]["id"] == qid


@pytest.mark.asyncio
@pytest.mark.parametrize(("choice", "focus"), [(0, "detail"), (2, "scaffold")])
async def test_stream_only_delivers_the_selected_branch_on_advance(setup, choice, focus):
    client, store, tutor = setup
    tutor.release.clear()
    first = await asyncio.wait_for(start(client), 5)
    await asyncio.wait_for(tutor.started.wait(), 5)
    assert first["mode"] == "guided" and first["total"] == 1
    assert first["questions"][0]["focus"] == "main_idea"
    assert_hidden(first, "q1")
    path = QUIZ + "/" + first["quiz_id"]
    assert (await client.post(path + "/next")).status_code == 409
    assert (
        await client.post(path + "/questions/q2/answer", json={"choice_index": 0})
    ).status_code == 404
    for invalid in [True, -1, 4, "0"]:
        assert (
            await client.post(path + "/questions/q1/answer", json={"choice_index": invalid})
        ).status_code == 422

    tutor.release.set()
    await drain(store)
    with LanguageReadingStore(store.db_path.parent).connection() as db:
        cached = db.execute(
            "SELECT after_step_index, prefetch_json FROM language_reading_quiz_prefetch"
        ).fetchone()
        assert cached[0] == 1 and set(json.loads(cached[1])) == {"on_correct", "on_incorrect"}
    assert (await client.get(DETAIL)).json()["quiz"] == first
    answer = await client.post(path + "/questions/q1/answer", json={"choice_index": choice})
    graded = answer.json()
    assert graded["total"] == len(graded["questions"]) == 1
    assert graded["verdicts"]["q1"]["correct"] == (choice == 0)
    assert graded["verdicts"]["q1"]["evidence"] == QUOTE
    assert (
        await client.post(path + "/questions/q1/answer", json={"choice_index": choice})
    ).json() == graded
    assert (
        await client.post(path + "/questions/q1/answer", json={"choice_index": 1})
    ).status_code == 409
    tutor.release.clear()  # Step 3 may run indefinitely without blocking delivery of step 2.
    second = (
        await asyncio.wait_for(client.post(path + "/next", json={"after_question_id": "q1"}), 5)
    ).json()
    assert [q["focus"] for q in second["questions"]] == ["main_idea", focus]
    assert_hidden(second, "q2")
    assert second["verdicts"] == graded["verdicts"] and tutor.at(2) == ["pair"]
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT 1 FROM language_reading_quiz_prefetch WHERE after_step_index=1"
            ).fetchone()
            is None
        )
    answered = (await client.post(path + "/questions/q2/answer", json={"choice_index": 0})).json()
    assert not answered["completed"] and answered["submitted_at"] is None
    assert answered["answers"] == {"q1": choice, "q2": 0}
    assert (await client.get(DETAIL)).json()["quiz"] == answered
    tutor.release.set()
    more = (await client.post(path + "/next", json={"after_question_id": "q2"})).json()
    assert more["total"] == 3 and not more["completed"]
    assert_hidden(more, "q3")
    assert second["quiz_id"] == answered["quiz_id"] == more["quiz_id"] == first["quiz_id"]
    assert more["answers"] == answered["answers"] and more["score"] == 1 + (choice == 0)
    assert [q["id"] for q in more["questions"]] == ["q1", "q2", "q3"]
    assert await start(client) == more
    assert tutor.at(1) == ["first"]
    assert LanguageReadingStore(store.db_path.parent).latest_quiz(AID).model_dump() == more
    detail = (await client.get(DETAIL)).json()
    assert detail["quiz"] == more and "quizzes" not in detail
    history = next(inputs["history"] for _, step, inputs in tutor.calls if step == 3)
    assert [h["prompt"] for h in history] == [q["prompt"] for q in second["questions"]]


@pytest.mark.asyncio
async def test_simultaneous_starts_share_the_opening_and_return_one_stream(setup):
    client, store, tutor = setup
    tutor.release.clear()
    records = await asyncio.wait_for(asyncio.gather(*(start(client) for _ in range(4))), 5)
    await asyncio.wait_for(tutor.started.wait(), 5)
    assert all(record == records[0] for record in records)
    assert await start(client) == records[0]
    assert tutor.at(1) == ["first"] and tutor.at(2) == ["pair"]
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM language_reading_quizzes WHERE article_id=?", (AID,)
            ).fetchone()[0]
            == 1
        )
    assert (await client.get(DETAIL)).json()["quiz"] == records[0]
    assert store.latest_quiz(EXAMPLE_ID + "-2") is None


@pytest.mark.asyncio
async def test_inflight_pair_is_shared_and_next_retries_are_idempotent(setup):
    client, store, tutor = setup
    tutor.release.clear()
    first = await start(client)
    await tutor.started.wait()
    path = QUIZ + "/" + first["quiz_id"]
    await client.post(path + "/questions/q1/answer", json={"choice_index": 1})
    calls = [
        asyncio.create_task(client.post(path + "/next", json={"after_question_id": "q1"}))
        for _ in range(3)
    ]
    await asyncio.sleep(0.04)
    assert all(not c.done() for c in calls) and tutor.at(2) == ["pair"]
    tutor.release.set()
    answers = [r.json() for r in await asyncio.gather(*calls)]
    assert all(r == answers[0] for r in answers)
    assert answers[0]["total"] == 2 and answers[0]["questions"][1]["focus"] == "scaffold"
    await drain(store)
    assert tutor.at(2) == ["pair"] and tutor.at(3) == ["pair"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", ["prior", "duplicate", "evidence", "wrong_completion", "blank_summary"]
)
async def test_failed_prefetch_uses_actual_choice_and_missing_prefetch_recovers(setup, bad):
    client, store, tutor = setup
    tutor.bad_pair = bad
    first = await start(client)
    await drain(store)
    path = QUIZ + "/" + first["quiz_id"]
    await client.post(path + "/questions/q1/answer", json={"choice_index": 1})
    second = (await client.post(path + "/next")).json()
    assert second["questions"][-1]["focus"] == "scaffold"
    assert tutor.at(2) == ["pair", "pair", "exact"]
    exact = next(inputs for kind, _, inputs in tutor.calls if kind == "exact")
    assert exact["history"][0]["selected_choice_index"] == 1
    assert exact["history"][0]["selected_choice"] == "Seven"
    assert exact["history"][0]["was_correct"] is False
    await drain(store)
    await client.post(path + "/questions/q2/answer", json={"choice_index": 0})
    await drain(store)
    with store.connection() as db:
        db.execute(
            "DELETE FROM language_reading_quiz_prefetch WHERE quiz_id=?", (first["quiz_id"],)
        )
    third = (await client.post(path + "/next")).json()
    assert third["questions"][-1]["focus"] == "inference"
    exact = [inputs for kind, _, inputs in tutor.calls if kind == "exact"][-1]
    assert [h["selected_choice"] for h in exact["history"]] == ["Seven", "Three"]


@pytest.mark.asyncio
async def test_history_includes_the_first_question_even_after_48_steps(setup):
    client, store, tutor = setup
    record = await start(client)
    path = QUIZ + "/" + record["quiz_id"]
    for i in range(1, 51):
        if i == 49:
            await drain(store)
            tutor.bad_pair = "prior"  # Q51 tries to repeat Q1 even after a long sequence.
        assert (
            await client.post(path + f"/questions/q{i}/answer", json={"choice_index": 0})
        ).status_code == 200
        record = (await client.post(path + "/next")).json()
    assert record["total"] == 51 and len(record["verdicts"]) == 50
    assert_hidden(record, "q51")
    assert tutor.at(51) == ["pair", "pair", "exact"]
    exact = next(inputs for kind, index, inputs in tutor.calls if index == 51 and kind == "exact")
    prompts = [q["prompt"] for q in record["questions"]]
    assert [h["prompt"] for h in exact["history"]] == prompts[:-1]
    assert len(set(prompts)) == 51


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("focus", "detail"),
        ("choices", ["A", "a", "C", "D"]),
        ("choices", ["A", "B", "C"]),
        ("correct_choice_index", 4),
        ("focus", None),
        ("evidence", "A line outside the article."),
    ],
)
async def test_invalid_opening_never_creates_a_quiz(setup, monkeypatch, field, value):
    client, store, _ = setup

    async def invalid(**kwargs):
        return json.dumps({**question("What is the main situation?", "main_idea"), field: value})

    monkeypatch.setattr(llm, "complete", invalid)
    assert (await client.post(QUIZ + "/generate")).status_code == 502
    assert store.latest_quiz(AID) is None


@pytest.mark.asyncio
async def test_failed_exact_generation_preserves_progress_and_is_retryable(setup, monkeypatch):
    client, store, tutor = setup
    tutor.bad_pair = "evidence"
    first = await start(client)
    await drain(store)
    path = QUIZ + "/" + first["quiz_id"]
    graded = (await client.post(path + "/questions/q1/answer", json={"choice_index": 1})).json()
    await drain(store)

    async def offline(**kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(llm, "complete", offline)
    assert (await client.post(path + "/next", json={})).status_code == 502
    assert (await client.get(DETAIL)).json()["quiz"] == graded
    other = path.replace(AID, EXAMPLE_ID + "-2")
    assert (await client.post(other + "/next")).status_code == 404
    assert (
        await client.post(other + "/questions/q1/answer", json={"choice_index": 1})
    ).status_code == 404
    monkeypatch.setattr(llm, "complete", tutor)
    recovered = await client.post(path + "/next")
    assert recovered.status_code == 200 and recovered.json()["total"] == 2


@pytest.mark.asyncio
async def test_expired_worker_cannot_overwrite_another_workers_cache(setup):
    client, store, tutor = setup
    tutor.bad_pair = "evidence"
    first = await start(client)
    await drain(store)
    quiz_id = first["quiz_id"]
    another = LanguageReadingStore(store.db_path.parent)
    assert store.claim_quiz_step(AID, quiz_id, 1, "worker-a", 60, False) == "claimed"
    assert another.claim_quiz_step(AID, quiz_id, 1, "worker-b", 60, False) == "busy"
    with store.connection() as db:
        db.execute(
            "UPDATE language_reading_quiz_prefetch SET lease_until=0 WHERE quiz_id=?", (quiz_id,)
        )
    assert another.claim_quiz_step(AID, quiz_id, 1, "worker-b", 60, False) == "claimed"
    store.finish_quiz_step(quiz_id, 1, "worker-a", None)
    assert store.claim_quiz_step(AID, quiz_id, 1, "worker-c", 60, False) == "busy"


@pytest.mark.asyncio
@pytest.mark.parametrize("missed", [False, True])
async def test_cached_mastery_requires_a_correct_answer_and_persists(setup, missed):
    client, store, tutor = setup
    tutor.mastery_after = 2
    first = await start(client)
    path = QUIZ + "/" + first["quiz_id"]
    await drain(store)
    await client.post(path + "/questions/q1/answer", json={"choice_index": 0})
    second = (await client.post(path + "/next")).json()
    await drain(store)
    assert_hidden(second, "q2")
    assert SUMMARY not in (await client.get(DETAIL)).text
    result = (
        await client.post(path + "/questions/q2/answer", json={"choice_index": int(missed)})
    ).json()
    if missed:
        assert not result["completed"] and result["completion_summary"] is None
        assert result["submitted_at"] is None and result["total"] == 2
        follow_up = (await client.post(path + "/next")).json()
        assert follow_up["questions"][-1]["focus"] == "scaffold"
        assert_hidden(follow_up, "q3")
        await drain(store)
        history = next(inputs["history"] for _, step, inputs in tutor.calls if step == 4)
        assert history[1]["was_correct"] is False and history[1]["selected_choice"] == "Seven"
        result = (await client.post(path + "/questions/q3/answer", json={"choice_index": 0})).json()
    assert result["completed"] and result["completion_summary"] == SUMMARY
    assert result["submitted_at"] and result["score"] == 2
    assert result["total"] == len(result["verdicts"]) == (3 if missed else 2)
    assert (await client.get(DETAIL)).json()["quiz"] == result
    assert LanguageReadingStore(store.db_path.parent).latest_quiz(AID).model_dump() == result
    calls = list(tutor.calls)
    for _ in range(2):
        assert (await client.post(path + "/next")).json() == result
    assert await start(client) == result
    last = result["questions"][-1]["id"]
    assert (
        await client.post(path + f"/questions/{last}/answer", json={"choice_index": 0})
    ).json() == result
    await drain(store)
    assert tutor.calls == calls
    with store.connection() as db:
        row = db.execute(
            "SELECT completed, completion_summary FROM language_reading_quizzes"
        ).fetchone()
        assert tuple(row) == (1, SUMMARY)
        assert db.execute("SELECT COUNT(*) FROM language_reading_quiz_prefetch").fetchone()[0] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("in_flight", [False, True])
async def test_next_resolves_late_or_on_demand_mastery_without_an_extra_question(setup, in_flight):
    client, store, tutor = setup
    tutor.mastery_after = 1
    if in_flight:
        tutor.release.clear()
    else:
        tutor.bad_pair = "wrong_completion"
    first = await start(client)
    path = QUIZ + "/" + first["quiz_id"]
    await asyncio.wait_for(tutor.started.wait(), 5)
    if not in_flight:
        await drain(store)
    graded = (await client.post(path + "/questions/q1/answer", json={"choice_index": 0})).json()
    assert not graded["completed"] and graded["total"] == 1
    tasks = [
        asyncio.create_task(client.post(path + "/next", json={"after_question_id": "q1"}))
        for _ in range(3)
    ]
    tutor.release.set()
    results = [response.json() for response in await asyncio.gather(*tasks)]
    assert results[0] == results[1] == results[2]
    assert results[0]["completed"] and results[0]["completion_summary"] == SUMMARY
    assert results[0]["questions"] == first["questions"]
    assert tutor.at(2) == (["pair"] if in_flight else ["pair", "pair", "exact"])
    assert (await client.get(DETAIL)).json()["quiz"] == results[0]
    await drain(store)
    assert tutor.at(3) == []


@pytest.mark.asyncio
async def test_incorrect_answer_cannot_be_completed_by_a_bad_on_demand_response(setup, monkeypatch):
    client, store, tutor = setup
    tutor.bad_pair = "wrong_completion"
    first = await start(client)
    path = QUIZ + "/" + first["quiz_id"]
    await drain(store)
    await client.post(path + "/questions/q1/answer", json={"choice_index": 3})
    await drain(store)
    attempts = 0

    async def invalid_then_scaffold(**kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return json.dumps(COMPLETION)
        return await tutor(**kwargs)

    monkeypatch.setattr(llm, "complete", invalid_then_scaffold)
    next_step = (await client.post(path + "/next")).json()
    assert next_step["questions"][-1]["focus"] == "scaffold"
    assert_hidden(next_step, "q2")


@pytest.mark.asyncio
async def test_stale_rows_are_invisible_even_when_more_recent_than_guided_quiz(setup):
    client, store, tutor = setup
    stale = json.dumps({"questions": [{"id": f"old-{i}", "prompt": "Unreached"} for i in range(5)]})

    def insert_stale(quiz_id):
        with store.connection() as db:
            db.execute(
                """INSERT INTO language_reading_quizzes
                (quiz_id, article_id, goal_prompt, questions_json, total, created_at)
                VALUES (?, ?, '', ?, 5, 9999999999)""",
                (quiz_id, AID, stale),
            )

    insert_stale("old")
    assert store.latest_quiz(AID) is None and (await client.get(DETAIL)).json()["quiz"] is None
    assert (await client.post(QUIZ + "/old/next")).status_code == 404
    assert (
        await client.post(QUIZ + "/old/questions/old-0/answer", json={"choice_index": 0})
    ).status_code == 404
    first = await start(client)
    assert_hidden(first, "q1")
    assert first["total"] == 1 and first["quiz_id"] != "old"
    insert_stale("stale-newer")
    assert (await client.get(DETAIL)).json()["quiz"] == first
    assert await start(client) == first and tutor.openings == 1
    assert not any(route.path.endswith("/submit") for route in language_reading.router.routes)


@pytest.mark.asyncio
async def test_guided_projection_trims_unreached_questions_counts_and_answers(setup):
    client, store, _ = setup
    first = await start(client)
    await drain(store)
    with store.connection() as db:
        data = json.loads(
            db.execute("SELECT questions_json FROM language_reading_quizzes").fetchone()[0]
        )
        data["questions"].extend(
            {**question(f"Unreached future {i}", "detail"), "id": f"q{i}"} for i in range(2, 6)
        )
        db.execute(
            """UPDATE language_reading_quizzes SET questions_json=?, total=5,
                       answers_json='{"q4":0}', score=1""",
            (json.dumps(data),),
        )
    assert store.stored_quiz(AID, first["quiz_id"]).public_record().model_dump() == first
    assert (await client.get(DETAIL)).json()["quiz"] == first
    assert await start(client) == first
    path = QUIZ + "/" + first["quiz_id"]
    assert (
        await client.post(path + "/questions/q4/answer", json={"choice_index": 1})
    ).status_code == 404
    graded = (await client.post(path + "/questions/q1/answer", json={"choice_index": 0})).json()
    assert graded["questions"] == first["questions"] and graded["total"] == 1
    second = (await client.post(path + "/next")).json()
    assert_hidden(second, "q2")
    assert "Unreached" not in json.dumps(second)


def test_schema_upgrade_does_not_confuse_old_timestamps_with_mastery(tmp_path):
    payload = json.dumps({"mode": "guided", "questions": [question("What happened?", "main_idea")]})
    with sqlite3.connect(tmp_path / "reading.sqlite3") as db:
        db.execute("""CREATE TABLE language_reading_quizzes (
            quiz_id TEXT PRIMARY KEY, article_id TEXT, goal_prompt TEXT, questions_json TEXT,
            answers_json TEXT, score INTEGER, total INTEGER, submitted_at REAL, created_at REAL)""")
        db.execute(
            "INSERT INTO language_reading_quizzes VALUES (?,?,?,?,?,?,?,?,?)",
            ("guided", AID, "", payload, '{"provider-id":0}', 1, 1, 4, 1),
        )
    for _ in range(2):
        saved = LanguageReadingStore(tmp_path).latest_quiz(AID)
        assert saved.answers == {"provider-id": 0} and saved.score == 1
        assert (
            not saved.completed and saved.completion_summary is None and saved.submitted_at is None
        )


@pytest.mark.asyncio
async def test_restricted_accounts_cannot_read_or_advance_the_quiz(setup, monkeypatch):
    client, store, _ = setup
    quiz_id = (await start(client))["quiz_id"]
    await drain(store)
    monkeypatch.setattr(
        learning_access,
        "current_learning_policy",
        lambda: {"reading": {"material_ids": ["*"], "extensions": []}},
    )
    assert (await client.get(DETAIL)).json()["quiz"] is None
    assert (await client.post(QUIZ + "/generate")).status_code == 403
    assert (
        await client.post(f"{QUIZ}/{quiz_id}/questions/q1/answer", json={"choice_index": 0})
    ).status_code == 403
    assert (await client.post(f"{QUIZ}/{quiz_id}/next")).status_code == 403


@pytest.mark.asyncio
async def test_two_store_instances_keep_the_first_insert_for_an_article(tmp_path):
    stores = [LanguageReadingStore(tmp_path), LanguageReadingStore(tmp_path)]
    first = GuidedQuestion.model_validate(question("What is the central situation?", "main_idea"))
    results = await asyncio.gather(
        *(
            asyncio.to_thread(store.add_quiz, AID, goal, first)
            for store, goal in zip(stores, ("First goal", "Second goal"), strict=True)
        )
    )
    assert results[0] == results[1] == stores[0].latest_quiz(AID)
    with stores[0].connection() as db:
        assert db.execute("SELECT COUNT(*) FROM language_reading_quizzes").fetchone()[0] == 1
