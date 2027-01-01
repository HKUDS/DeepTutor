from __future__ import annotations

from contextlib import contextmanager
import io
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import httpx as real_httpx
import pytest

from deeptutor.services.parsing.engines.mineru import backend as mineru_backend
from deeptutor.services.parsing.engines.mineru import cloud as mineru_cloud
from deeptutor.services.parsing.engines.mineru import config as mineru_config
from deeptutor.services.parsing.engines.mineru.config import MinerUConfig, MinerUError
from deeptutor.services.parsing.engines.mineru.local import LocalParseReason, LocalParseResult

# ---------------------------------------------------------------------------
# Config resolution
# ---------------------------------------------------------------------------


def test_resolve_mineru_config_reads_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mineru_config,
        "load_mineru_settings",
        lambda: {
            "mode": "cloud",
            "api_token": "tok",
            "model_version": "vlm",
            "language": "ch",
            "api_base_url": "https://x",
            "enable_formula": False,
            "enable_table": True,
            "is_ocr": True,
        },
    )
    cfg = mineru_config.resolve_mineru_config()
    assert cfg.is_cloud and not cfg.is_local
    assert cfg.api_token == "tok"
    assert cfg.model_version == "vlm"
    assert cfg.api_language == "ch"

    monkeypatch.setattr(
        mineru_config, "load_mineru_settings", lambda: {"mode": "local", "language": "auto"}
    )
    auto_cfg = mineru_config.resolve_mineru_config()
    assert auto_cfg.is_local
    assert auto_cfg.api_language is None  # "auto" → omit the language hint


def test_resolve_mineru_config_preserves_token_array(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mineru_config,
        "load_mineru_settings",
        lambda: {"mode": "cloud", "api_token": ["tok-a", "tok-b"]},
    )

    cfg = mineru_config.resolve_mineru_config()

    assert cfg.api_token == ["tok-a", "tok-b"]
    assert cfg.api_keys == ["tok-a", "tok-b"]


# ---------------------------------------------------------------------------
# Backend dispatch
# ---------------------------------------------------------------------------


def test_parse_pdf_to_workdir_dispatches_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = tmp_path / "out"

    def fake_local(p: str, base: str, **kwargs) -> LocalParseResult:  # noqa: ANN003
        (Path(base) / Path(p).stem).mkdir(parents=True, exist_ok=True)
        return LocalParseResult.success()

    monkeypatch.setattr(mineru_backend, "local_cli_probe", lambda: {"found": False})
    monkeypatch.setattr(mineru_backend, "parse_document_with_mineru_result", fake_local)

    workdir = mineru_backend.parse_pdf_to_workdir(pdf, out, config=MinerUConfig(mode="local"))
    assert workdir == out / "exam"


def test_parse_pdf_to_workdir_local_failure_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(mineru_backend, "local_cli_probe", lambda: {"found": False})
    monkeypatch.setattr(
        mineru_backend,
        "parse_document_with_mineru_result",
        lambda *a, **k: LocalParseResult.failure(LocalParseReason.EXCEPTION, "boom"),
    )

    with pytest.raises(MinerUError):
        mineru_backend.parse_pdf_to_workdir(
            pdf, tmp_path / "out", config=MinerUConfig(mode="local")
        )


def test_parse_pdf_to_workdir_dispatches_cloud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    called: dict[str, bool] = {}

    def fake_cloud(p, base, cfg, **kwargs):  # noqa: ANN001, ANN003
        called["yes"] = True
        target = Path(base) / "clouddir"
        target.mkdir(parents=True, exist_ok=True)
        return target

    monkeypatch.setattr(mineru_cloud, "parse_cloud", fake_cloud)

    workdir = mineru_backend.parse_pdf_to_workdir(
        pdf, tmp_path / "out", config=MinerUConfig(mode="cloud", api_token="t")
    )
    assert called.get("yes") is True
    assert workdir.name == "clouddir"


def test_parse_document_to_workdir_dispatches_office_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docx = tmp_path / "lesson.docx"
    docx.write_bytes(b"office")
    out = tmp_path / "out"
    seen: list[str] = []

    def fake_local(path: str, base: str, **_kwargs) -> LocalParseResult:
        seen.append(Path(path).name)
        (Path(base) / Path(path).stem).mkdir(parents=True, exist_ok=True)
        return LocalParseResult.success()

    monkeypatch.setattr(mineru_backend, "local_cli_probe", lambda: {"found": False})
    monkeypatch.setattr(mineru_backend, "parse_document_with_mineru_result", fake_local)

    workdir = mineru_backend.parse_document_to_workdir(docx, out, config=MinerUConfig(mode="local"))

    assert seen == ["lesson.docx"]
    assert workdir == out / "lesson"


