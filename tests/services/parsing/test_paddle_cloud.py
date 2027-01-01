from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
import json

import httpx
from PIL import Image
import pytest

from deeptutor.services.parsing.engines.factory import get_parser
from deeptutor.services.parsing.engines.paddle import PaddleConfig, PaddleError, cloud


def test_paddle_cached_parse_uses_scoped_artifacts(tmp_path, monkeypatch):
    parser = get_parser("paddle")
    config = PaddleConfig(api_token="mock-token")
    assert parser.is_ready(config).ready
    assert not parser.is_ready(PaddleConfig()).ready
    assert parser.signature(config) == parser.signature(replace(config, api_token="other"))
    assert parser.signature(config) != parser.signature(replace(config, write_images=False))
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"mock document")
    jobs = config.base_url + "/api/v2/ocr/jobs"
    result_url = "https://ocr.bj.bcebos.com/result"
    image_url = "https://ocr.bj.bcebos.com/figure"
    image = BytesIO()
    Image.new("RGB", (2, 2)).save(image, format="PNG")
    record = {
        "result": {
            "layoutParsingResults": [
                {
                    "markdown": {
                        "text": "Figure ![shape](imgs/fig.png)",
                        "images": {"imgs/fig.png": image_url},
                    }
                }
            ]
        }
    }

    def submit(url, *, headers, data, files, timeout):
        assert url == jobs and headers["Authorization"] == "Bearer mock-token"
        assert data["model"] == config.model
        assert json.loads(data["optionalPayload"])["useLayoutDetection"] is True
        assert files["file"][1].read() == source.read_bytes()
        return httpx.Response(200, json={"data": {"jobId": "job1"}})

    def status(url, *, headers, timeout):
        assert url == jobs + "/job1"
        return httpx.Response(
            200, json={"data": {"state": "done", "resultUrl": {"jsonUrl": result_url}}}
        )

    @contextmanager
    def download(method, url, *, follow_redirects, timeout):
        assert method == "GET" and not follow_redirects
        yield httpx.Response(
            200, content={result_url: json.dumps(record).encode(), image_url: image.getvalue()}[url]
        )

    monkeypatch.setattr(httpx, "post", submit)
    monkeypatch.setattr(httpx, "get", status)
    monkeypatch.setattr(httpx, "stream", download)
    out = tmp_path / "cache"
    parser.parse(source, out, config=config)
    assert (out / "doc.md").read_text() == "Figure ![shape](images/img_001.png)"
    assert (out / "images/img_001.png").read_bytes() == image.getvalue()
    with pytest.raises(PaddleError, match="artifact host"):
        cloud._download("https://elsewhere.invalid/data", config, 100)
    with pytest.raises(PaddleError, match="download limit"):
        cloud._download(image_url, config, 1)
