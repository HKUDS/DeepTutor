"""Compatibility entry point for the isolated worker subprocess."""

from deeptutor.utils.worker_process import main

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