def test_pdf_compatibility_wrapper_rejects_non_pdf(tmp_path: Path) -> None:
    from deeptutor.services.parsing.engines.mineru import local as local_parser

    docx = tmp_path / "lesson.docx"
    docx.write_bytes(b"office")

    assert local_parser.parse_pdf_with_mineru(str(docx)) is False


# ---------------------------------------------------------------------------
# Cloud client internals
# ---------------------------------------------------------------------------


def test_verify_credentials_requires_token() -> None:
    with pytest.raises(MinerUError):
        mineru_cloud.verify_credentials(MinerUConfig(mode="cloud", api_token=""))


def test_local_cli_probe_reports_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mineru_backend.shutil,
        "which",
        lambda cmd: "/opt/env/bin/mineru" if cmd == "mineru" else None,
    )
    probe = mineru_backend.local_cli_probe()
    assert probe == {
        "found": True,
        "command": "mineru",
        "path": "/opt/env/bin/mineru",
        "source": "path",
    }

    monkeypatch.setattr(mineru_backend.shutil, "which", lambda cmd: None)
    assert mineru_backend.local_cli_probe()["found"] is False


def test_local_cli_probe_configured_path_takes_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Even with a PATH hit available, an explicit configured path wins.
    monkeypatch.setattr(mineru_backend.shutil, "which", lambda cmd: "/usr/bin/magic-pdf")

    exe = tmp_path / "mineru"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    probe = mineru_backend.local_cli_probe(str(exe))
    assert probe == {
        "found": True,
        "command": "mineru",
        "path": str(exe),
        "source": "configured",
    }

    # A configured path that isn't an executable file reports not-found
    # (no silent fallback to PATH — the admin asked for this exact binary).
    probe = mineru_backend.local_cli_probe(str(tmp_path / "missing"))
    assert probe["found"] is False
    assert probe["source"] == "configured"


def test_parse_local_rejects_bad_configured_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(MinerUError) as exc:
        mineru_backend.parse_pdf_to_workdir(
            pdf,
            tmp_path / "out",
            config=MinerUConfig(mode="local", local_cli_path=str(tmp_path / "nope")),
        )
    assert "not an executable" in str(exc.value)


