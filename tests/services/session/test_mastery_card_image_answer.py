"""Photos grade their transcribed answer through the normal durable card flow."""

from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace

from PIL import Image
import pytest

from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    PendingQuestion,
)
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.services.session.turns.learning_adapter import LearningTurnAdapter


@pytest.mark.asyncio
@pytest.mark.parametrize("transcript", [None, "rank two"])
async def test_photo_card_submission(tmp_path, monkeypatch, transcript):
    service = LearningService(LearningStore(tmp_path))
    service.save(
        LearningProgress(
            book_id="p",
            modules=[
                LearningModule(
                    id="m",
                    name="Module",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(
                            id="kp", name="Rank", type=KnowledgeType.MEMORY, module_id="m"
                        )
                    ],
                ),
            ],
        )
    )
    service.register_question(
        "p",
        PendingQuestion(
            question_id="q",
            knowledge_point_id="kp",
            module_id="m",
            prompt="State the rank.",
            expected_answer="rank two",
        ),
    )
    initial_status = service.store.get_interaction("p", "q").status
    monkeypatch.setattr("deeptutor.learning.storage.LearningStore", lambda: service.store)
    monkeypatch.setattr("deeptutor.capabilities.mastery.tools._new_service", lambda: service)

    async def no_bank_write(**kwargs):
        pass

    monkeypatch.setattr(
        "deeptutor.capabilities.mastery.tools._sync_mastery_attempt_to_question_bank", no_bank_write
    )
    monkeypatch.setattr(
        "deeptutor.learning.card_image_answer._vision_config", lambda config: config
    )
    image = BytesIO()
    Image.new("RGB", (2, 2)).save(image, format="PNG")
    encoded = b64encode(image.getvalue()).decode()

    async def complete(config, **request):
        assert request["allow_image_fallback"] is False
        assert request["messages"][1]["content"][1]["image_url"]["url"].endswith(encoded)
        return {"answers": {"q": transcript}}

    monkeypatch.setattr("deeptutor.learning.lesson_evidence._complete_json", complete)
    events = []

    async def publish(execution, event):
        events.append(event)

    adapter = LearningTurnAdapter()
    adapter._publish_live_event = publish
    result = await adapter._grade_submitted_card_answer(
        SimpleNamespace(session_id="s", turn_id="t"),
        path_id="p",
        answer={"question_id": "q", "text": "Image", "image_answers": {"q": 0}},
        answer_attachments=[{"type": "image", "mime_type": "image/png", "base64": encoded}],
    )
    current = service.store.get_interaction("p", "q")
    if transcript is None:
        assert result == {"question_id": "q", "reason": "image_answer"}
        assert events[0].metadata["tool_metadata"]["mastery_answer_rejected"]["question_id"] == "q"
        assert current.status == initial_status
        assert not service.store.load("p").quiz_attempts
    else:
        assert result["result"]["is_correct"] is True
        assert current.user_answer == transcript
        assert len(service.store.load("p").quiz_attempts) == 1
