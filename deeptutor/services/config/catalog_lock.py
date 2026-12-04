"""Serialize updates to a knowledge-base catalog across threads and processes."""

from contextlib import contextmanager
from pathlib import Path
from threading import local


_state = local()


@contextmanager
def catalog_lock(config_file: Path):
    """Lock a stable sidecar while the catalog itself is atomically replaced."""
    from deeptutor.services.session.migration_lock import exclusive_lock

    path = config_file.resolve().with_suffix(".lock")
    held = getattr(_state, "held", None)
    if held is None:
        held = _state.held = set()
    if path in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(path):
        held.add(path)
        try:
            yield
        finally:
            held.remove(path)