def test_parse_local_explains_legacy_cli_limit_for_office(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "lesson.docx"
    source.write_bytes(b"office")
    monkeypatch.setattr(
        mineru_backend,
        "local_cli_probe",
        lambda *_args: {
            "found": True,
            "command": "magic-pdf",
            "path": "/opt/bin/magic-pdf",
            "source": "path",
        },
    )
    monkeypatch.setattr(
        mineru_backend,
        "parse_document_with_mineru_result",
        lambda *_args, **_kwargs: pytest.fail("legacy CLI must not run"),
    )

    with pytest.raises(MinerUError, match="legacy magic-pdf"):
        mineru_backend.parse_document_to_workdir(
            source, tmp_path / "out", config=MinerUConfig(mode="local")
        )


def test_local_cli_version_rejects_unknown_command() -> None:
    # Whitelist guard: bare names outside the whitelist (and non-executable
    # paths) never reach subprocess.
    assert mineru_backend.local_cli_version("definitely-not-a-cli") == ""


def test_pdf_parser_streams_output_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from deeptutor.services.parsing.engines.mineru import local as pdf_parser

    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = tmp_path / "out"

    @contextmanager
    def fake_cli_process(cmd, log_path, env):
        target = Path(cmd[cmd.index("-o") + 1]) / "exam"
        (target / "auto").mkdir(parents=True, exist_ok=True)
        (target / "auto" / "exam.md").write_text("# parsed", encoding="utf-8")
        log_path.write_text("downloading model...\n\nparsing page 1/3\n", encoding="utf-8")
        yield SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(pdf_parser, "check_mineru_installed", lambda: "mineru")
    monkeypatch.setattr(pdf_parser, "cli_process", fake_cli_process)

    seen: list[str] = []
    ok = pdf_parser.parse_pdf_with_mineru(str(pdf), str(out), on_output=seen.append)

    assert ok is True
    # Throttled, but the first line always gets through; blanks are dropped.
    assert seen and seen[0] == "downloading model..."
    assert (out / "exam" / "auto" / "exam.md").exists()


def test_document_parser_passes_docx_to_current_mineru_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.parsing.engines.mineru import local as local_parser

    source = tmp_path / "lesson.docx"
    source.write_bytes(b"office")
    out = tmp_path / "out"
    captured: dict[str, list[str]] = {}

    @contextmanager
    def fake_cli_process(cmd, log_path, env):
        captured["cmd"] = cmd
        target = Path(cmd[cmd.index("-o") + 1]) / "lesson"
        target.mkdir(parents=True, exist_ok=True)
        (target / "lesson.md").write_text("# parsed", encoding="utf-8")
        log_path.write_text("", encoding="utf-8")
        yield SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(local_parser, "cli_process", fake_cli_process)

    assert local_parser.parse_document_with_mineru(str(source), str(out), cli_command="mineru")
    assert captured["cmd"][:3] == ["mineru", "-p", str(source.resolve())]
    assert (out / "lesson" / "lesson.md").exists()


@pytest.mark.parametrize(
    ("model_version", "backend", "ocr_options"),
    [
        ("pipeline", "pipeline", ["-m", "ocr", "-l", "ch"]),
        ("vlm", "vlm-engine", []),
        ("hybrid", "hybrid-engine", ["-m", "ocr"]),
    ],
)
def test_parse_local_forwards_configured_options_to_mineru_3_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_version: str,
    backend: str,
    ocr_options: list[str],
) -> None:
    from deeptutor.services.parsing.engines.mineru import local as local_parser

    source = tmp_path / "exam.pdf"
    source.write_bytes(b"%PDF-1.4")
    cli = tmp_path / "mineru.exe"
    cli.touch()
    cli.chmod(0o755)
    captured: dict[str, list[str]] = {}

    def fake_version(cmd, **_kwargs):
        assert cmd == [str(cli), "--version"]
        return SimpleNamespace(
            returncode=0, stdout="Loading...\nmineru.exe, version 3.4.5\n", stderr=""
        )

    @contextmanager
    def fake_cli_process(cmd, log_path, env):
        captured["cmd"] = list(cmd)
        target = Path(cmd[cmd.index("-o") + 1]) / "exam"
        target.mkdir(parents=True)
        (target / "exam.md").write_text("# parsed", encoding="utf-8")
        log_path.write_text("", encoding="utf-8")
        yield SimpleNamespace(poll=lambda: 0)

    # Keep both parsing layers real; replace only the external CLI interactions.
    monkeypatch.setattr(local_parser.subprocess, "run", fake_version)
    monkeypatch.setattr(local_parser, "cli_process", fake_cli_process)

    workdir = mineru_backend.parse_document_to_workdir(
        source,
        tmp_path / "out",
        config=MinerUConfig(
            mode="local",
            local_cli_path=str(cli),
            model_version=model_version,
            is_ocr=True,
            enable_formula=False,
            enable_table=True,
            language="zh-CN",
        ),
    )

    assert captured["cmd"][:3] == [str(cli), "-p", str(source.resolve())]
    assert captured["cmd"][5:] == [
        "-b",
        backend,
        "-f",
        "false",
        "-t",
        "true",
        *ocr_options,
    ]
    assert (workdir / "exam.md").read_text(encoding="utf-8") == "# parsed"


def test_document_parser_rejects_legacy_magic_pdf_for_office(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deeptutor.services.parsing.engines.mineru import local as local_parser

    source = tmp_path / "lesson.docx"
    source.write_bytes(b"office")
    monkeypatch.setattr(
        local_parser.subprocess,
        "Popen",
        lambda *_args, **_kwargs: pytest.fail("legacy CLI must not be invoked"),
    )

    assert not local_parser.parse_document_with_mineru(
        str(source), str(tmp_path / "out"), cli_command="magic-pdf"
    )


def test_parse_cloud_reports_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    poll_count = {"n": 0}

    def poll(path):  # noqa: ANN001
        poll_count["n"] += 1
        if poll_count["n"] == 1:
            return _Resp(
                {
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {
                                "file_name": "exam.pdf",
                                "state": "running",
                                "extract_progress": {"extracted_pages": 1, "total_pages": 3},
                            }
                        ]
                    },
                }
            )
        return _Resp(
            {
                "code": 0,
                "data": {
                    "extract_result": [
                        {"file_name": "exam.pdf", "state": "done", "full_zip_url": "https://zip"}
                    ]
                },
            }
        )

    _install_fake_httpx(
        monkeypatch,
        submit=lambda path, body: _Resp(
            {"code": 0, "data": {"batch_id": "B", "file_urls": ["https://up"]}}
        ),
        poll=poll,
        download=lambda url: _Resp(content=_zip_bytes(), status=200),
    )

    reports: list[str] = []
    mineru_cloud.parse_cloud(
        pdf,
        tmp_path / "out",
        MinerUConfig(mode="cloud", api_token="tok"),
        poll_interval=0,
        timeout=10,
        on_progress=reports.append,
    )
    assert any("1/3 pages" in r for r in reports)
    assert any("done" in r for r in reports)


