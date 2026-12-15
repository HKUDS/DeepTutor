"""PartnerDeliveryAdapter → module C: what the adapter hands over."""

from __future__ import annotations

import sys
import types

import pytest

from deeptutor.services.companion.providers import PartnerDeliveryAdapter

_MODULE = "tests_fake_companion_delivery"


@pytest.fixture
def fake_c(monkeypatch):
    calls: dict[str, list[dict]] = {"deliver": [], "count": []}

    async def deliver_proactive_message(companion_id, content, **kwargs):
        calls["deliver"].append({"companion_id": companion_id, **kwargs})
        return types.SimpleNamespace(
            ok=True,
            status="web_only",
            message_id=kwargs["message_id"],
            channel="web",
            im_delivered=False,
        )

    def get_proactive_count_today(companion_id, **kwargs):
        calls["count"].append({"companion_id": companion_id, **kwargs})
        return 2

    module = types.ModuleType(_MODULE)
    module.deliver_proactive_message = deliver_proactive_message
    module.get_proactive_count_today = get_proactive_count_today
    monkeypatch.setitem(sys.modules, _MODULE, module)
    return calls


@pytest.mark.asyncio
async def test_delivery_lets_c_resolve_the_owner(fake_c):
    # A raw account id ("local-admin") is an already-resolved state key to C;
    # the Web reads an admin owner's badge from the partner-level scope, so
    # the adapter must leave the actor for C to resolve from the owner.
    result = await PartnerDeliveryAdapter(_MODULE).deliver(
        "buddy",
        "hello",
        message_id="cmp-e1",
        user_id="local-admin",
        trigger_type="agreement_due",
    )

    assert result.ok and result.status == "web_only"
    assert fake_c["deliver"][0]["actor"] is None
    assert fake_c["deliver"][0]["message_id"] == "cmp-e1"
    assert fake_c["deliver"][0]["already_persisted"] is False


def test_cap_reads_the_same_scope_as_delivery(fake_c):
    count = PartnerDeliveryAdapter(_MODULE).get_proactive_count_today(
        "buddy", user_id="local-admin", timezone_name="Asia/Shanghai"
    )

    assert count == 2
    assert fake_c["count"][0]["actor"] is None
    assert fake_c["count"][0]["timezone_name"] == "Asia/Shanghai"
