import _thread
import os
import sys
import time
from unittest.mock import Mock

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop control pipe")
def test_desktop_stdin_waits_without_reading_an_idle_pipe(monkeypatch):
    import _winapi
    import msvcrt

    from deeptutor_cli.main import _wait_for_desktop_exit

    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as reader, os.fdopen(write_fd, "wb") as writer:
        pipe = msvcrt.get_osfhandle(reader.fileno())
        read = os.read

        def read_available(fd, size):
            available, _ = _winapi.PeekNamedPipe(pipe, 0)
            assert 0 < size <= available, "a read would block while the desktop is open"
            return read(fd, size)

        def close_after_idle(_delay):
            writer.write(b"pending")
            writer.close()

        interrupt = Mock()
        monkeypatch.setattr(os, "read", read_available)
        monkeypatch.setattr(time, "sleep", close_after_idle)
        monkeypatch.setattr(_thread, "interrupt_main", interrupt)
        _wait_for_desktop_exit(reader.fileno())
        interrupt.assert_called_once_with()