def test_match_entry_prefers_filename_then_first() -> None:
    rows = [
        {"file_name": "a.pdf", "state": "running"},
        {"file_name": "b.pdf", "state": "done"},
    ]
    assert mineru_cloud._match_entry(rows, "b.pdf")["state"] == "done"
    assert mineru_cloud._match_entry(rows, "zzz.pdf")["file_name"] == "a.pdf"
    assert mineru_cloud._match_entry([], "x.pdf") is None


def test_extract_archive_rejects_zip_slip(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("../evil.txt", "pwned")
        archive.writestr("safe.md", "ok")
        archive.writestr("images/fig.png", b"img")
    workdir = tmp_path / "wd"

    mineru_cloud._extract_archive(buf.getvalue(), workdir)

    assert (workdir / "safe.md").exists()
    assert (workdir / "images" / "fig.png").exists()
    # The traversal member must not escape the working dir.
    assert not (tmp_path / "evil.txt").exists()


# ---------------------------------------------------------------------------
# Cloud client end-to-end (mocked transport)
# ---------------------------------------------------------------------------


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("full.md", "# Exam\n1. Question one")
        archive.writestr("exam_content_list.json", json.dumps([{"type": "text", "text": "Q1"}]))
        archive.writestr("images/fig.png", b"img")
    return buf.getvalue()


class _Resp:
    def __init__(self, json_data=None, content=b"", status=200):  # noqa: ANN001
        self._json = json_data
        self.content = content
        self.status_code = status

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            request = real_httpx.Request("GET", "http://x")
            response = real_httpx.Response(self.status_code, request=request)
            raise real_httpx.HTTPStatusError("err", request=request, response=response)


def _install_fake_httpx(monkeypatch: pytest.MonkeyPatch, *, submit, poll, download) -> None:
    from types import SimpleNamespace

    class FakeClient:
        def __init__(self, *a, **k):  # noqa: ANN002, ANN003
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):  # noqa: ANN002
            return False

        def post(self, path, json=None, timeout=None, headers=None):  # noqa: A002, ANN001
            return submit(path, json)

        def get(self, path, timeout=None, headers=None):  # noqa: ANN001
            return poll(path)

    fake = SimpleNamespace(
        Client=FakeClient,
        put=lambda url, content=None, timeout=None: _Resp(status=200),
        get=lambda url, timeout=None, follow_redirects=False: download(url),
        HTTPError=real_httpx.HTTPError,
        HTTPStatusError=real_httpx.HTTPStatusError,
    )
    monkeypatch.setattr(mineru_cloud, "httpx", fake)


def test_parse_cloud_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")

    _install_fake_httpx(
        monkeypatch,
        submit=lambda path, body: _Resp(
            {"code": 0, "data": {"batch_id": "B", "file_urls": ["https://up"]}}
        ),
        poll=lambda path: _Resp(
            {
                "code": 0,
                "data": {
                    "extract_result": [
                        {"file_name": "exam.pdf", "state": "done", "full_zip_url": "https://zip"}
                    ]
                },
            }
        ),
        download=lambda url: _Resp(content=_zip_bytes(), status=200),
    )

    workdir = mineru_cloud.parse_cloud(
        pdf,
        tmp_path / "out",
        MinerUConfig(mode="cloud", api_token="tok"),
        poll_interval=0,
        timeout=10,
    )
    assert (workdir / "full.md").exists()
    assert (workdir / "exam_content_list.json").exists()
    assert (workdir / "images" / "fig.png").exists()


