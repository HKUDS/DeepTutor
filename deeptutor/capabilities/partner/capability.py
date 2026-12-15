"""通过已验证的私人学伴会话执行一次 Turn。"""

from typing import cast

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.capabilities.partner.pipeline import PartnerLoopPipeline
from deeptutor.capabilities.partner.scope import Superseded, require_scope
from deeptutor.core.capability_protocol import StreamBusProtocol, TurnCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.bootstrap.builtin_capabilities import builtin_capability_manifest
from deeptutor.runtime.stream_bus import StreamBus


class PartnerCapability(TurnCapability):
    manifest = builtin_capability_manifest("partner")

    async def run(self, context: UnifiedContext, stream: StreamBusProtocol) -> None:
        bus = cast(StreamBus, stream)
        scope = require_scope(context)
        pipeline = PartnerLoopPipeline(language=context.language, scope=scope)
        check = scope.proactive
        try:
            if check:
                check.check_current()
            payload = await pipeline.run(context, bus)
            if check:
                check.check_current()
            payload["partner_outcome"] = "reply" if payload["completed"] else "failed"
            if check and check.quiet and payload["completed"]:
                payload.update(response="", partner_outcome="silent")
        except Superseded:
            payload = {"completed": True, "response": "", "partner_outcome": "superseded"}
        await emit_capability_result(bus, payload, source=self.name, usage=pipeline.usage)
