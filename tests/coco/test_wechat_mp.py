from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from deeptutor.coco import notify, wechat_mp
from deeptutor.coco.daily import Notice
from deeptutor.coco.notify import NotifySettings
from deeptutor.coco.wechat_mp import MpSettings, load_mp_settings, send_mp

SETTINGS = MpSettings("wxapp", "s3cret", "tpl", ("o_dad", "o_mum"))


@pytest.fixture(autouse=True)
def _no_cached_tokens():
    wechat_mp._tokens.clear()
    yield
    wechat_mp._tokens.clear()


class FakeWeChat:
    """Answers the token and template-send calls; records what was sent."""

    def __init__(self, *, refuse: set[str] = frozenset(), expire_first: bool = False) -> None:
        self.refuse = refuse
        self.expire_first = expire_first
        self.tokens_issued = 0
        self.sent: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            assert request.url.params["secret"] == "s3cret"
            self.tokens_issued += 1
            return httpx.Response(
                200, json={"access_token": f"t{self.tokens_issued}", "expires_in": 7200}
            )
        body = json.loads(request.content)
        if self.expire_first and request.url.params["access_token"] == "t1":
            return httpx.Response(200, json={"errcode": 42001, "errmsg": "access_token expired"})
        if body["touser"] in self.refuse:
            return httpx.Response(200, json={"errcode": 43004, "errmsg": "require subscribe"})
        self.sent.append(body)
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok", "msgid": 1})


def run(settings: MpSettings, text: str, fake: FakeWeChat, clock=lambda: 1000.0) -> bool:
    return asyncio.run(send_mp(settings, text, transport=httpx.MockTransport(fake), clock=clock))


def test_sends_the_text_to_every_follower() -> None:
    fake = FakeWeChat()
    assert run(SETTINGS, "【coco 今日学习】\n做了 3 题", fake) is True
    assert [m["touser"] for m in fake.sent] == ["o_dad", "o_mum"]
    assert fake.sent[0]["template_id"] == "tpl"
    # WeChat shows only the first line of a value, so lines are joined.
    assert fake.sent[0]["data"] == {"content": {"value": "【coco 今日学习】 做了 3 题"}}
    assert fake.tokens_issued == 1  # one token serves both


def run_fields(settings: MpSettings, text: str, fields, fake: FakeWeChat) -> bool:
    return asyncio.run(send_mp(settings, text, fields, transport=httpx.MockTransport(fake)))


def test_the_evening_summary_uses_its_labelled_template() -> None:
    fields = (("who", "coco 12月4日"), ("video", "没看"))
    fake = FakeWeChat()
    with_daily = MpSettings("wxapp", "s3cret", "tpl", ("o_dad",), daily_template_id="day")
    assert run_fields(with_daily, "全文", fields, fake)
    assert fake.sent[0]["template_id"] == "day"
    assert fake.sent[0]["data"] == {"who": {"value": "coco 12月4日"}, "video": {"value": "没看"}}
    # Without a daily template the text goes to the one-line template.
    fake = FakeWeChat()
    assert run_fields(SETTINGS, "第一行\n第二行", fields, fake)
    assert fake.sent[0]["template_id"] == "tpl"
    assert fake.sent[0]["data"] == {"content": {"value": "第一行 第二行"}}


def test_reuses_the_token_until_it_nearly_expires() -> None:
    fake = FakeWeChat()
    run(SETTINGS, "a", fake, clock=lambda: 1000.0)
    run(SETTINGS, "b", fake, clock=lambda: 1000.0 + 7200 - 400)
    assert fake.tokens_issued == 1
    run(SETTINGS, "c", fake, clock=lambda: 1000.0 + 7200 - 200)
    assert fake.tokens_issued == 2


def test_an_expired_token_is_refreshed_once() -> None:
    fake = FakeWeChat(expire_first=True)
    assert run(MpSettings("wxapp", "s3cret", "tpl", ("o_dad",)), "hi", fake) is True
    assert fake.tokens_issued == 2 and len(fake.sent) == 1


def test_reports_failure_only_when_nobody_got_it() -> None:
    assert run(SETTINGS, "hi", FakeWeChat(refuse={"o_mum"})) is True
    assert run(SETTINGS, "hi", FakeWeChat(refuse={"o_dad", "o_mum"})) is False


def test_network_errors_count_as_not_sent_and_hide_the_secret(caplog) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    assert asyncio.run(send_mp(SETTINGS, "hi", transport=httpx.MockTransport(down))) is False
    assert "s3cret" not in caplog.text


def test_settings_are_ignored_until_filled_in(tmp_path: Path) -> None:
    path = tmp_path / "wechat_mp.json"
    assert load_mp_settings(path) is None
    path.write_text(
        json.dumps({"appid": "wx", "appsecret": "", "template_id": "t", "openids": ["o"]})
    )
    assert load_mp_settings(path) is None
    path.write_text("{broken")
    assert load_mp_settings(path) is None
    path.write_text(
        json.dumps(
            {"appid": " wx ", "appsecret": "s", "template_id": "t", "openids": ["o1", "", 3, "o2"]}
        )
    )
    assert load_mp_settings(path) == MpSettings("wx", "s", "t", ("o1", "o2"))


def test_notices_use_the_test_account_once_set_up(tmp_path: Path, monkeypatch) -> None:
    sent: list[tuple[str, str]] = []

    async def fake_mp(settings: MpSettings, text: str, fields=()) -> bool:
        sent.append(("mp", text))
        return True

    async def fake_partner(settings: NotifySettings, text: str) -> bool:
        sent.append(("partner", text))
        return True

    monkeypatch.setattr(notify, "_admin_dir", lambda: tmp_path)
    monkeypatch.setattr(notify, "send_mp", fake_mp)
    monkeypatch.setattr(notify, "send_via_partner", fake_partner)

    asyncio.run(notify.send_notice(NotifySettings(), Notice("one")))
    (tmp_path / "wechat_mp.json").write_text(
        json.dumps({"appid": "wx", "appsecret": "s", "template_id": "t", "openids": ["o"]})
    )
    asyncio.run(notify.send_notice(NotifySettings(), Notice("two")))
    assert sent == [("partner", "one"), ("mp", "two")]