@pytest.mark.parametrize("model_version", ["pipeline", "vlm"])
def test_parse_cloud_preserves_office_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model_version: str
) -> None:
    source = tmp_path / "lesson.docx"
    source.write_bytes(b"office")
    submitted: dict[str, object] = {}

    def submit(_path, body):  # noqa: ANN001
        submitted.update(body)
        return _Resp({"code": 0, "data": {"batch_id": "B", "file_urls": ["https://up"]}})

    _install_fake_httpx(
        monkeypatch,
        submit=submit,
        poll=lambda _path: _Resp(
            {
                "code": 0,
                "data": {
                    "extract_result": [
                        {
                            "file_name": "lesson.docx",
                            "state": "done",
                            "full_zip_url": "https://zip",
                        }
                    ]
                },
            }
        ),
        download=lambda _url: _Resp(content=_zip_bytes(), status=200),
    )

    workdir = mineru_cloud.parse_cloud(
        source,
        tmp_path / "out",
        MinerUConfig(mode="cloud", api_token="tok", model_version=model_version),
        poll_interval=0,
        timeout=10,
    )

    assert submitted["files"][0]["name"] == "lesson.docx"
    assert submitted["model_version"] == model_version
    assert workdir.name == "lesson"


def test_parse_cloud_retries_429_with_next_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    seen_auth: list[str] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):  # noqa: ANN002
            return False

        def post(self, _path, json=None, timeout=None, headers=None):  # noqa: A002, ANN001
            seen_auth.append((headers or {}).get("Authorization", ""))
            if len(seen_auth) == 1:
                return _Resp(status=429)
            return _Resp({"code": 0, "data": {"batch_id": "B", "file_urls": ["https://up"]}})

        def get(self, _path, timeout=None, headers=None):  # noqa: ANN001
            return _Resp(
                {
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {
                                "file_name": "exam.pdf",
                                "state": "done",
                                "full_zip_url": "https://zip",
                            }
                        ]
                    },
                }
            )

    fake_httpx = SimpleNamespace(
        Client=FakeClient,
        put=lambda *_args, **_kwargs: _Resp(status=200),
        get=lambda *_args, **_kwargs: _Resp(content=_zip_bytes(), status=200),
        HTTPError=real_httpx.HTTPError,
        HTTPStatusError=real_httpx.HTTPStatusError,
    )
    monkeypatch.setattr(mineru_cloud, "httpx", fake_httpx)

    workdir = mineru_cloud.parse_cloud(
        pdf,
        tmp_path / "out",
        MinerUConfig(mode="cloud", api_token=["tok-a", "tok-b"]),
        poll_interval=0,
        timeout=10,
    )

    assert (workdir / "full.md").exists()
    assert seen_auth == ["Bearer tok-a", "Bearer tok-b"]


def test_parse_cloud_retry_budget_follows_key_pool_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    seen_auth: list[str] = []

    class FakeClient:
        def __init__(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):  # noqa: ANN002
            return False

        def post(self, _path, json=None, timeout=None, headers=None):  # noqa: A002, ANN001
            seen_auth.append((headers or {}).get("Authorization", ""))
            if len(seen_auth) <= 2:
                return _Resp(status=429)
            return _Resp({"code": 0, "data": {"batch_id": "B", "file_urls": ["https://up"]}})

        def get(self, _path, timeout=None, headers=None):  # noqa: ANN001
            return _Resp(
                {
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {
                                "file_name": "exam.pdf",
                                "state": "done",
                                "full_zip_url": "https://zip",
                            }
                        ]
                    },
                }
            )

    fake_httpx = SimpleNamespace(
        Client=FakeClient,
        put=lambda *_args, **_kwargs: _Resp(status=200),
        get=lambda *_args, **_kwargs: _Resp(content=_zip_bytes(), status=200),
        HTTPError=real_httpx.HTTPError,
        HTTPStatusError=real_httpx.HTTPStatusError,
    )
    monkeypatch.setattr(mineru_cloud, "httpx", fake_httpx)

    workdir = mineru_cloud.parse_cloud(
        pdf,
        tmp_path / "out",
        MinerUConfig(mode="cloud", api_token=["tok-a", "tok-b", "tok-c"]),
        poll_interval=0,
        timeout=10,
    )

    assert (workdir / "full.md").exists()
    assert seen_auth == ["Bearer tok-a", "Bearer tok-b", "Bearer tok-c"]


def test_parse_cloud_surfaces_api_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    _install_fake_httpx(
        monkeypatch,
        submit=lambda path, body: _Resp({"code": 401, "msg": "bad token"}),
        poll=lambda path: _Resp({"code": 0, "data": {"extract_result": []}}),
        download=lambda url: _Resp(content=b"", status=200),
    )

    with pytest.raises(MinerUError) as exc:
        mineru_cloud.parse_cloud(
            pdf,
            tmp_path / "out",
            MinerUConfig(mode="cloud", api_token="bad"),
            poll_interval=0,
            timeout=10,
        )
    assert "401" in str(exc.value)


