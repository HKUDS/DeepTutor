"""Rebuild checkpoints are paced by time, and the last source always saves."""

from deeptutor.coco.checkpoint_pacing import CheckpointPacer


def test_pacer_waits_for_the_interval_but_always_saves_the_last_source():
    now = [100.0]
    pacer = CheckpointPacer(30.0, clock=lambda: now[0])
    assert not pacer.due(last=False)
    assert pacer.due(last=True)
    now[0] = 131.0
    assert pacer.due(last=False)
    pacer.saved()
    now[0] = 140.0
    assert not pacer.due(last=False)


def test_zero_interval_saves_every_source():
    assert CheckpointPacer(0.0).due(last=False)
