"""The terminal journal entries represented by a durable worker-loss record."""


def worker_loss_events(session_id: str, error: str, retryable: bool) -> list[dict]:
    metadata = {"status": "failed", "error_code": "worker_lost", "retryable": retryable}
    common = {"session_id": session_id, "source": "turn_recovery", "stage": "recovery"}
    return [
        {
            **common,
            "type": "error",
            "content": error,
            "metadata": {**metadata, "turn_terminal": True},
        },
        {**common, "type": "done", "content": "", "metadata": metadata},
    ]