def test_parse_cloud_failed_state_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = tmp_path / "exam.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    _install_fake_httpx(
        monkeypatch,
        submit=lambda path, body: _Resp(
            {"code": 0, "data": {"batch_id": "B", "file_urls": ["https://up"]}}
        ),
        poll=lambda path: _Resp(
            {
                "code": 0,
                "data": {
                    "extract_result": [
                        {"file_name": "exam.pdf", "state": "failed", "err_msg": "corrupt pdf"}
                    ]
                },
            }
        ),
        download=lambda url: _Resp(content=b"", status=200),
    )

    with pytest.raises(MinerUError) as exc:
        mineru_cloud.parse_cloud(
            pdf,
            tmp_path / "out",
            MinerUConfig(mode="cloud", api_token="tok"),
            poll_interval=0,
            timeout=10,
        )
    assert "corrupt pdf" in str(exc.value)


def test_local_cli_options_are_version_and_backend_specific(monkeypatch, tmp_path):
    executable = tmp_path / "mineru"
    executable.touch()
    command = str(executable)
    options = mineru_backend._local_parse_options
    config = MinerUConfig()
    for version in ("", "unrecognized", "2.6.1", "mineru, version 2.6.1"):
        mineru_backend._cached_cli_version.cache_clear()
        monkeypatch.setattr(mineru_backend, "local_cli_version", lambda _cmd, v=version: v)
        saved = MinerUConfig(model_version="pipeline")
        assert options(command, saved) == []
        with pytest.raises(MinerUError, match="cannot apply the selected parsing options"):
            options(command, MinerUConfig(model_version="pipeline", is_ocr=True))
    for version in ("", "unrecognized"):
        mineru_backend._cached_cli_version.cache_clear()
        monkeypatch.setattr(mineru_backend, "local_cli_version", lambda _cmd, v=version: v)
        assert options(command, config) == []
    for version in ("2.6.1", "3.4.4", "4.0.0", "MinerU 4.1.0"):
        mineru_backend._cached_cli_version.cache_clear()
        monkeypatch.setattr(mineru_backend, "local_cli_version", lambda _cmd, v=version: v)
        assert options(command, config) == []
    with pytest.raises(MinerUError, match="does not support the selected backend"):
        options(command, MinerUConfig(model_version="vlm-engine"))
    with pytest.raises(MinerUError, match="cannot apply the selected parsing options"):
        options(command, MinerUConfig(is_ocr=True))
    mineru_backend._cached_cli_version.cache_clear()
    monkeypatch.setattr(mineru_backend, "local_cli_version", lambda _cmd: "3.4.4")
    assert options(command, MinerUConfig(model_version="pipeline"))[:2] == ["-b", "pipeline"]
    mineru_backend._cached_cli_version.cache_clear()
    monkeypatch.setattr(mineru_backend, "local_cli_version", lambda _cmd: "3.4.5")
    assert options("magic-pdf", config) == []
    with pytest.raises(MinerUError, match="Unsupported local MinerU OCR language"):
        options(command, MinerUConfig(model_version="pipeline", language="not-a-language"))
    vlm = MinerUConfig(model_version="vlm", language="zh", is_ocr=True)
    assert options(command, vlm) == ["-b", "vlm-engine", "-f", "true", "-t", "true"]
    assert "-l" not in options(command, MinerUConfig(model_version="pipeline", language="auto"))


def test_legacy_cli_reports_unsupported_backend_before_parse(monkeypatch, tmp_path):
    cli = tmp_path / "mineru"
    cli.touch(mode=0o700)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4")
    mineru_backend._cached_cli_version.cache_clear()
    monkeypatch.setattr(
        mineru_backend, "local_cli_version", lambda _command: "mineru, version 2.6.1"
    )
    monkeypatch.setattr(
        mineru_backend,
        "parse_document_with_mineru_result",
        lambda *_args, **_kwargs: pytest.fail("unsupported configuration reached the CLI"),
    )

    with pytest.raises(MinerUError, match="does not support the selected backend") as exc:
        mineru_backend.parse_document_to_workdir(
            source,
            tmp_path / "out",
            config=MinerUConfig(local_cli_path=str(cli), model_version="vlm-engine"),
        )
    assert exc.value.code == "unsupported_backend"
